"""Loopback project API and authenticated device transport, with no inference imports."""
from __future__ import annotations

import argparse
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import socket
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

from ..config import project_paths
from .config import ConfigStore, GitConfigError, ensure_secrets, root_path
from .hosting import GiteaClient
from .store import GitError, GitStore

MAX_BODY = 2 * 1024 * 1024


class ProjectServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, paths):
        if address[0] not in ('127.0.0.1', '::1'):
            raise GitConfigError('项目服务须监听 loopback 地址')
        if ':' in address[0]:
            self.address_family = socket.AF_INET6
        self.paths = paths
        self.config_store = ConfigStore(paths)
        self.config = self.config_store.load()
        ensure_secrets(paths)
        self.store = GitStore(paths, lease_seconds=self.config['lease_seconds'],
                              offline_seconds=self.config['offline_seconds'])
        self.nonces = {}
        self.nonce_lock = threading.Lock()
        self.attempts = {}
        self.attempt_lock = threading.Lock()
        self.reconcile_lock = threading.Lock()
        self.hosting_cache = {}
        self.last_reconcile = 0.0
        super().__init__(address, ProjectHandler)
        self.reconcile_stop = threading.Event()
        self.reconcile_thread = threading.Thread(target=self._reconcile_loop, daemon=True)
        self.reconcile_thread.start()

    def _reconcile_loop(self):
        while not self.reconcile_stop.wait(30):
            try:
                self.refresh_hosting()
            except (GitError, GitConfigError, OSError):
                print('Git hosting refresh unavailable; retrying next interval', file=sys.stderr, flush=True)

    def server_close(self):
        if hasattr(self, 'reconcile_stop'):
            self.reconcile_stop.set()
        super().server_close()

    def refresh_hosting(self):
        if not self.reconcile_lock.acquire(blocking=False):
            return
        try:
            if time.monotonic() - self.last_reconcile < 30:
                return
            config = self.config_store.load()
            client = GiteaClient(config, timeout=3)
            updated = {}
            for repository in self.store.list('repositories', limit=500):
                if self.reconcile_stop.is_set():
                    break
                if repository.get('provider_id') is None:
                    continue
                try:
                    updated[repository['id']] = client.summary(repository)
                    updated[repository['id']]['observed_at'] = time.time()
                    self.store.update_hosting(repository['id'], updated[repository['id']])
                except GitError as error:
                    updated[repository['id']] = {'available': False, 'error': str(error), 'observed_at': time.time()}
            self.hosting_cache = updated
            self.last_reconcile = time.monotonic()
        finally:
            self.reconcile_lock.release()


class ProjectHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self._dispatch()

    do_HEAD = do_GET
    do_POST = do_GET
    do_PUT = do_GET
    do_PATCH = do_GET
    do_DELETE = do_GET

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _body(self):
        lengths = self.headers.get_all('Content-Length', [])
        if self.headers.get('Transfer-Encoding') or len(lengths) > 1:
            raise GitError('请求正文格式无效')
        try:
            length = int(lengths[0]) if lengths else 0
        except ValueError:
            raise GitError('Content-Length 无效') from None
        if length < 0 or length > MAX_BODY:
            raise GitError('请求正文过大', 413)
        if self.command in ('GET', 'HEAD') and length:
            raise GitError('读取请求不接受正文')
        self.connection.settimeout(15)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise GitError('请求正文不完整')
        if raw and self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
            raise GitError('请求需要 application/json', 415)
        try:
            payload = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError())) if raw else {}
            if not isinstance(payload, dict):
                raise ValueError()
        except (ValueError, UnicodeError):
            raise GitError('请求正文必须为 JSON 对象') from None
        return raw, payload

    def _bearer(self):
        values = self.headers.get_all('Authorization', [])
        if len(values) != 1 or not values[0].startswith('Bearer '):
            raise GitError('需要有效 Bearer 凭据', 401, 'unauthorized')
        return values[0][7:]

    def _authorize(self, raw):
        config = self.server.config_store.load()
        if self.headers.get('Authorization'):
            try:
                secret = Path(config['internal_key_file']).read_text().strip()
            except OSError:
                raise GitError('内部认证尚未配置', 503) from None
            if secret and hmac.compare_digest(self._bearer().encode(), secret.encode()):
                return
            raise GitError('内部凭据无效', 401, 'unauthorized')
        values = self.headers.get_all('X-Gateway-App-Authorization', [])
        if len(values) != 1:
            raise GitError('需要项目应用会话', 401, 'unauthorized')
        match = re.fullmatch(r'v1\.(\d{1,12})\.([a-f0-9]{32})\.([a-f0-9]{64})', values[0])
        if not match or abs(time.time() - int(match[1])) > 30:
            raise GitError('项目应用授权无效或已过期', 401)
        app = config['app']
        try:
            key = Path(app['key_file']).read_bytes()
        except OSError:
            raise GitError('项目应用尚未关联网关', 503) from None
        message = '\n'.join(('v1', app['key'], app['prefix'], self.command, self.path,
                             match[1], match[2], hashlib.sha256(raw).hexdigest()))
        signature = hmac.new(key, message.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, match[3]):
            raise GitError('项目应用签名无效', 401)
        with self.server.nonce_lock:
            now = time.time()
            self.server.nonces = {key: expires for key, expires in self.server.nonces.items() if expires > now}
            if match[2] in self.server.nonces:
                raise GitError('项目应用授权已使用', 401)
            if len(self.server.nonces) >= 20000:
                raise GitError('认证请求过多', 429)
            self.server.nonces[match[2]] = now + 60

    def _static(self, path):
        root = root_path(self.server.paths) / 'static'
        allowed = {'/', '/index.html', '/projects.html'}
        try:
            manifest = json.loads((root / 'projects-manifest.json').read_text())
            files = manifest.get('files', [])
            for entry in files:
                name = entry['path'] if isinstance(entry, dict) else entry
                if isinstance(name, str) and re.fullmatch(r'projects-assets/[\w.-]+\.(?:js|css|svg|woff2?)', name):
                    allowed.add('/' + name)
        except (OSError, ValueError, KeyError):
            pass
        if path not in allowed:
            return False
        file = root / ('projects.html' if path in ('/', '/index.html', '/projects.html') else path.lstrip('/'))
        try:
            body = file.read_bytes()
        except OSError:
            raise GitError('项目页面尚未构建', 503) from None
        self.send_response(200)
        self.send_header('Content-Type', mimetypes.guess_type(str(file))[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)
        return True

    def _pair_limit(self):
        key = self.client_address[0]
        now = time.monotonic()
        with self.server.attempt_lock:
            items = [at for at in self.server.attempts.get(key, []) if at > now - 60]
            if len(items) >= 12:
                raise GitError('配对请求过于频繁', 429)
            items.append(now)
            self.server.attempts[key] = items

    def _dispatch(self):
        try:
            parsed = urlsplit(self.path)
            path = parsed.path.rstrip('/') or '/'
            read = self.command in ('GET', 'HEAD')
            raw, payload = self._body()
            if read and path == '/health':
                self._json({'ok': True, 'service': 'git-service', 'schema_version': 1})
                return
            if read and self._static(path):
                return
            if path.startswith('/agent/v1/'):
                data = self._agent(path, payload)
            elif path == '/webhooks/gitea' and self.command == 'POST':
                data = self._webhook(raw)
            else:
                self._authorize(raw)
                data = self._admin(path, payload, parsed.query)
            self._json({'data': data})
        except (GitError, GitConfigError) as error:
            self.close_connection = True
            self._json({'error': str(error), 'code': getattr(error, 'code', 'invalid_config')},
                       getattr(error, 'status', 400))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as error:
            print('Git service request failed: ' + type(error).__name__, file=sys.stderr, flush=True)
            self.close_connection = True
            self._json({'error': '项目服务内部错误，请检查服务日志', 'code': 'internal_error'}, 500)

    def _agent(self, path, payload):
        if self.command != 'POST':
            raise GitError('设备入口需要 POST', 405)
        store = self.server.store
        action = path[len('/agent/v1/'):]
        if action == 'pair':
            self._pair_limit()
            return store.pair(payload)
        methods = {'heartbeat': store.heartbeat, 'claim': store.claim, 'started': store.started,
                   'renew': store.renew, 'complete': store.complete, 'snapshot': store.snapshot}
        method = methods.get(action)
        if method is None:
            raise GitError('设备接口不存在', 404)
        return method(self._bearer(), payload)

    def _webhook(self, raw):
        config = self.server.config_store.load()
        try:
            secret = Path(config['webhook_key_file']).read_bytes().strip()
        except OSError:
            raise GitError('Webhook 尚未配置', 503) from None
        supplied = self.headers.get('X-Gitea-Signature', '')
        if not secret or not hmac.compare_digest(hmac.new(secret, raw, hashlib.sha256).hexdigest(), supplied):
            raise GitError('Webhook 签名无效', 401)
        delivery = self.headers.get('X-Gitea-Delivery', '')
        fresh = self.server.store.delivery(delivery)
        if fresh:
            self.server.last_reconcile = 0
            threading.Thread(target=self.server.refresh_hosting, daemon=True).start()
        return {'accepted': True, 'duplicate': not fresh}

    def _admin(self, path, payload, query):
        store = self.server.store
        read = self.command in ('GET', 'HEAD')
        params = parse_qs(query)
        try:
            offset, limit = int(params.get('offset', ['0'])[0]), int(params.get('limit', ['100'])[0])
            if offset < 0 or not 1 <= limit <= 500:
                raise ValueError()
        except ValueError:
            raise GitError('分页参数无效') from None
        if read and path == '/api/v1/state':
            threading.Thread(target=self.server.refresh_hosting, daemon=True).start()
            return dict(store.state(), hosting=self.server.hosting_cache)
        if path == '/api/v1/projects':
            if read:
                return store.list('projects', offset, limit)
            if self.command == 'POST':
                return store.project(payload)
        match = re.fullmatch(r'/api/v1/projects/([a-f0-9-]+)', path)
        if match:
            if read:
                return store.get('projects', match[1])
            if self.command in ('PUT', 'PATCH'):
                return store.project(payload, match[1])
        if path == '/api/v1/repositories':
            if read:
                return store.list('repositories', offset, limit)
            if self.command == 'POST':
                store.get('projects', payload.get('project_id', ''))
                if 'create_hosted' in payload and type(payload['create_hosted']) is not bool:
                    raise GitError('create_hosted 必须为布尔值')
                if payload.get('create_hosted'):
                    return store.hosted_repository(payload, GiteaClient(self.server.config_store.load()))
                return store.repository(payload)
        if path == '/api/v1/hosting' and read:
            return GiteaClient(self.server.config_store.load()).connection()
        if path == '/api/v1/pairings' and self.command == 'POST':
            return store.create_pairing()
        if path == '/api/v1/devices' and read:
            return store.devices()
        match = re.fullmatch(r'/api/v1/devices/([a-f0-9-]+)', path)
        if match and self.command == 'DELETE':
            return store.revoke(match[1])
        if path == '/api/v1/workspaces':
            if read:
                return store.list('workspaces', offset, limit)
            if self.command == 'POST':
                return store.register_workspace(payload)
        match = re.fullmatch(r'/api/v1/workspaces/([a-f0-9-]+)', path)
        if match:
            if read:
                return store.get('workspaces', match[1])
            if self.command == 'DELETE':
                return store.remove_workspace(match[1])
        if path == '/api/v1/jobs':
            if read:
                return store.jobs(offset, limit)
            if self.command == 'POST':
                return store.create_job(payload)
        match = re.fullmatch(r'/api/v1/jobs/([a-f0-9-]+)(?:/(cancel|reconcile))?', path)
        if match:
            if read and not match[2]:
                return store.job(match[1])
            if self.command == 'POST' and match[2] == 'cancel':
                return store.cancel(match[1])
            if self.command == 'POST' and match[2] == 'reconcile':
                return store.resolve(match[1], payload)
        if path == '/api/v1/maintenance' and self.command == 'POST':
            return store.set_maintenance(payload.get('enabled'))
        raise GitError('项目接口不存在或方法不支持', 404)


def make_server(paths, host=None, port=None):
    config = ConfigStore(paths).load()
    return ProjectServer((host or config['listen']['host'], config['listen']['port'] if port is None else port), paths)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Git project service')
    parser.add_argument('--project-root')
    parser.add_argument('--host')
    parser.add_argument('--port', type=int)
    args = parser.parse_args(argv)
    server = make_server(project_paths(args.project_root), args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
