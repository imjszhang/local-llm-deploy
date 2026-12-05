"""Native video-remake device registry with the original JSON wire contract.

The caller authenticates the shared gateway console before passing ``auth=None``
to management methods. Device requests always require their registered bearer.
Constructing or reading a store never initializes it. Legacy import is explicit
and never modifies its source files or overwrites an already changed registry.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import uuid4

from local_llm_deploy.storage import atomic_json, file_lock
from .routing import RoutingError


GATEWAY_SCHEMA = 'video-remake.gateway@1'
PAIRING_TTL_MS = 10 * 60 * 1000
SESSION_TTL_MS = 12 * 60 * 60 * 1000
MAX_PROJECTS = 2000
MAX_BODY_BYTES = 1024 * 1024
_UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}'
_HASH = re.compile(r'[0-9a-f]{64}')
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
_CONTROL = re.compile(r'[\x00-\x1f\x7f\ud800-\udfff]')


def _error(code, message, status=400):
    return RoutingError(status, message, code)


def _unauthorized():
    return _error('GATEWAY_UNAUTHORIZED', '网关凭据无效或已失效，请重新认证。', 401)


def _invalid_store():
    return _error('GATEWAY_STORE_INVALID', '网关登记文件不可读取或格式无效，请检查本机存储。', 503)


def _hash(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _matches(value, expected):
    if (not isinstance(value, str) or len(value) > 256 or not isinstance(expected, str)
            or not _HASH.fullmatch(expected)):
        return False
    try:
        return hmac.compare_digest(_hash(value), expected)
    except UnicodeError:
        return False


def _fields(value, allowed, required=None):
    required = allowed if required is None else required
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        raise _error('GATEWAY_INVALID', '请求字段不符合网关协议，请仅发送允许的设备或项目摘要字段。')
    return value


def _text(value, label, maximum=200):
    if (not isinstance(value, str) or not value.strip() or _CONTROL.search(value)
            or len(value.encode('utf-16-le')) // 2 > maximum):
        raise _error('GATEWAY_INVALID', f'{label}格式无效。')
    return value.strip()


def _identity(value, prefix, label):
    if not isinstance(value, str) or not re.fullmatch(prefix + '-' + _UUID, value):
        raise _error('GATEWAY_INVALID', f'{label}必须是完整的 {prefix}-UUID。')
    return value


def _iso(at):
    try:
        return datetime.fromtimestamp(at / 1000, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    except (ValueError, OverflowError, OSError):
        raise _error('GATEWAY_INVALID', '网关时间无效。') from None


def _date(value, label):
    value = _text(value, label, 50)
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp() * 1000
    except (ValueError, OverflowError, OSError):
        raise _error('GATEWAY_INVALID', f'{label}格式无效。') from None


def _workbench(value):
    value = _text(value, '工作台地址', 2048)
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
                or '?' in value or '#' in value or '\\' in value):
            raise ValueError()
        hostname = parsed.hostname.encode('idna').decode('ascii').lower()
        if any(char.isspace() for char in hostname) or '%' in hostname:
            raise ValueError()
        host = f'[{hostname}]' if ':' in hostname else hostname
        port = parsed.port
        if port is not None and port != (80 if parsed.scheme == 'http' else 443):
            host += f':{port}'
        pathname = parsed.path or '/'
        if not pathname.endswith('/'):
            pathname += '/'
        pathname = quote(pathname, safe="/%:@!$&'()*+,;=-._~")
        return urlunsplit((parsed.scheme, host, pathname, '', ''))
    except (ValueError, UnicodeError):
        raise _error('GATEWAY_INVALID', '工作台地址只接受不含凭据、查询参数或片段的 HTTP 或 HTTPS 地址。') from None


def _projects(value):
    if not isinstance(value, list) or len(value) > MAX_PROJECTS:
        raise _error('GATEWAY_INVALID', f'项目摘要最多 {MAX_PROJECTS} 条。')
    seen, result = set(), []
    for item in value:
        _fields(item, ('id', 'slug', 'title', 'status', 'updatedAt'), ('slug', 'title'))
        slug = _text(item['slug'], '项目标识', 200)
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug) or slug in seen:
            raise _error('GATEWAY_INVALID', '项目标识无效或重复。')
        seen.add(slug)
        summary = {'slug': slug, 'title': _text(item['title'], '项目名称', 500)}
        if 'id' in item:
            summary['id'] = _identity(item['id'], 'p', '项目永久编号')
        if 'status' in item:
            summary['status'] = _text(item['status'], '项目状态', 100)
        if 'updatedAt' in item:
            summary['updatedAt'] = _iso(_date(item['updatedAt'], '项目时间'))
        result.append(summary)
    return result


def _metadata(body):
    return {
        'deviceId': _identity(body['deviceId'], 'd', '设备编号'),
        'name': _text(body['name'], '设备名称', 100),
        'workbenchUrl': _workbench(body['workbenchUrl']),
        'version': _text(body['version'], '版本', 100),
    }


def _registration(body):
    _fields(body, ('code', 'deviceId', 'name', 'workbenchUrl', 'version'))
    return {'code': _text(body['code'], '配对码', 100), **_metadata(body)}


def _heartbeat(body):
    _fields(body, ('deviceId', 'name', 'workbenchUrl', 'version', 'shareProjects', 'projects'))
    if not isinstance(body['shareProjects'], bool):
        raise _error('GATEWAY_INVALID', '分享项目开关必须是布尔值。')
    projects = _projects(body['projects'])
    return {**_metadata(body), 'shareProjects': body['shareProjects'], 'projects': projects if body['shareProjects'] else []}


def _validate_state(state):
    """Validate without normalizing, pruning or discarding imported state."""
    try:
        if not isinstance(state, dict) or state.get('schema') != GATEWAY_SCHEMA:
            raise ValueError()
        _identity(state['gatewayId'], 'g', '网关编号')
        _date(state['createdAt'], '创建时间')
        if not isinstance(state['adminTokenHash'], str) or not _HASH.fullmatch(state['adminTokenHash']):
            raise ValueError()
        for name in ('devices', 'pairings', 'sessions'):
            if not isinstance(state[name], list):
                raise ValueError()
        seen = set()
        for device in state['devices']:
            _heartbeat({key: device[key] for key in ('deviceId', 'name', 'workbenchUrl', 'version', 'shareProjects', 'projects')})
            if device['deviceId'] in seen or not isinstance(device['tokenHash'], str) or not _HASH.fullmatch(device['tokenHash']):
                raise ValueError()
            seen.add(device['deviceId'])
            _date(device['registeredAt'], '登记时间')
            _date(device['lastSeen'], '心跳时间')
        for name, key in (('pairings', 'codeHash'), ('sessions', 'tokenHash')):
            for item in state[name]:
                if (not isinstance(item[key], str) or not _HASH.fullmatch(item[key])
                        or isinstance(item['expiresAt'], bool) or not isinstance(item['expiresAt'], (int, float))
                        or not math.isfinite(item['expiresAt'])):
                    raise ValueError()
        return state
    except (KeyError, TypeError, ValueError, RoutingError):
        raise _invalid_store() from None


def _read_regular(path):
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, 'rb') as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise _invalid_store()
        return handle.read()


class RemakeStore:
    def __init__(self, home, *, now=None, offline_after_ms=90000):
        self.home = Path(home).expanduser().absolute()
        self.path = self.home / 'registry.json'
        self._clock = now or (lambda: time.time() * 1000)
        if isinstance(offline_after_ms, bool) or not isinstance(offline_after_ms, (int, float)) or not math.isfinite(offline_after_ms) or offline_after_ms < 0:
            raise _error('GATEWAY_INVALID', '设备离线判定时间无效。')
        self.offline_after_ms = offline_after_ms

    def _now(self):
        value = self._clock()
        if isinstance(value, datetime):
            value = value.timestamp() * 1000
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise _error('GATEWAY_INVALID', '网关时间无效。')
        return math.floor(value)

    def _directory(self, *, create=False):
        try:
            if create:
                self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = self.home.lstat()
            if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
                raise _invalid_store()
            if create:
                self.home.chmod(0o700)
        except FileNotFoundError:
            raise _error('GATEWAY_NOT_INITIALIZED', '网关尚未初始化，请先运行 gateway:init。', 503) from None
        except OSError:
            raise _invalid_store() from None

    def _read(self):
        self._directory()
        try:
            return _validate_state(json.loads(_read_regular(self.path)))
        except FileNotFoundError:
            raise _error('GATEWAY_NOT_INITIALIZED', '网关尚未初始化，请先运行 gateway:init。', 503) from None
        except (OSError, ValueError, UnicodeError):
            raise _invalid_store() from None

    @contextmanager
    def _locked(self, *, initialize=False):
        if not initialize:
            self._read()
        self._directory(create=True)
        lock = self.home / 'registry.lock'
        if lock.is_symlink() or (lock.exists() and not lock.is_file()):
            raise _invalid_store()
        try:
            with file_lock(lock):
                lock.chmod(0o600)
                yield
        except OSError:
            raise _invalid_store() from None

    def _transaction(self, operation):
        with self._locked():
            state = self._read()
            result = operation(state)
            atomic_json(self.path, state)
            return result

    @staticmethod
    def _admin(state, auth, at):
        auth = auth if isinstance(auth, dict) else {}
        if _matches(auth.get('bearer'), state['adminTokenHash']):
            return
        if auth.get('session') and any(session['expiresAt'] > at and _matches(auth['session'], session['tokenHash']) for session in state['sessions']):
            return
        raise _unauthorized()

    @staticmethod
    def _device(state, bearer, device_id):
        device = next((item for item in state['devices'] if item['deviceId'] == device_id), None)
        if device is None or not _matches(bearer, device['tokenHash']):
            raise _unauthorized()
        return device

    @staticmethod
    def _prune(state, at):
        for key in ('sessions', 'pairings'):
            state[key] = [item for item in state[key] if item['expiresAt'] > at]

    def initialize(self):
        with self._locked(initialize=True):
            try:
                self._read()
            except RoutingError as error:
                if error.code != 'GATEWAY_NOT_INITIALIZED':
                    raise
            else:
                raise _error('GATEWAY_ALREADY_INITIALIZED', '网关已初始化，不会覆盖已有凭据。', 409)
            token, gateway_id = secrets.token_urlsafe(32), f'g-{uuid4()}'
            state = {'schema': GATEWAY_SCHEMA, 'gatewayId': gateway_id, 'createdAt': _iso(self._now()),
                     'adminTokenHash': _hash(token), 'devices': [], 'pairings': [], 'sessions': []}
            atomic_json(self.path, state)
            return {'gatewayId': gateway_id, 'adminToken': token, 'dataDir': str(self.home)}

    def health(self):
        self._read()
        return {'ok': True, 'service': 'video-remake-gateway'}

    def authorize_admin(self, auth):
        self._admin(self._read(), auth, self._now())

    def pairing(self, auth=None):
        def operation(state):
            at = self._now()
            if auth is not None:
                self._admin(state, auth, at)
            self._prune(state, at)
            if len(state['pairings']) >= 100:
                raise _error('GATEWAY_LIMIT', '未使用的配对码过多，请等待过期后重试。', 429)
            code = secrets.token_urlsafe(16)
            expires_at = at + PAIRING_TTL_MS
            state['pairings'].append({'codeHash': _hash(code), 'expiresAt': expires_at})
            return {'code': code, 'expiresAt': _iso(expires_at)}
        return self._transaction(operation)

    def create_session(self, body):
        _fields(body, ('token',))
        supplied = _text(body['token'], '管理员令牌', 256)
        def operation(state):
            at = self._now()
            if not _matches(supplied, state['adminTokenHash']):
                raise _unauthorized()
            self._prune(state, at)
            if len(state['sessions']) >= 100:
                state['sessions'].pop(0)
            token = secrets.token_urlsafe(32)
            state['sessions'].append({'tokenHash': _hash(token), 'expiresAt': at + SESSION_TTL_MS})
            return {'sessionToken': token, 'gatewayId': state['gatewayId']}
        return self._transaction(operation)

    def delete_session(self, token):
        def operation(state):
            state['sessions'] = [item for item in state['sessions'] if not _matches(token, item['tokenHash'])]
            return {'ok': True}
        return self._transaction(operation)

    def register(self, body):
        value = _registration(body)
        def operation(state):
            at = self._now()
            pairing = next((item for item in state['pairings'] if item['expiresAt'] > at and _matches(value['code'], item['codeHash'])), None)
            if pairing is None:
                raise _error('GATEWAY_PAIRING_INVALID', '配对码无效、已使用或已过期。', 401)
            if any(item['deviceId'] == value['deviceId'] for item in state['devices']):
                raise _error('GATEWAY_DEVICE_EXISTS', '此设备编号已登记，请先撤销原设备或使用独立设备身份。', 409)
            if len(state['devices']) >= 1000:
                raise _error('GATEWAY_LIMIT', '网关设备数量已达上限。', 429)
            token = secrets.token_urlsafe(32)
            state['pairings'] = [item for item in state['pairings'] if item is not pairing and item['expiresAt'] > at]
            metadata = {key: item for key, item in value.items() if key != 'code'}
            state['devices'].append({**metadata, 'tokenHash': _hash(token), 'registeredAt': _iso(at),
                                     'lastSeen': _iso(at), 'shareProjects': False, 'projects': []})
            return {'gatewayId': state['gatewayId'], 'deviceToken': token}
        return self._transaction(operation)

    def heartbeat(self, body, bearer):
        value = _heartbeat(body)
        def operation(state):
            device = self._device(state, bearer, value['deviceId'])
            last_seen = _iso(self._now())
            device.update(value, lastSeen=last_seen)
            return {'ok': True, 'gatewayId': state['gatewayId'], 'lastSeen': last_seen}
        return self._transaction(operation)

    def _public_device(self, device, at):
        result = {key: device[key] for key in ('deviceId', 'name', 'workbenchUrl', 'version', 'lastSeen', 'registeredAt', 'shareProjects')}
        return {**result, 'online': at - _date(device['lastSeen'], '心跳时间') <= self.offline_after_ms,
                'projectCount': len(device['projects']) if device['shareProjects'] else 0}

    def devices(self, auth=None):
        state, at = self._read(), self._now()
        if auth is not None:
            self._admin(state, auth, at)
        return {'gatewayId': state['gatewayId'], 'devices': [self._public_device(item, at) for item in state['devices']]}

    def device(self, device_id):
        _identity(device_id, 'd', '设备编号')
        device = next((item for item in self._read()['devices'] if item['deviceId'] == device_id), None)
        if device is None:
            raise _error('GATEWAY_NOT_FOUND', '设备不存在或已撤销。', 404)
        return self._public_device(device, self._now())

    def projects(self, auth=None):
        state, at = self._read(), self._now()
        if auth is not None:
            self._admin(state, auth, at)
        combined = {}
        for device in state['devices']:
            if not device['shareProjects']:
                continue
            visible = self._public_device(device, at)
            for project in device['projects']:
                key = project.get('id') or f"{device['deviceId']}:{project['slug']}"
                if key not in combined:
                    combined[key] = {**({'id': project['id']} if project.get('id') else {}),
                                     'key': key, 'title': project['title'], 'locations': []}
                summary = {key: value for key, value in project.items() if key not in ('id', 'title')}
                combined[key]['locations'].append({'deviceId': device['deviceId'], 'deviceName': device['name'], **summary,
                    'url': _workbench(device['workbenchUrl']) + '#project=' + quote(project['slug'], safe=''),
                    'online': visible['online'], 'lastSeen': device['lastSeen']})
        return {'gatewayId': state['gatewayId'], 'projects': list(combined.values())}

    def revoke(self, device_id, auth=None):
        _identity(device_id, 'd', '设备编号')
        def operation(state):
            if auth is not None:
                self._admin(state, auth, self._now())
            if not any(item['deviceId'] == device_id for item in state['devices']):
                raise _error('GATEWAY_NOT_FOUND', '设备不存在或已撤销。', 404)
            state['devices'] = [item for item in state['devices'] if item['deviceId'] != device_id]
            return {'deviceId': device_id, 'revoked': True}
        return self._transaction(operation)

    def unregister(self, body, bearer):
        _fields(body, ('deviceId',))
        device_id = _identity(body['deviceId'], 'd', '设备编号')
        def operation(state):
            self._device(state, bearer, device_id)
            state['devices'] = [item for item in state['devices'] if item['deviceId'] != device_id]
            return {'ok': True, 'deviceId': device_id}
        return self._transaction(operation)

    def import_legacy(self, source_registry, *, admin_token_file=None):
        """Copy one stopped legacy gateway's state, retaining credentials exactly.

        Repeating an identical import is harmless. A destination that has since
        changed is deliberately rejected, including newer heartbeats. No source
        lock, client registration file or source credential is ever modified.
        """
        try:
            state = _validate_state(json.loads(_read_regular(Path(source_registry))))
            secret = _read_regular(Path(admin_token_file)) if admin_token_file is not None else None
            if secret is not None:
                supplied = secret.decode('utf-8').strip()
                if not _TOKEN.fullmatch(supplied) or not _matches(supplied, state['adminTokenHash']):
                    raise _invalid_store()
        except (OSError, ValueError, UnicodeError):
            raise _invalid_store() from None
        with self._locked(initialize=True):
            try:
                previous = self._read()
            except RoutingError as error:
                if error.code != 'GATEWAY_NOT_INITIALIZED':
                    raise
                previous = None
            if previous is not None and previous != state:
                raise _error('GATEWAY_IMPORT_CONFLICT', '目标网关已有不同或更新的登记，不会覆盖现有设备状态。', 409)
            credential = self.home / 'admin-token'
            if secret is not None:
                try:
                    existing_secret = _read_regular(credential)
                except FileNotFoundError:
                    existing_secret = None
                except OSError:
                    raise _invalid_store() from None
                if existing_secret is not None and existing_secret != secret:
                    raise _error('GATEWAY_IMPORT_CONFLICT', '目标网关已有不同的管理员凭据，不会覆盖。', 409)
            if previous is None:
                atomic_json(self.path, state)
            if secret is not None and not credential.exists():
                descriptor, temporary = tempfile.mkstemp(prefix='.admin-token.', dir=self.home)
                try:
                    with os.fdopen(descriptor, 'wb') as handle:
                        handle.write(secret)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temporary, credential)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
            if secret is not None:
                credential.chmod(0o600)
            return {'gatewayId': state['gatewayId'], 'imported': previous is None,
                    **{key: len(state[key]) for key in ('devices', 'pairings', 'sessions')}}
