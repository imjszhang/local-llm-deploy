"""Native js-video device registry; JSON-compatible with its standalone gateway.

The gateway stores discovery metadata and credentials, never project files. All
mutations share an OS lock, released even when the hosting process is killed.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import json
import math
from pathlib import Path
import re
import secrets
import time
from urllib.parse import quote, urlsplit, urlunsplit
import uuid

from local_llm_deploy.storage import atomic_json, file_lock
from .routing import RoutingError


UUID = re.compile(r'[a-z]+-[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
HASH = re.compile(r'[a-f0-9]{64}')
SAFE_INTEGER = 9007199254740991
METADATA = ('accountId', 'videoType', 'language', 'channels', 'channelTitles', 'youtubeMetadata')


def _now(value):
    return int(time.time() * 1000) if value is None else value


def _iso(value):
    return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _sha(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _string(value):
    # JSON.stringify escapes lone UTF-16 surrogates but retains other Unicode.
    encoded = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    return ''.join(f'\\u{ord(c):04x}' if 0xd800 <= ord(c) <= 0xdfff else c for c in encoded)


def _number(value):
    """ECMAScript JSON number formatting (including its fixed/exponent cutoffs)."""
    number = float(value)
    if not math.isfinite(number):
        return 'null'
    if number == 0:
        return '0'
    shortest = repr(number)
    if 1e-6 <= abs(number) < 1e21:
        result = format(Decimal(shortest), 'f')
        return result.rstrip('0').rstrip('.') if '.' in result else result
    mantissa, exponent = shortest.lower().split('e') if 'e' in shortest else (shortest, '0')
    mantissa = mantissa.removesuffix('.0')
    exponent = int(exponent)
    return f'{mantissa}e{"+" if exponent >= 0 else ""}{exponent}'


def canonical_json(value):
    """Match sorted JS objects followed by JSON.stringify, not Python sort_keys."""
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, (int, float)):
        return _number(value)
    if isinstance(value, list):
        return '[' + ','.join(canonical_json(item) for item in value) + ']'
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise RoutingError(400, 'JSON 对象字段无效')
        # Integer-index keys enumerate first even after Object.keys().sort().
        indexed = sorted((key for key in value if re.fullmatch(r'0|[1-9][0-9]*', key)
                          and int(key) < 4294967295), key=int)
        others = sorted(set(value) - set(indexed), key=lambda key: key.encode('utf-16-be', 'surrogatepass'))
        return '{' + ','.join(_string(key) + ':' + canonical_json(value[key]) for key in indexed + others) + '}'
    raise RoutingError(400, '摘要包含无效 JSON 数据')


def stable_digest(value):
    return _sha(canonical_json(value))


def manifest_hash(item, metadata=METADATA, file_metadata=()):
    result = {key: item[key] for key in ('title', *metadata) if key in item}
    # Existing js-video role IDs contain lowercase ASCII letters/digits/hyphens;
    # their lexical ordering is identical to the source's role.localeCompare.
    result['files'] = [{key: file[key] for key in ('role', 'name', 'bytes', 'sha256', 'channel', *file_metadata) if key in file}
                       for file in sorted(item['files'], key=lambda entry: entry['role'])]
    return stable_digest(result)


def _text(value, name, length=500):
    if (not isinstance(value, str) or not value.strip() or len(value.encode('utf-16-le', 'surrogatepass')) // 2 > length
            or any(ord(char) < 32 for char in value)):
        raise RoutingError(400, f'{name} 无效')
    return value


def _identifier(value, name):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise RoutingError(400, f'{name} 无效')
    return value


def _hash(value):
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise RoutingError(400, '交付哈希无效')
    return value


def _sequence(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= SAFE_INTEGER or int(value) != value:
        raise RoutingError(400, '上报序号无效')
    return int(value)


def _file_size(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= SAFE_INTEGER:
        raise RoutingError(400, '文件大小无效')
    return value


def _object(value):
    if not isinstance(value, dict):
        raise RoutingError(400, '设备摘要格式无效')
    return value


def _base_url(value):
    try:
        if not isinstance(value, str) or any(ord(char) < 33 for char in value):
            raise ValueError()
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or '\\' in value):
            raise ValueError()
        host = parsed.hostname.encode('idna').decode('ascii').lower()
        if ':' in host:
            host = '[' + host + ']'
        port = parsed.port
        if port and port != (443 if parsed.scheme == 'https' else 80):
            host += f':{port}'
        path = quote(parsed.path or '/', safe="/%:@!$&'()*+,;=-._~")
        if not path.endswith('/'):
            path += '/'
        return urlunsplit((parsed.scheme, host, path, '', ''))
    except (ValueError, UnicodeError):
        raise RoutingError(400, '工作台地址格式无效') from None


def _publications(value):
    if not isinstance(value, list) or len(value) > 1000:
        raise RoutingError(400, '发布摘要无效')
    result = []
    for item in value:
        _object(item)
        output = {}
        for key in ('platform', 'accountId', 'url', 'publishedAt', 'remoteVideoId', 'privacyStatus', 'revisionId', 'manifestHash'):
            if key in item:
                output[key] = None if item[key] is None and key in ('revisionId', 'manifestHash') else _text(item[key], '发布记录', 2000)
        if item.get('legacyVersionUnknown') is True:
            output['legacyVersionUnknown'] = True
        result.append(output)
    return result


def _project(item):
    _object(item)
    return {'projectId': _identifier(item.get('projectId'), '项目 ID'), 'title': _text(item.get('title'), '项目名称'),
            'status': item['status'][:100] if isinstance(item.get('status'), str) else 'working'}


def _delivery(item, workspace_id, metadata=METADATA, file_metadata=(), allow_unknown_origin=False, publications=_publications):
    _object(item)
    readonly = item.get('ownerWorkspaceId') != workspace_id
    if readonly and item.get('readOnly') is not True:
        raise RoutingError(403, '只能上报当前工作区负责的交付，副本需要只读标记')
    owner = None if 'ownerWorkspaceId' in item and item['ownerWorkspaceId'] is None else _identifier(item.get('ownerWorkspaceId'), '负责工作区 ID')
    if not isinstance(item.get('files'), list) or len(item['files']) > 500:
        raise RoutingError(400, '交付文件摘要无效')
    files = []
    for file in item['files']:
        _object(file)
        name = _text(file.get('name'), '文件名', 255)
        if name.startswith('.') or '/' in name or '\\' in name:
            raise RoutingError(400, '交付文件摘要无效')
        entry = {'name': name, 'role': _text(file.get('role'), '文件角色', 100),
                 'bytes': _file_size(file.get('bytes')), 'sha256': _hash(file.get('sha256'))}
        if file.get('channel'):
            entry['channel'] = _text(file['channel'], '渠道', 100)
        for key in file_metadata:
            relative = _text(file.get(key), key, 2000)
            if '\\' in relative or any(part in ('', '.', '..') for part in relative.split('/')):
                raise RoutingError(400, '交付包内路径无效')
            entry[key] = relative
        files.append(entry)
    if len({file['name'] for file in files}) != len(files):
        raise RoutingError(400, '交付文件名重复')
    result = {'ownerWorkspaceId': owner, 'readOnly': readonly, 'files': files}
    for key, name in (('deliveryId', '交付 ID'), ('projectId', '项目 ID'), ('originWorkspaceId', '来源工作区 ID'), ('revisionId', '版本 ID')):
        result[key] = None if key == 'originWorkspaceId' and allow_unknown_origin and item.get(key) is None else _identifier(item.get(key), name)
    for key in ('revisionNumber', 'recordSequence'):
        result[key] = _sequence(item.get(key))
    for key, name, length in (('id', '交付别名', 100), ('title', '交付标题', 500), ('status', '交付状态', 100)):
        result[key] = _text(item.get(key), name, length)
    result['manifestHash'] = _hash(item.get('manifestHash'))
    result['availability'] = item.get('availability') if item.get('availability') in ('local', 'missing', 'partial') else 'missing'
    result.update({key: copy.deepcopy(item[key]) for key in metadata if key in item})
    result['publications'] = publications(item.get('publications', []))
    result['currentRevisionPublications'] = publications(item.get('currentRevisionPublications', []))
    result['currentRevisionStatus'] = item['currentRevisionStatus'] if isinstance(item.get('currentRevisionStatus'), str) else item['status']
    if manifest_hash(result, metadata, file_metadata) != result['manifestHash']:
        raise RoutingError(409, '交付清单摘要不一致，内容冲突')
    return result


def _record_fingerprint(delivery):
    return stable_digest({key: value for key, value in delivery.items() if key not in ('availability', 'readOnly')})


def _revision_fingerprint(delivery, metadata=METADATA):
    keys = ('projectId', 'originWorkspaceId', 'revisionId', 'revisionNumber', 'manifestHash', 'title', 'files', *metadata)
    return stable_digest({key: delivery[key] for key in keys if key in delivery})


class JsVideoStore:
    metadata_fields = METADATA
    file_metadata_fields = ()
    allow_unknown_origin = False
    normalize_publications = staticmethod(_publications)

    def __init__(self, home):
        self.home = Path(home)
        self.path = self.home / 'gateway.json'
        self.proxies_path = self.home / 'proxies.json'
        self.lock_path = self.home / '.registry.lock'
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.home.chmod(0o700)

    @staticmethod
    def _read(path, fallback=None):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return copy.deepcopy(fallback)
        except (ValueError, OSError):
            raise RoutingError(503, '设备登记文件不可用') from None

    @staticmethod
    def _write(path, value):
        atomic_json(path, value)
        path.chmod(0o600)

    def _state(self):
        state = self._read(self.path)
        if (not isinstance(state, dict) or state.get('schemaVersion') != 1
                or not isinstance(state.get('devices'), list) or not isinstance(state.get('pairings'), list)):
            raise RoutingError(503, '设备登记文件不存在或无效，请先初始化')
        return state

    def initialize(self):
        with file_lock(self.lock_path):
            if not self.path.exists():
                self._write(self.path, {'schemaVersion': 1, 'gatewayId': 'g-' + str(uuid.uuid4()),
                                       'devices': [], 'pairings': [], 'records': {}})
            return {'gatewayId': self._state()['gatewayId']}

    def _change(self, callback):
        with file_lock(self.lock_path):
            state = self._state()
            result = callback(state)
            self._write(self.path, state)
            return result

    @staticmethod
    def _authenticated(state, workspace_id, token):
        token_hash = _sha(token) if isinstance(token, str) else ''
        device = next((item for item in state['devices'] if item['workspaceId'] == workspace_id
                       and hmac.compare_digest(item['tokenHash'], token_hash)), None)
        if device is None:
            raise RoutingError(401, '设备凭据无效')
        return device

    def create_pairing(self, now=None):
        now = _now(now)

        def change(state):
            code, expires = secrets.token_urlsafe(32), now + 600000
            state['pairings'] = [item for item in state['pairings'] if item['expiresAt'] > now]
            state['pairings'].append({'hash': _sha(code), 'expiresAt': expires})
            return {'code': code, 'expiresAt': _iso(expires)}
        return self._change(change)

    def register(self, input, now=None):
        _object(input)
        now = _now(now)
        workspace_id = _identifier(input.get('workspaceId'), '工作区 ID')
        name, url = _text(input.get('name'), '设备名称', 100), _base_url(input.get('workbenchUrl'))

        def change(state):
            code_hash = _sha(input['code']) if isinstance(input.get('code'), str) else ''
            pairing = next((item for item in state['pairings'] if hmac.compare_digest(item['hash'], code_hash) and item['expiresAt'] > now), None)
            if pairing is None:
                raise RoutingError(401, '配对码无效或已过期')
            if any(item['workspaceId'] == workspace_id for item in state['devices']):
                raise RoutingError(409, '该工作区已登记，请使用原凭据或先撤销登记')
            token = secrets.token_urlsafe(32)
            state['pairings'] = [item for item in state['pairings'] if item is not pairing and item['expiresAt'] > now]
            state['devices'].append({'workspaceId': workspace_id, 'name': name, 'workbenchUrl': url, 'tokenHash': _sha(token),
                                     'lastSeen': _iso(now), 'heartbeatSequence': 0, 'heartbeatHash': None, 'shareProjects': False,
                                     'projects': [], 'deliveries': [], 'revisionHashes': {}})
            return {'gatewayId': state['gatewayId'], 'workspaceId': workspace_id, 'token': token}
        return self._change(change)

    def heartbeat(self, input, token, now=None):
        _object(input)
        now = _now(now)
        workspace_id, count = _identifier(input.get('workspaceId'), '工作区 ID'), _sequence(input.get('sequence'))
        if (not isinstance(input.get('shareProjects'), bool) or not isinstance(input.get('projects'), list)
                or not isinstance(input.get('deliveries'), list) or len(input['projects']) > 10000 or len(input['deliveries']) > 10000):
            raise RoutingError(400, '设备摘要格式无效')
        projects = [_project(item) for item in input['projects']] if input['shareProjects'] else []
        deliveries = [_delivery(item, workspace_id, self.metadata_fields, self.file_metadata_fields, self.allow_unknown_origin, self.normalize_publications) for item in input['deliveries']] if input['shareProjects'] else []
        if len({item['projectId'] for item in projects}) != len(projects) or len({item['deliveryId'] for item in deliveries}) != len(deliveries):
            raise RoutingError(400, '设备摘要包含重复身份')
        body_hash = stable_digest({'shareProjects': input['shareProjects'], 'projects': projects, 'deliveries': deliveries})

        def change(state):
            device = self._authenticated(state, workspace_id, token)
            if count < device['heartbeatSequence']:
                return {'ok': True, 'ignored': True, 'sequence': device['heartbeatSequence']}
            if count == device['heartbeatSequence'] and body_hash != device['heartbeatHash']:
                raise RoutingError(409, '相同上报序号对应不同内容')
            records, fingerprints = state.setdefault('records', {}), state.setdefault('revisionFingerprints', {})
            for delivery in deliveries:
                known = records.get(delivery['deliveryId'])
                fingerprint = _revision_fingerprint(delivery, self.metadata_fields)
                revision_key = delivery['deliveryId'] + '/' + delivery['revisionId']
                previous = fingerprints.get(revision_key) or (known or {}).get('revisions', {}).get(delivery['revisionId'])
                if previous and previous != fingerprint:
                    raise RoutingError(409, '同一交付版本的内容发生冲突')
                fingerprints[revision_key] = fingerprint
                if delivery['readOnly']:
                    continue
                if known and known['ownerWorkspaceId'] != workspace_id:
                    raise RoutingError(409, '交付已由另一个工作区负责，请核对身份')
                if known and (delivery['recordSequence'] < known['recordSequence'] or delivery['revisionNumber'] < known['revisionNumber']):
                    raise RoutingError(409, '交付状态已过期')
                record_hash = _record_fingerprint(delivery)
                if known and delivery['recordSequence'] == known['recordSequence'] and record_hash != known['recordHash']:
                    raise RoutingError(409, '相同交付序号对应不同状态')
                records[delivery['deliveryId']] = {'ownerWorkspaceId': workspace_id, 'recordSequence': delivery['recordSequence'],
                    'revisionNumber': delivery['revisionNumber'], 'recordHash': record_hash,
                    'revisions': {**(known or {}).get('revisions', {}), delivery['revisionId']: fingerprint}}
            device.update(shareProjects=input['shareProjects'], projects=projects, deliveries=deliveries,
                          heartbeatSequence=count, heartbeatHash=body_hash, lastSeen=_iso(now))
            return {'ok': True, 'sequence': count}
        return self._change(change)

    def remove(self, workspace_id, token=None):
        with file_lock(self.lock_path):
            state = self._state()
            if token is not None:
                self._authenticated(state, workspace_id, token)
            state['devices'] = [item for item in state['devices'] if item['workspaceId'] != workspace_id]
            self._write(self.path, state)
            proxies = self._read(self.proxies_path, {})
            if workspace_id in proxies:
                del proxies[workspace_id]
                self._write(self.proxies_path, proxies)
        return {'ok': True}

    def configure_proxy(self, workspace_id, url, token):
        _identifier(workspace_id, '工作区 ID')
        mapping = {'url': _base_url(url), 'token': _text(token.strip() if isinstance(token, str) else None, '工作台令牌', 200)}
        with file_lock(self.lock_path):
            proxies = self._read(self.proxies_path, {})
            proxies[workspace_id] = mapping
            self._write(self.proxies_path, proxies)
        return {'workspaceId': workspace_id, 'url': mapping['url']}

    def proxy(self, workspace_id):
        with file_lock(self.lock_path):
            state = self._state()
            mapping = self._read(self.proxies_path, {}).get(workspace_id)
            if not mapping or not any(item['workspaceId'] == workspace_id for item in state['devices']):
                raise RoutingError(404, '设备尚未配置代理入口或已撤销')
            return mapping

    def index(self, now=None, offline_after_ms=90000):
        now = _now(now)
        with file_lock(self.lock_path):
            state, proxies = self._state(), self._read(self.proxies_path, {})
        devices = []
        for device in state['devices']:
            location = {key: device[key] for key in ('workspaceId', 'name', 'workbenchUrl', 'lastSeen', 'shareProjects')}
            seen = datetime.fromisoformat(device['lastSeen'].replace('Z', '+00:00')).timestamp() * 1000
            location.update(online=now - seen <= offline_after_ms,
                            route=f'devices/{device["workspaceId"]}/' if device['workspaceId'] in proxies else None)
            devices.append(location)
        locations_by_id = {item['workspaceId']: item for item in devices}
        projects, deliveries = {}, {}
        for device in state['devices']:
            location = locations_by_id[device['workspaceId']]
            for project in device['projects']:
                projects.setdefault(project['projectId'], {**project, 'locations': []})['locations'].append(location)
            for delivery in device['deliveries']:
                existing = deliveries.get(delivery['deliveryId'])
                version_location = {**location, **{key: delivery[key] for key in ('revisionId', 'revisionNumber', 'availability', 'readOnly')}}
                locations = (existing['locations'] if existing else []) + [version_location]
                if (not existing or (existing['readOnly'] and not delivery['readOnly'])
                        or (existing['readOnly'] == delivery['readOnly'] and delivery['recordSequence'] > existing['recordSequence'])):
                    deliveries[delivery['deliveryId']] = {**delivery, 'location': location, 'locations': locations}
                else:
                    existing['locations'] = locations
        for delivery in deliveries.values():
            available = next((location for location in delivery['locations'] if location['revisionId'] == delivery['revisionId']
                              and location['online'] and location['availability'] == 'local' and location['route']), None)
            if available:
                delivery.update(location=available, availability='local')
        return {'gatewayId': state['gatewayId'], 'devices': devices, 'projects': list(projects.values()), 'deliveries': list(deliveries.values())}

    def import_legacy(self, source_directory):
        """Explicit migration, with the old service stopped; source is never changed.

        Import before first use. Existing target state is never silently replaced.
        The standalone admin token is intentionally not imported.
        """
        source = Path(source_directory)
        if source.is_file():
            source = source.parent
        state = self._read(source / 'gateway.json')
        if state is None:
            return {'imported': False, 'reason': 'source_missing'}
        if (not isinstance(state, dict) or state.get('schemaVersion') != 1 or not isinstance(state.get('devices'), list)
                or not isinstance(state.get('pairings'), list) or not isinstance(state.get('gatewayId'), str)):
            raise RoutingError(400, '旧设备登记文件无效')
        proxies = self._read(source / 'proxies.json', {})
        if not isinstance(proxies, dict):
            raise RoutingError(400, '旧工作台代理文件无效')
        for workspace_id, mapping in proxies.items():
            _identifier(workspace_id, '工作区 ID')
            _object(mapping)
            _base_url(mapping.get('url'))
            _text(mapping.get('token'), '工作台令牌', 200)
        with file_lock(self.lock_path):
            if self.path.exists() or self.proxies_path.exists():
                raise RoutingError(409, '目标网关已有登记，不能覆盖迁移')
            self._write(self.proxies_path, proxies)
            self._write(self.path, state)
        return {'imported': True, 'gatewayId': state['gatewayId'], 'devices': len(state['devices']), 'proxies': len(proxies)}


def import_legacy(home, source_directory):
    return JsVideoStore(home).import_legacy(source_directory)
