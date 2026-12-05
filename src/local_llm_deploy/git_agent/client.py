"""Outbound Agent protocol. Every mutation retains a device-local result."""
from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

from ..storage import atomic_json
from . import OPERATIONS, PROTOCOL_VERSION
from .journal import Journal
from .workspace import GitWorkspace, GitError, GitUncertain


class AgentError(ValueError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AgentError('Agent 接口不能重定向，请检查中心地址')


def base_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or
            parsed.password or parsed.query or parsed.fragment):
        raise AgentError('中心地址必须是无凭据的 HTTP(S) URL')
    value = url.rstrip('/')
    if not parsed.path or parsed.path == '/':
        value += '/git-agent-api/v1'
    return value


class AgentClient:
    def __init__(self, url, token=None, device_id=None, *, timeout=30):
        self.url = base_url(url)
        self.token = token
        self.device_id = device_id
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def post(self, route, payload=None):
        payload = dict(payload or {})
        if self.device_id:
            payload.setdefault('device_id', self.device_id)
        body = json.dumps(payload, ensure_ascii=False).encode()
        if len(body) > 4 * 1024 * 1024:
            raise AgentError('Agent 请求超过 4 MiB')
        headers = {'Content-Type': 'application/json'}
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        request = Request(self.url + '/' + route.lstrip('/'), body, headers, method='POST')
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise AgentError('中心响应超过上限')
            result = json.loads(raw)
            if not isinstance(result, dict) or 'data' not in result:
                raise AgentError('中心响应格式无效')
            return result['data']
        except HTTPError as exc:
            try:
                data = json.loads(exc.read(8192))
                message = data.get('error', '中心请求失败')
            except (ValueError, AttributeError):
                message = '中心请求失败'
            raise AgentError(f'{exc.code}: {message}', status=exc.code) from None
        except (URLError, OSError, ValueError) as exc:
            if isinstance(exc, AgentError):
                raise
            raise AgentError('无法连接 Git 中心或响应无效') from None


def pair(home, url, code, name, roots):
    home = Path(home).expanduser().resolve()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (home / 'config.json').exists():
        raise AgentError('此目录已经登记 Agent，请使用已有配置或新的状态目录')
    allowed = [str(Path(root).expanduser().resolve()) for root in roots]
    if not allowed or any(not Path(root).is_dir() for root in allowed):
        raise AgentError('至少指定一个存在的允许目录')
    result = AgentClient(url).post('pair', {'code': code, 'name': name, 'protocol_version': PROTOCOL_VERSION})
    token = result['token']
    token_path = home / 'token'
    descriptor = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        handle.write(token + '\n')
    config = {'schema_version': 1, 'url': base_url(url), 'device_id': result['device_id'],
              'name': name, 'roots': allowed, 'poll_seconds': 5}
    atomic_json(home / 'config.json', config)
    (home / 'config.json').chmod(0o600)
    return {key: value for key, value in result.items() if key != 'token'}


class Agent:
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.config = json.loads((self.home / 'config.json').read_text())
        if self.config.get('schema_version') != 1:
            raise AgentError('Agent 配置版本不兼容')
        token_file = self.home / 'token'
        if token_file.is_symlink() or token_file.stat().st_mode & 0o077:
            raise AgentError('Agent 令牌必须是权限 0600 的普通文件')
        self.client = AgentClient(self.config['url'], token_file.read_text().strip(), self.config['device_id'])
        self.journal = Journal(self.home)
        self.workspace = GitWorkspace(self.config['roots'], self.home)
        self.stop_event = threading.Event()
        self.recovery_done = False

    @staticmethod
    def identity(job):
        return {'job_id': job['id'], 'attempt': job['attempt'], 'lease_token': job['lease_token']}

    def _publish_pending(self):
        for row in self.journal.pending():
            job = row['job']
            if row['state'] == 'executing':
                if self.journal.process_alive(row):
                    raise AgentError('先前 Git 子进程仍在运行，暂缓领取任务')
                try:
                    if row['intent']:
                        result = self.workspace.reconcile(job, row['intent'])
                        if result.get('snapshot'):
                            result['snapshot']['sequence'] = self.journal.sequence()
                        self.journal.finish(job['id'], 'succeeded', result)
                    else:
                        self.journal.finish(job['id'], 'uncertain', error='任务执行中断，需要核对实际状态')
                except (GitError, OSError) as exc:
                    self.journal.finish(job['id'], 'uncertain', error=str(exc))
                row = next(item for item in self.journal.pending() if item['id'] == job['id'])
            self.client.post('complete', {**self.identity(job), **row['outcome']})
            self.journal.reported(job['id'])

    def _renew(self, job, done, cancelled):
        interval = max(1, min(10, (job.get('lease_until', time.time() + 30) - time.time()) / 3))
        while not done.wait(interval):
            try:
                result = self.client.post('renew', self.identity(job))
                if result.get('cancel_requested'):
                    cancelled.set()
            except AgentError:
                # The local process owns its work until completion. A failed renew
                # cannot authorize a second execution, and results stay in the journal.
                pass

    def run_job(self, job):
        previous = self.journal.begin(job)
        if previous:
            if previous['attempt'] != job['attempt']:
                raise AgentError('任务已在设备上执行过，请核对旧 attempt，不能重复执行')
            if previous['state'] == 'completed':
                self.client.post('complete', {**self.identity(job), **previous['outcome']})
                self.journal.reported(job['id'])
            else:
                self._publish_pending()
            return
        started = self.client.post('started', self.identity(job))
        if started.get('cancel_requested'):
            self.journal.finish(job['id'], 'cancelled')
            self._publish_pending()
            return
        done = threading.Event()
        cancelled = threading.Event()
        renewing = threading.Thread(target=self._renew, args=(job, done, cancelled), daemon=True)
        renewing.start()
        self.workspace.process_callback = lambda pid: self.journal.process(job['id'], pid)
        self.workspace.intent_callback = lambda intent: self.journal.intent(job['id'], intent)
        self.workspace.cancel_event = cancelled
        try:
            result = self.workspace.execute(job)
            if result.get('snapshot'):
                result['snapshot']['sequence'] = self.journal.sequence()
            self.journal.finish(job['id'], 'succeeded', result)
        except GitUncertain as exc:
            self.journal.finish(job['id'], 'uncertain', error=str(exc))
        except (GitError, OSError, ValueError, KeyError) as exc:
            self.journal.finish(job['id'], 'failed', error=str(exc))
        finally:
            done.set()
            renewing.join(timeout=1)
            self.workspace.process_callback = None
            self.workspace.intent_callback = None
            self.workspace.cancel_event = None
        self._publish_pending()

    def tick(self):
        if not self.recovery_done:
            self.reconcile_uncertain()
            self.recovery_done = True
        self._publish_pending()
        self.client.post('heartbeat', {'protocol_version': PROTOCOL_VERSION, 'capabilities': list(OPERATIONS)})
        for workspace in self.journal.workspaces():
            try:
                snapshot = self.workspace.snapshot(workspace['path'])
                self.client.post('snapshot', {'workspace_id': workspace['id'], 'sequence': self.journal.sequence(),
                                              'snapshot': snapshot, 'workspace': workspace})
            except GitError:
                continue
            except AgentError as error:
                if error.status != 404:
                    raise
                self.journal.forget_workspace(workspace['id'])
        job = self.client.post('claim')
        if job:
            self.run_job(job)
        return job

    def reconcile_uncertain(self, job_id=None):
        results = []
        for row in self.journal.uncertain(job_id):
            if not row['intent'] or self.journal.process_alive(row):
                results.append({'id': row['id'], 'status': 'uncertain'})
                continue
            try:
                result = self.workspace.reconcile(row['job'], row['intent'])
                if result.get('snapshot'):
                    result['snapshot']['sequence'] = self.journal.sequence()
                self.journal.finish(row['id'], 'succeeded', result)
                results.append({'id': row['id'], 'status': 'succeeded'})
            except (GitError, OSError):
                results.append({'id': row['id'], 'status': 'uncertain'})
        return results

    def run(self, *, once=False):
        with self.journal.instance():
            atomic_json(self.home / 'running.json', {'pid': os.getpid(), 'started_at': time.time()})
            try:
                while not self.stop_event.is_set():
                    try:
                        self.tick()
                    except AgentError as exc:
                        if once:
                            raise
                        print(str(exc), flush=True)
                    if once:
                        break
                    self.stop_event.wait(max(1, float(self.config.get('poll_seconds', 5))))
            finally:
                (self.home / 'running.json').unlink(missing_ok=True)
