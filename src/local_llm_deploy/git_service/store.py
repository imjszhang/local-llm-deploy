"""Transactional project catalogue, device identity and durable Git job leases."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import time
import uuid
from urllib.parse import urlsplit

from ..storage import file_lock
from .config import root_path

OPERATIONS = {'register', 'status', 'diff', 'preview', 'clone', 'branch', 'worktree', 'commit', 'fetch', 'push', 'ff_update'}
READ_OPERATIONS = {'register', 'status', 'diff', 'preview'}
TERMINAL = {'succeeded', 'failed', 'cancelled'}


class GitError(ValueError):
    def __init__(self, message, status=400, code='invalid_request'):
        super().__init__(message)
        self.status, self.code = status, code


def text(value, name, *, maximum=4096, empty=False):
    if not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip()) or '\x00' in value:
        raise GitError(name + ' 无效')
    return value


def identifier():
    return str(uuid.uuid4())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def remote_url(value):
    value = text(value, 'remote_url')
    if value.startswith('-') or any(c.isspace() for c in value) or '\\' in value:
        raise GitError('仓库地址无效')
    parsed = urlsplit(value)
    if parsed.scheme in ('http', 'https', 'ssh'):
        if not parsed.hostname or parsed.password or parsed.query or parsed.fragment:
            raise GitError('仓库地址不得包含密码、查询或片段')
        if parsed.scheme in ('http', 'https') and parsed.username:
            raise GitError('HTTP 仓库凭据须通过 credential helper 配置')
    elif ':' in value and '@' in value.split(':', 1)[0] and not value.startswith('/'):
        pass
    else:
        raise GitError('仓库地址须为 HTTP(S)、SSH 或 Git SSH 地址')
    return value


class ManagedConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


class GitStore:
    def __init__(self, paths, *, now=None, lease_seconds=90, offline_seconds=90):
        self.home = root_path(paths) / 'data/git-service'
        self.path = self.home / 'state.sqlite3'
        self.now = now or time.time
        self.lease_seconds, self.offline_seconds = lease_seconds, offline_seconds
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise GitError('项目数据库版本不兼容', 503)
            db.executescript('''
                CREATE TABLE IF NOT EXISTS entities(kind TEXT NOT NULL,id TEXT NOT NULL,data TEXT NOT NULL,
                    PRIMARY KEY(kind,id));
                CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,token_hash TEXT UNIQUE NOT NULL,
                    data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS pairings(code_hash TEXT PRIMARY KEY,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,device_id TEXT NOT NULL,workspace_id TEXT NOT NULL,
                    state TEXT NOT NULL,idempotency_key TEXT UNIQUE NOT NULL,request_hash TEXT NOT NULL,data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS jobs_device_state ON jobs(device_id,state);
                CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at REAL NOT NULL,
                    action TEXT NOT NULL,target TEXT NOT NULL,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS deliveries(id TEXT PRIMARY KEY,created_at REAL NOT NULL);
                PRAGMA user_version=1;
            ''')
        self.path.chmod(0o600)

    def connect(self):
        db = sqlite3.connect(str(self.path), timeout=10, isolation_level=None, factory=ManagedConnection)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=10000')
        db.execute('PRAGMA foreign_keys=ON')
        return db

    @contextmanager
    def transaction(self):
        db = self.connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _get(db, kind, key):
        row = db.execute('SELECT data FROM entities WHERE kind=? AND id=?', (kind, key)).fetchone()
        if row is None:
            raise GitError(kind + ' 不存在', 404, 'not_found')
        return json.loads(row['data'])

    @staticmethod
    def _put(db, kind, item):
        db.execute('INSERT OR REPLACE INTO entities(kind,id,data) VALUES(?,?,?)', (kind, item['id'], canonical(item)))

    def _audit(self, db, action, target, data=None):
        db.execute('INSERT INTO audit(created_at,action,target,data) VALUES(?,?,?,?)',
                   (self.now(), action, target, canonical(data or {})))

    def get(self, kind, key):
        with self.connect() as db:
            return self._get(db, kind, key)

    def list(self, kind, offset=0, limit=100):
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute(
                'SELECT data FROM entities WHERE kind=? ORDER BY rowid LIMIT ? OFFSET ?', (kind, min(limit, 500), offset))]

    def project(self, payload, key=None):
        with self.transaction() as db:
            if key:
                item = self._get(db, 'projects', key)
                if payload.get('revision') != item['revision']:
                    raise GitError('项目已更新，请重新加载', 409, 'revision_conflict')
            else:
                item = {'id': identifier(), 'name': '', 'description': '', 'archived': False,
                        'revision': 0, 'created_at': self.now()}
            for field in ('name', 'description'):
                if field in payload:
                    item[field] = text(payload[field], field, maximum=4000 if field == 'description' else 200,
                                       empty=field == 'description')
            if not item['name']:
                raise GitError('项目名称不能为空')
            if 'archived' in payload:
                if type(payload['archived']) is not bool:
                    raise GitError('archived 必须为布尔值')
                item['archived'] = payload['archived']
            item.update(revision=item['revision'] + 1, updated_at=self.now())
            self._put(db, 'projects', item)
            self._audit(db, 'project.save', item['id'])
            return item

    def repository(self, payload):
        with self.transaction() as db:
            self._get(db, 'projects', payload.get('project_id', ''))
            url = remote_url(payload.get('remote_url'))
            provider_id = payload.get('provider_id')
            provider = str(payload.get('provider', 'external'))
            existing = [json.loads(row[0]) for row in db.execute('SELECT data FROM entities WHERE kind="repositories"')]
            for item in existing:
                same = provider_id is not None and item.get('provider_id') == provider_id and item['provider'] == provider
                if same or (item['remote_url'] == url and item['project_id'] == payload['project_id']):
                    if item['project_id'] != payload['project_id']:
                        raise GitError('仓库已关联其他项目', 409)
                    return item
            item = {'id': identifier(), 'project_id': payload['project_id'],
                    'name': text(payload.get('name'), '仓库名称', maximum=200),
                    'remote_url': url, 'provider': provider, 'provider_id': provider_id,
                    'html_url': payload.get('html_url', ''), 'owner': payload.get('owner', ''),
                    'created_at': self.now(), 'revision': 1}
            self._put(db, 'repositories', item)
            self._audit(db, 'repository.register', item['id'])
            return item

    def hosted_repository(self, payload, client):
        # The file lock covers HTTP plus catalogue publication across CLI/server processes.
        request = dict(payload, provider=client.base_url)
        key = 'hosting:' + digest(canonical({field: request.get(field) for field in
                                             ('project_id', 'provider', 'owner', 'name')}))
        request_hash = digest(canonical(request))
        with file_lock(self.home / '.hosting.lock'):
            with self.transaction() as db:
                self._get(db, 'projects', payload.get('project_id', ''))
                if self._maintenance(db):
                    raise GitError('服务维护中，暂不创建托管仓库', 409)
                row = db.execute('SELECT request_hash,data FROM jobs WHERE idempotency_key=?', (key,)).fetchone()
                if row:
                    if row[0] != request_hash:
                        raise GitError('同名仓库创建请求参数已变化，请核对已有操作', 409)
                    job = json.loads(row[1])
                    if job['status'] == 'succeeded' and job.get('result', {}).get('repository_id'):
                        return self._get(db, 'repositories', job['result']['repository_id'])
                else:
                    job = {'id': identifier(), 'device_id': 'server', 'workspace_id': '',
                           'repository_id': None, 'operation': 'create_repository', 'executor': 'service',
                           'parameters': request, 'expected_state': {}, 'idempotency_key': key,
                           'request_hash': request_hash, 'status': 'queued', 'attempt': 0,
                           'lease_token': None, 'lease_until': None, 'created_at': self.now(),
                           'updated_at': self.now(), 'result': None, 'error': None}
                    db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)', (job['id'], 'server', '',
                               'queued', key, request_hash, canonical(job)))
                job.update(status='running', attempt=job['attempt'] + 1, lease_until=self.now() + 90,
                           updated_at=self.now(), error=None, manually_resolved=False)
                self._save_job(db, job)
            try:
                hosted = client.create_repository(payload)
                repository = self.repository(hosted)
            except Exception as error:
                with self.transaction() as db:
                    # GET reconciliation on the next identical request determines actual remote state.
                    job.update(status='uncertain', updated_at=self.now(),
                               error=str(error) if isinstance(error, GitError) else '托管操作中断，请核对仓库状态')
                    self._save_job(db, job)
                    self._audit(db, 'hosting.uncertain', job['id'])
                raise
            with self.transaction() as db:
                job.update(status='succeeded', repository_id=repository['id'],
                           result={'repository_id': repository['id']}, finished_at=self.now(), updated_at=self.now())
                self._save_job(db, job)
                self._audit(db, 'hosting.succeeded', job['id'])
            return repository

    def update_hosting(self, repository_id, summary):
        with self.transaction() as db:
            item = self._get(db, 'repositories', repository_id)
            changed = False
            for field in ('name', 'owner', 'html_url', 'remote_url'):
                if field in summary and item.get(field) != summary[field]:
                    item[field] = summary[field]
                    changed = True
            if changed:
                item['revision'] += 1
                self._put(db, 'repositories', item)
            return item

    def create_pairing(self):
        code = secrets.token_urlsafe(18)
        with self.transaction() as db:
            db.execute('DELETE FROM pairings WHERE expires<?', (self.now(),))
            db.execute('INSERT INTO pairings VALUES(?,?)', (digest(code), self.now() + 600))
            self._audit(db, 'device.pairing', '', {})
        return {'code': code, 'expires_at': self.now() + 600, 'protocol_version': 1}

    def pair(self, payload):
        if payload.get('protocol_version') != 1:
            raise GitError('Agent 协议版本不支持', 409, 'protocol_mismatch')
        name = text(payload.get('name'), '设备名称', maximum=200)
        code = text(payload.get('code'), '配对码', maximum=200)
        token = secrets.token_urlsafe(32)
        with self.transaction() as db:
            row = db.execute('SELECT expires FROM pairings WHERE code_hash=?', (digest(code),)).fetchone()
            if row is None or row[0] < self.now():
                raise GitError('配对码无效或已过期', 401, 'invalid_pairing')
            db.execute('DELETE FROM pairings WHERE code_hash=?', (digest(code),))
            item = {'id': identifier(), 'name': name, 'protocol_version': 1, 'capabilities': sorted(OPERATIONS),
                    'created_at': self.now(), 'last_seen': self.now(), 'revoked_at': None}
            db.execute('INSERT INTO devices VALUES(?,?,?)', (item['id'], digest(token), canonical(item)))
            self._audit(db, 'device.paired', item['id'])
            return {'device_id': item['id'], 'token': token, 'protocol_version': 1}

    @staticmethod
    def _device(db, token, device_id=None):
        if not isinstance(token, str) or not token:
            raise GitError('设备凭据无效', 401, 'unauthorized')
        row = db.execute('SELECT data FROM devices WHERE token_hash=?', (digest(token),)).fetchone()
        if row is None:
            raise GitError('设备凭据无效', 401, 'unauthorized')
        item = json.loads(row[0])
        if item['revoked_at'] is not None or (device_id and item['id'] != device_id):
            raise GitError('设备凭据已撤销或不匹配', 401, 'unauthorized')
        return item

    @staticmethod
    def _device_id(db, device_id):
        row = db.execute('SELECT data FROM devices WHERE id=?', (device_id,)).fetchone()
        if row is None or json.loads(row[0])['revoked_at'] is not None:
            raise GitError('设备不存在或已撤销', 404)
        return json.loads(row[0])

    def heartbeat(self, token, payload):
        with self.transaction() as db:
            item = self._device(db, token, payload.get('device_id'))
            if payload.get('protocol_version', 1) != 1:
                raise GitError('Agent 协议版本不支持', 409, 'protocol_mismatch')
            capabilities = payload.get('capabilities', item['capabilities'])
            if not isinstance(capabilities, list) or any(op not in OPERATIONS for op in capabilities):
                raise GitError('Agent capabilities 无效')
            item.update(last_seen=self.now(), capabilities=capabilities)
            db.execute('UPDATE devices SET data=? WHERE id=?', (canonical(item), item['id']))
            return item

    def devices(self):
        with self.connect() as db:
            items = [json.loads(row[0]) for row in db.execute('SELECT data FROM devices ORDER BY rowid')]
        for item in items:
            item['online'] = item['revoked_at'] is None and self.now() - item['last_seen'] <= self.offline_seconds
        return items

    def revoke(self, key):
        with self.transaction() as db:
            row = db.execute('SELECT data FROM devices WHERE id=?', (key,)).fetchone()
            if row is None:
                raise GitError('设备不存在', 404)
            item = json.loads(row[0])
            item['revoked_at'] = self.now()
            db.execute('UPDATE devices SET data=? WHERE id=?', (canonical(item), key))
            for job in self._jobs(db, device_id=key):
                if job['status'] == 'queued':
                    job.update(status='cancelled', finished_at=self.now(), error='设备已撤销')
                    self._save_job(db, job)
                elif job['status'] in ('leased', 'running'):
                    job.update(status='uncertain', error='设备已撤销，需核对执行结果')
                    self._save_job(db, job)
            self._audit(db, 'device.revoked', key)
            return item

    def _reserve(self, db, repository_id, device_id, path):
        self._get(db, 'repositories', repository_id)
        self._device_id(db, device_id)
        path = text(path, '工作区路径')
        for row in db.execute('SELECT data FROM entities WHERE kind="workspaces"'):
            item = json.loads(row[0])
            if item['device_id'] == device_id and item['path'] == path:
                if item['repository_id'] != repository_id:
                    raise GitError('该工作区已关联其他仓库', 409)
                return item
        item = {'id': identifier(), 'repository_id': repository_id, 'device_id': device_id, 'path': path,
                'status': 'pending', 'git_common_dir': '', 'clone_id': '', 'kind': 'clone',
                'snapshot': None, 'sequence': -1, 'created_at': self.now()}
        self._put(db, 'workspaces', item)
        return item

    def register_workspace(self, payload):
        with self.transaction() as db:
            item = self._reserve(db, payload.get('repository_id'), payload.get('device_id'), payload.get('path'))
            job = self._create_job(db, {'workspace_id': item['id'], 'operation': 'register',
                        'idempotency_key': 'register:' + item['id'], 'parameters': {}, 'expected_state': {}})
            return {'workspace': item, 'job': self.public_job(job)}

    def remove_workspace(self, key):
        with self.transaction() as db:
            self._get(db, 'workspaces', key)
            if any(key in (job['workspace_id'], job['parameters'].get('target_workspace_id'))
                   and job['status'] not in TERMINAL for job in self._jobs(db)):
                raise GitError('工作区仍有未完成任务', 409)
            db.execute('DELETE FROM entities WHERE kind="workspaces" AND id=?', (key,))
            self._audit(db, 'workspace.unregister', key)
            return {'id': key, 'removed': True}

    @staticmethod
    def _jobs(db, device_id=None):
        query, values = ('SELECT data FROM jobs ORDER BY rowid', ()) if device_id is None else (
            'SELECT data FROM jobs WHERE device_id=? ORDER BY rowid', (device_id,))
        return [json.loads(row[0]) for row in db.execute(query, values)]

    @staticmethod
    def _save_job(db, job):
        db.execute('UPDATE jobs SET state=?,data=? WHERE id=?', (job['status'], canonical(job), job['id']))

    @staticmethod
    def public_job(job):
        return {key: value for key, value in job.items() if key not in ('lease_token', 'request_hash')}

    def _create_job(self, db, payload):
        operation = payload.get('operation')
        if operation not in OPERATIONS:
            raise GitError('Git 操作不支持')
        parameters = payload.get('parameters', {})
        expected = payload.get('expected_state', {})
        if not isinstance(parameters, dict) or not isinstance(expected, dict):
            raise GitError('任务参数必须为对象')
        request_hash = digest(canonical(payload))
        key = text(payload.get('idempotency_key'), '幂等键', maximum=200)
        row = db.execute('SELECT request_hash,data FROM jobs WHERE idempotency_key=?', (key,)).fetchone()
        if row:
            if row[0] != request_hash:
                raise GitError('同一幂等键对应不同请求', 409, 'idempotency_conflict')
            return json.loads(row[1])
        if self._maintenance(db) and operation not in READ_OPERATIONS:
            raise GitError('服务维护中，暂不接受写任务', 409)
        if operation == 'clone':
            workspace = self._reserve(db, payload.get('repository_id'), payload.get('device_id'), parameters.get('path'))
        else:
            workspace = self._get(db, 'workspaces', payload.get('workspace_id', ''))
        if payload.get('device_id') and workspace['device_id'] != payload['device_id']:
            raise GitError('任务设备与工作区不匹配', 409)
        self._device_id(db, workspace['device_id'])
        if operation == 'worktree':
            target = self._reserve(db, workspace['repository_id'], workspace['device_id'], parameters.get('path'))
            parameters = dict(parameters, target_workspace_id=target['id'])
        if operation in ('commit', 'push', 'branch', 'worktree', 'ff_update') and 'head' not in expected:
            raise GitError('写操作必须提供预期 HEAD')
        if operation == 'commit' and not all(k in expected for k in ('index', 'files', 'paths')):
            raise GitError('提交需要预览返回的 index/files/paths 前置条件')
        job = {'id': identifier(), 'device_id': workspace['device_id'], 'workspace_id': workspace['id'],
               'repository_id': workspace['repository_id'], 'operation': operation, 'parameters': parameters,
               'expected_state': expected, 'idempotency_key': key, 'request_hash': request_hash, 'status': 'queued',
               'attempt': 0, 'lease_token': None, 'lease_until': None, 'created_at': self.now(),
               'updated_at': self.now(), 'result': None, 'error': None}
        db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)', (job['id'], job['device_id'], job['workspace_id'],
                   job['status'], key, request_hash, canonical(job)))
        self._audit(db, 'job.created', job['id'], {'operation': operation})
        return job

    def create_job(self, payload):
        with self.transaction() as db:
            return self.public_job(self._create_job(db, payload))

    def _expire(self, db):
        for job in self._jobs(db):
            if job['status'] in ('leased', 'running') and job['lease_until'] < self.now():
                job.update(status='uncertain', error='设备任务租约到期，等待核对执行结果', updated_at=self.now())
                self._save_job(db, job)

    def claim(self, token, payload):
        with self.transaction() as db:
            device = self._device(db, token, payload.get('device_id'))
            self._expire(db)
            jobs = self._jobs(db, device['id'])
            for active in jobs:
                if active['status'] == 'leased':
                    ws = self._get(db, 'workspaces', active['workspace_id'])
                    return dict(active, workspace=ws, repository=self._get(db, 'repositories', ws['repository_id']))
                if active['status'] == 'running':
                    return None
            uncertain = [job for job in jobs if job['status'] == 'uncertain']
            blocked = set()
            for job in uncertain:
                try:
                    ws = self._get(db, 'workspaces', job['workspace_id'])
                    blocked.add(ws.get('git_common_dir') or ws['id'])
                except GitError:
                    blocked.add(job['workspace_id'])
            for job in jobs:
                if job['status'] != 'queued' or job['operation'] not in device['capabilities']:
                    continue
                ws = self._get(db, 'workspaces', job['workspace_id'])
                if job['operation'] not in READ_OPERATIONS and (
                        self._maintenance(db) or (ws.get('git_common_dir') or ws['id']) in blocked):
                    continue
                job.update(status='leased', attempt=job['attempt'] + 1, lease_token=secrets.token_urlsafe(32),
                           lease_until=self.now() + self.lease_seconds, updated_at=self.now())
                self._save_job(db, job)
                return dict(job, workspace=ws, repository=self._get(db, 'repositories', ws['repository_id']))
            return None

    def _owned_job(self, db, token, payload):
        device = self._device(db, token, payload.get('device_id'))
        row = db.execute('SELECT data FROM jobs WHERE id=?', (payload.get('job_id'),)).fetchone()
        if row is None:
            raise GitError('任务不存在', 404)
        job = json.loads(row[0])
        if (job['device_id'] != device['id'] or job['attempt'] != payload.get('attempt') or
                not isinstance(payload.get('lease_token'), str) or
                not secrets.compare_digest(job.get('lease_token') or '', payload['lease_token'])):
            raise GitError('任务领取凭据无效', 403)
        return job

    def started(self, token, payload):
        return self.renew(token, payload, start=True)

    def renew(self, token, payload, start=False):
        with self.transaction() as db:
            job = self._owned_job(db, token, payload)
            if job['status'] not in ('leased', 'running'):
                raise GitError('任务已结束或需要核对', 409)
            if start:
                job['status'] = 'running'
            job.update(lease_until=self.now() + self.lease_seconds, updated_at=self.now())
            self._save_job(db, job)
            return self.public_job(job)

    def _snapshot(self, db, device_id, key, snapshot, metadata=None, sequence=None):
        ws = self._get(db, 'workspaces', key)
        if ws['device_id'] != device_id:
            raise GitError('工作区不属于该设备', 403)
        if not isinstance(snapshot, dict):
            raise GitError('工作区快照必须为对象')
        sequence = snapshot.get('sequence') if sequence is None else sequence
        if type(sequence) is not int or sequence < 0:
            raise GitError('工作区快照需要非负序号')
        if sequence <= ws['sequence']:
            return ws
        if metadata and metadata.get('path'):
            for row in db.execute('SELECT data FROM entities WHERE kind="workspaces" AND id<>?', (key,)):
                other = json.loads(row[0])
                if other['device_id'] == device_id and other['path'] == metadata['path']:
                    raise GitError('工作目录已经登记为另一个工作区', 409, 'workspace_conflict')
        if metadata:
            for field in ('path', 'git_common_dir', 'clone_id', 'kind'):
                if field in metadata:
                    ws[field] = text(metadata[field], field, empty=field == 'clone_id')
        ws.update(snapshot=snapshot, sequence=sequence, status='ready', observed_at=self.now())
        self._put(db, 'workspaces', ws)
        return ws

    def snapshot(self, token, payload):
        with self.transaction() as db:
            device = self._device(db, token, payload.get('device_id'))
            return self._snapshot(db, device['id'], payload.get('workspace_id'), payload.get('snapshot'),
                                  payload.get('workspace'), payload.get('sequence'))

    def complete(self, token, payload):
        with self.transaction() as db:
            job = self._owned_job(db, token, payload)
            state = payload.get('status')
            if state not in ('succeeded', 'failed', 'uncertain', 'cancelled'):
                raise GitError('任务完成状态无效')
            result = payload.get('result') or {}
            if not isinstance(result, dict):
                raise GitError('任务结果必须为对象')
            if job.get('manually_resolved'):
                if not job.get('late_result_received'):
                    self._audit(db, 'job.late_result', job['id'], {'reported_status': state})
                    job['late_result_received'] = True
                    self._save_job(db, job)
                return self.public_job(job)
            if job['status'] in TERMINAL:
                if job['status'] != state or job['result'] != result:
                    raise GitError('任务已有不同完成结果', 409)
                return self.public_job(job)
            if state == 'succeeded' and isinstance(result.get('snapshot'), dict):
                metadata = result.get('workspace') or {}
                key = metadata.get('id') or job['workspace_id']
                if key not in (job['workspace_id'], job['parameters'].get('target_workspace_id')):
                    raise GitError('任务结果工作区不匹配', 403)
                try:
                    self._snapshot(db, job['device_id'], key, result['snapshot'], metadata)
                except GitError as error:
                    if error.code != 'workspace_conflict':
                        raise
                    state = 'failed'
                    payload = dict(payload, error=str(error))
            job.update(status=state, result=result, error=str(payload.get('error') or '')[:2000] or None,
                       updated_at=self.now(), finished_at=self.now() if state in TERMINAL else None)
            self._save_job(db, job)
            self._audit(db, 'job.' + state, job['id'])
            return self.public_job(job)

    def jobs(self, offset=0, limit=100):
        with self.transaction() as db:
            self._expire(db)
            rows = db.execute('SELECT data FROM jobs ORDER BY rowid DESC LIMIT ? OFFSET ?', (min(limit, 500), offset))
            return [self.public_job(json.loads(row[0])) for row in rows]

    def job(self, key):
        with self.transaction() as db:
            self._expire(db)
            row = db.execute('SELECT data FROM jobs WHERE id=?', (key,)).fetchone()
            if row is None:
                raise GitError('任务不存在', 404)
            return self.public_job(json.loads(row[0]))

    def cancel(self, key):
        with self.transaction() as db:
            row = db.execute('SELECT data FROM jobs WHERE id=?', (key,)).fetchone()
            if row is None:
                raise GitError('任务不存在', 404)
            job = json.loads(row[0])
            if job['status'] == 'queued':
                job.update(status='cancelled', finished_at=self.now())
            elif job['status'] in ('leased', 'running', 'uncertain'):
                job['cancel_requested'] = True
            self._save_job(db, job)
            return self.public_job(job)

    def resolve(self, key, payload):
        with self.transaction() as db:
            row = db.execute('SELECT data FROM jobs WHERE id=?', (key,)).fetchone()
            if row is None:
                raise GitError('任务不存在', 404)
            job = json.loads(row[0])
            if job['status'] != 'uncertain':
                raise GitError('仅待核对任务允许人工确认', 409)
            state = payload.get('status')
            if state not in ('succeeded', 'failed', 'cancelled') or payload.get('confirmed_stopped') is not True:
                raise GitError('请确认旧进程已停止并选择实际结果')
            note = text(payload.get('note'), '核对说明', maximum=2000)
            job.update(status=state, result={'manual': True, 'note': note}, finished_at=self.now(), manually_resolved=True)
            self._save_job(db, job)
            self._audit(db, 'job.resolved', key, {'note': note, 'status': state})
            return self.public_job(job)

    @staticmethod
    def _maintenance(db):
        row = db.execute('SELECT value FROM metadata WHERE key="maintenance"').fetchone()
        return row is not None and row[0] == 'true'

    def set_maintenance(self, enabled):
        if type(enabled) is not bool:
            raise GitError('维护状态必须为布尔值')
        with self.transaction() as db:
            db.execute('INSERT OR REPLACE INTO metadata VALUES("maintenance",?)', ('true' if enabled else 'false',))
        return {'maintenance': enabled}

    def active_jobs(self):
        with self.transaction() as db:
            self._expire(db)
            rows = db.execute('SELECT data FROM jobs WHERE state IN ("leased","running","uncertain")')
            return [self.public_job(json.loads(row[0])) for row in rows]

    def backup(self, destination):
        with self.connect() as source:
            target = sqlite3.connect(str(destination))
            try:
                source.backup(target)
            finally:
                target.close()

    def delivery(self, delivery_id):
        text(delivery_id, 'delivery ID', maximum=200)
        with self.transaction() as db:
            cursor = db.execute('INSERT OR IGNORE INTO deliveries VALUES(?,?)', (delivery_id, self.now()))
            db.execute('DELETE FROM deliveries WHERE created_at<?', (self.now() - 86400 * 7,))
            return cursor.rowcount == 1

    def state(self):
        with self.connect() as db:
            maintenance = self._maintenance(db)
            counts = {row[0]: row[1] for row in db.execute('SELECT kind,COUNT(*) FROM entities GROUP BY kind')}
            counts['jobs'] = db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
        return {'counts': counts, 'truncated': any(value > (100 if key == 'jobs' else 500) for key, value in counts.items()),
                'projects': self.list('projects', limit=500), 'repositories': self.list('repositories', limit=500),
                'workspaces': self.list('workspaces', limit=500), 'devices': self.devices(), 'jobs': self.jobs(),
                'maintenance': maintenance, 'observed_at': self.now()}
