"""HTTP composition root. Routing, scheduling, discovery and relay live separately."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import os
import queue
import re
import socket
import struct
import threading
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from local_llm_deploy.config import ConfigError, load_catalog, project_paths
from local_llm_deploy.observability import AccessLogger, log
from .app_registry import AppRegistrationStore, load_mounted_apps
from .apps import (knowledge_backend_url, knowledge_timeout, knowledge_upstream,
                   match_app, matches_prefix, rewrite_legacy, slash_redirect)
from .guide import build_guide, render_guide, wants_html
from .mcp_guide import MCPGuide
from .home import render_home
from .device_workbenches import dispatch as dispatch_device_workbenches
from .mounted_auth import MountedAppAuth, enabled as mounted_auth_enabled, SESSION as APP_SESSION
from .native_devices import NativeDeviceGateways
from .auth import ApiAuth, BackendAuthError, ConsoleSessions, backend_credentials
from .chat_store import ChatStore, MAX_BYTES as CHAT_MAX_BYTES, chat_target, parse_payload
from .discovery import Discovery
from .video import VideoApp
from .proxies import (ProxyCatalog, is_service_path, parse_service_request, path_allowed,
                      service_backend_url)
from .service_browser import (
    ServiceWriter, asset_redirect, bearer_is_gateway_key, browser_authorized, local_browser_navigation,
    session_cookie, upstream_headers,
)
from .websocket import forward_websocket
from .monitoring import Monitoring
from .monitor_api import MonitorAPI, monitor_target
from .mcp_admin import MCPAdminAPI, authorize as authorize_mcp_admin, is_admin_path
from .agents_api import AgentMonitor
from . import git_admin
from .routing import Router, RoutingError, normalize_proxy_path
from .scheduling import Scheduler, QueueFull, BackendUncertain, estimate_kv_tokens
from .settings import GatewaySettings
from .transport import ResponseWriter, Transport, _client_disconnected


class GatewayContext:
    def __init__(self, paths=None, *, settings=None, specs=None, proxies=None, discovery=None,
                 scheduler=None, transport=None, auth=None, monitoring=None,
                 spec_loader=None, registry_ttl=30, clock=time.monotonic, monitor_api=None,
                 video=None, apps=None, app_loader=None, agent_monitor=None, mcp_admin=None, mcp_guide=None):
        self.paths = paths or project_paths()
        self.settings = settings or GatewaySettings.from_env()
        # Registry refresh is atomic; runtime scheduling limits remain owned
        # by this process until restart.
        self._catalog_lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._registry_attempt_at = self._registry_success_at = int(time.time() * 1000)
        self._registry_error = None
        self._spec_loader = spec_loader or (None if specs is not None else load_catalog)
        self._registry_ttl, self._clock = registry_ttl, clock
        self._loaded_at = clock()
        self._video_injected = video is not None
        if specs is not None:
            self.specs = specs
            self.proxies = {} if proxies is None else proxies
            self.apps = {} if apps is None else apps
            self._app_loader = None
        else:
            loaded = self._spec_loader(self.paths.registry)
            self.specs, self.proxies = loaded if isinstance(loaded, tuple) else (loaded, {})
            self._app_loader = app_loader or load_mounted_apps
            self.apps = apps if apps is not None else self._app_loader(self.paths.registry)
        self.proxy_catalog = ProxyCatalog(self.proxies, ttl=self.settings.discovery_ttl, clock=clock)
        self.discovery = discovery or Discovery(self.paths, self.specs, self.settings)
        self.scheduler = scheduler or Scheduler(self.settings)
        self.scheduler.register_models(self.specs)
        self.router = Router(self.specs, self.settings)
        self.transport = transport or Transport(self.settings)
        self.auth = auth or ApiAuth(self.paths.api_key)
        self.console_sessions = ConsoleSessions(self.auth)
        self.mounted_auth = MountedAppAuth(self.auth)
        self.native_devices = NativeDeviceGateways(self)
        self.chat_store = ChatStore(self.paths)
        self.mcp_admin = mcp_admin or MCPAdminAPI(self)
        self.mcp_guide = mcp_guide or MCPGuide(self.paths)
        self.monitoring = monitoring or Monitoring(self.discovery, self.scheduler, self.settings)
        self.monitor_api = monitor_api or MonitorAPI(self)
        self.agent_monitor = agent_monitor or AgentMonitor()
        self.agent_monitor.start()
        self.video = video if video is not None else VideoApp.from_settings(
            self.settings, next((item for item in self.apps.values() if item.kind == 'video'), None))
        self.logger = AccessLogger(self.settings.access_log, capture_bytes=self.settings.capture_bytes,
                                   log_body=self.settings.log_body)

    def catalog_snapshot(self):
        with self._catalog_lock:
            now = int(time.time() * 1000)
            return dict(self.specs), {
                'last_attempt_at': self._registry_attempt_at,
                'last_success_at': self._registry_success_at,
                'stale_after_ms': max(90000, int(self._registry_ttl * 3000)),
                'stale': bool(self._registry_error or (self._spec_loader is not None and
                              now - self._registry_success_at > max(90000, self._registry_ttl * 3000))),
                'error': self._registry_error}

    def refresh(self):
        if self._spec_loader is None or self._clock() - self._loaded_at < self._registry_ttl:
            return
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            if self._clock() - self._loaded_at < self._registry_ttl:
                return
            self._loaded_at = self._clock()
            with self._catalog_lock:
                self._registry_attempt_at = int(time.time() * 1000)
            try:
                loaded = self._spec_loader(self.paths.registry)
            except (OSError, ValueError):
                with self._catalog_lock:
                    self._registry_error = {'code': 'registry_invalid',
                                            'message': 'Registry refresh failed; last validated configuration is retained'}
                log.warning('Registry refresh failed; keeping last validated configuration')
                return
            if isinstance(loaded, tuple):
                candidate, candidate_proxies = loaded
            else:
                candidate, candidate_proxies = loaded, self.proxies
            router = Router(candidate, self.settings)
            with self._catalog_lock:
                self.scheduler.register_models(candidate)
                if hasattr(self.discovery, 'update_specs'):
                    self.discovery.update_specs(candidate)
                self.specs, self.router, self.proxies = candidate, router, candidate_proxies
                self.proxy_catalog.update(candidate_proxies)
                if self._app_loader is not None:
                    self.apps = self._app_loader(self.paths.registry)
                    if not self._video_injected:
                        self.video = VideoApp.from_settings(
                            self.settings,
                            next((item for item in self.apps.values() if item.kind == 'video'), None),
                        )
                self._registry_success_at = int(time.time() * 1000)
                self._registry_error = None
        finally:
            self._refresh_lock.release()

    def reload_apps(self):
        if self._app_loader is None:
            return
        apps = self._app_loader(self.paths.registry)
        with self._catalog_lock:
            self.apps = apps
            if not self._video_injected:
                self.video = VideoApp.from_settings(
                    self.settings, next((item for item in apps.values() if item.kind == 'video'), None))

    def resolve(self, path, method, body, headers):
        self.refresh()
        with self._catalog_lock:
            router = self.router
        models = self.discovery.models()
        unavailable = dict(getattr(self.discovery, 'unavailable', {}))
        return router.resolve(path, method, body, headers, models, unavailable)


PUBLIC_READ_API = frozenset(('/api/models', '/api/system', '/api/guide'))


class ProxyHandler(SimpleHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def __init__(self, *args, context=None, **kwargs):
        self.context = context
        super().__init__(*args, directory=str(context.paths.static), **kwargs)

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            self.close_connection = True

    def do_GET(self):
        self.dispatch()

    def do_HEAD(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def do_PUT(self):
        self.dispatch()

    def do_PATCH(self):
        self.dispatch()

    def do_DELETE(self):
        self.dispatch()

    def do_OPTIONS(self):
        self.dispatch()

    def do_TRACE(self):
        self.dispatch()

    def do_CONNECT(self):
        self.dispatch()

    def send_response(self, code, message=None):
        self._response_status = code
        super().send_response(code, message)

    def end_headers(self):
        if self.close_connection:
            self.send_header('Connection', 'close')
        cache_control = getattr(self, '_static_cache_control', None)
        if cache_control and getattr(self, '_response_status', None) in (200, 304):
            self.send_header('Cache-Control', cache_control)
        if getattr(self, '_console_response', False) and getattr(self, '_response_status', 0) >= 400:
            self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def log_message(self, fmt, *args):
        # Never log the raw URL query or request/authorization headers.
        log.debug('HTTP %s %s', self.command, urlsplit(self.path).path)

    def handle_expect_100(self):
        # Validate credentials and size before accepting an upload, including
        # Expect: 100-continue clients. The regular dispatcher repeats checks.
        writer = ResponseWriter(self)
        self._console_response = urlsplit(self.path).path.startswith(('/console-api', '/chat-api', '/mcp-admin-api'))
        try:
            if git_admin.is_git_path(urlsplit(self.path).path):
                git_admin.preflight(self)
                return super().handle_expect_100()
            if is_admin_path(urlsplit(self.path).path):
                authorize_mcp_admin(self)
                return super().handle_expect_100()
            if is_service_path(self.path):
                spec, _remainder = self._service_target(normalize_proxy_path(self.path))
                self._service_content_length(spec.max_body_bytes)
                return super().handle_expect_100()
            app, _mode = match_app(self.path, self.context.apps)
            path = urlsplit(self.path if app is not None else normalize_proxy_path(self.path)).path
            if app is not None and app.kind == 'device-gateway':
                self.context.native_devices.preflight(self, app)
            elif app is not None and mounted_auth_enabled(app):
                target = knowledge_backend_url(self.path, app.upstream.rstrip('/'), app.prefix)
                if urlsplit(target).path != APP_SESSION:
                    self.context.mounted_auth.headers(self, app, target, None)
            if app is not None and self._known_console_authorization():
                raise RoutingError(401, f'Console session does not authorize {app.kind} requests')
            if path == '/console-api' or path.startswith('/console-api/'):
                self._console_session_target(normalize_proxy_path(self.path))
            if path == '/chat-api' or path.startswith('/chat-api/'):
                self._chat_request_target(normalize_proxy_path(self.path))
            if (path.startswith(('/api/', '/v1/', '/monitor-api/', '/gateway-api/')) or path in ('/monitor-api', '/gateway-api')) and path not in PUBLIC_READ_API:
                if not self._authorized(path):
                    self.close_connection = True
                    writer.error(401, 'Invalid API key', code='invalid_request_error')
                    return False
            if path == '/monitor-api' or path.startswith('/monitor-api/'):
                if self.command not in ('GET', 'HEAD'):
                    raise RoutingError(405, 'Read-only endpoint')
                if self._content_length():
                    raise RoutingError(400, 'Monitor requests must not contain a body')
                monitor_target(normalize_proxy_path(self.path))
            self._content_length()
        except RoutingError as exc:
            self.close_connection = True
            writer.error(exc.status, str(exc))
            return False
        return super().handle_expect_100()

    def _authorized(self, path):
        authorization = self.headers.get('Authorization')
        if path == '/chat-api' or path.startswith('/chat-api/'):
            # A missing model API key leaves inference open, but never grants
            # anonymous access to private chat history.
            if len(self.headers.get_all('Authorization', [])) != 1:
                return False
            return (self.context.auth.matches_configured_key(authorization) or
                    self.context.console_sessions.authorized(self, path))
        if self.context.console_sessions.is_session_authorization(authorization):
            if self.context.auth.matches_configured_key(authorization):
                return True
            return self.context.console_sessions.authorized(self, path)
        return self.context.auth.authorized(authorization)

    def _known_console_authorization(self):
        authorization = self.headers.get('Authorization')
        return (self.context.console_sessions.recognizes(authorization) and
                not self.context.auth.matches_configured_key(authorization))

    def _console_session_target(self, request_path):
        self._console_response = True
        if not self.context.console_sessions.local_origin(self, issuing=True):
            raise RoutingError(403, 'Automatic console access requires a direct same-origin localhost connection')
        if request_path != '/console-api/v1/session':
            raise RoutingError(404, 'Unknown console endpoint')
        if self.command != 'POST':
            raise RoutingError(405, 'Method not allowed')
        if self._content_length():
            raise RoutingError(400, 'Console session requests must not contain a body')

    def _chat_request_target(self, request_path):
        self._console_response = True
        try:
            authorized = self._authorized(urlsplit(request_path).path)
        except (OSError, UnicodeError):
            raise RoutingError(503, 'Chat history credentials are unavailable') from None
        if not authorized:
            raise RoutingError(401, 'Chat history requires an API key or local console session')
        identifier = chat_target(request_path, self.command)
        length = self._content_length()
        if length > CHAT_MAX_BYTES:
            raise RoutingError(413, 'Chat history request exceeds 8 MiB limit')
        if self.command == 'GET':
            if length:
                raise RoutingError(400, 'Chat history reads must not contain a body')
        else:
            content_types = self.headers.get_all('Content-Type', [])
            if len(content_types) != 1 or content_types[0].split(';', 1)[0].strip().lower() != 'application/json':
                raise RoutingError(415, 'Chat history writes require application/json')
            if not length:
                raise RoutingError(400, 'Chat history request body is required')
        return identifier

    def _content_length(self, limit=None):
        if self.headers.get('Transfer-Encoding'):
            raise RoutingError(400, 'Chunked request bodies are not supported')
        values = self.headers.get_all('Content-Length', [])
        if len(values) > 1:
            raise RoutingError(400, 'Duplicate Content-Length')
        try:
            length = int(values[0]) if values else 0
        except ValueError:
            raise RoutingError(400, 'Invalid Content-Length') from None
        if length < 0:
            raise RoutingError(400, 'Invalid Content-Length')
        ceiling = self.context.settings.max_body_bytes if limit is None else limit
        if length > ceiling:
            raise RoutingError(413, 'Request body exceeds configured size limit')
        return length

    def _body(self, limit=None):
        length = self._content_length(limit)
        body = self.rfile.read(length) if length else None
        if length and len(body) != length:
            raise RoutingError(400, 'Incomplete request body')
        return body

    def _service_content_length(self, limit=None):
        encodings = self.headers.get_all('Transfer-Encoding', [])
        if not encodings:
            return self._content_length(limit)
        if (len(encodings) != 1 or encodings[0].strip().lower() != 'chunked' or
                self.headers.get_all('Content-Length', [])):
            raise RoutingError(400, 'Invalid service request framing')
        return None

    def _service_body(self, limit=None):
        length = self._service_content_length(limit)
        if length is not None:
            return self._body(limit)
        ceiling = self.context.settings.max_body_bytes if limit is None else limit
        body = bytearray()
        while True:
            line = self.rfile.readline(8193)
            size_text = line.split(b';', 1)[0].strip()
            if (len(line) > 8192 or not line.endswith(b'\r\n') or
                    not re.fullmatch(rb'[0-9a-fA-F]+', size_text)):
                raise RoutingError(400, 'Invalid chunk size')
            size = int(size_text, 16)
            if len(body) + size > ceiling:
                raise RoutingError(413, 'Request body exceeds configured size limit')
            if size == 0:
                # Accept bounded trailers but never merge them into trusted headers.
                trailer_bytes = 0
                while True:
                    trailer = self.rfile.readline(8193)
                    trailer_bytes += len(trailer)
                    if len(trailer) > 8192 or trailer_bytes > 65536 or not trailer.endswith(b'\r\n'):
                        raise RoutingError(400, 'Invalid chunk trailers')
                    if trailer == b'\r\n':
                        return bytes(body)
                    if b':' not in trailer or trailer[:1] in (b' ', b'\t'):
                        raise RoutingError(400, 'Invalid chunk trailers')
            chunk = self.rfile.read(size)
            if len(chunk) != size or self.rfile.read(2) != b'\r\n':
                raise RoutingError(400, 'Incomplete chunked request body')
            body.extend(chunk)

    def _websocket_requested(self):
        upgrades = [v.strip().lower() for v in self.headers.get_all('Upgrade', [])]
        if len(upgrades) != 1 or upgrades[0] != 'websocket':
            return False
        connections = [v.strip().lower() for v in self.headers.get('Connection', '').split(',')]
        return 'upgrade' in connections

    def _stream_agent_events(self, writer):
        """Upgrade to WebSocket and stream agent events."""
        ctx = self.context
        if not self._websocket_requested():
            raise RoutingError(400, 'WebSocket upgrade required')

        # WebSocket handshake
        key = self.headers.get('Sec-WebSocket-Key')
        if not key:
            raise RoutingError(400, 'Missing Sec-WebSocket-Key header')

        accept = base64.b64encode(
            hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()
        ).decode()

        self.send_response(101, 'Switching Protocols')
        self.send_header('Upgrade', 'websocket')
        self.send_header('Connection', 'Upgrade')
        self.send_header('Sec-WebSocket-Accept', accept)
        self.end_headers()

        # Subscribe to agent events
        q = queue.Queue(maxsize=100)
        ctx.agent_monitor.subscribe(q)

        # Send initial snapshot
        try:
            snapshot = ctx.agent_monitor.snapshot()
            self._send_ws_frame(json.dumps({'type': 'snapshot', 'data': snapshot}).encode())

            # Stream events
            sock = self.connection
            sock.settimeout(30)

            while True:
                try:
                    event = q.get(timeout=25)
                    self._send_ws_frame(json.dumps(event).encode())
                except queue.Empty:
                    # Send ping to keep connection alive
                    self._send_ws_frame(b'', opcode=0x9)
                except (BrokenPipeError, ConnectionResetError, socket.timeout):
                    break
        finally:
            ctx.agent_monitor.unsubscribe(q)

    def _send_ws_frame(self, data, opcode=0x1):
        """Send a WebSocket frame (text or ping)."""
        frame = bytearray()
        frame.append(0x80 | opcode)  # FIN + opcode

        length = len(data)
        if length < 126:
            frame.append(length)
        elif length < 65536:
            frame.append(126)
            frame.extend(struct.pack('>H', length))
        else:
            frame.append(127)
            frame.extend(struct.pack('>Q', length))

        frame.extend(data)
        self.wfile.write(bytes(frame))
        self.wfile.flush()


    def _service_headers(self, spec):
        return upstream_headers(self, spec)

    def _service_target(self, request_path):
        ctx = self.context
        ctx.refresh()
        key, remainder = parse_service_request(request_path)
        spec = None if key is None else ctx.proxies.get(key)
        console = self._known_console_authorization()
        if spec is not None and browser_authorized(self, spec):
            pass
        elif spec is not None and spec.auth_console and console:
            pass
        elif not self._authorized(urlsplit(request_path).path):
            raise RoutingError(401, 'Invalid API key', code='invalid_request_error')
        elif console:
            raise RoutingError(401, 'Console session does not authorize service requests')
        if spec is None:
            raise RoutingError(404, 'Unknown service endpoint')
        if any(value.strip().lower() == 'websocket' for value in self.headers.get_all('Upgrade', [])):
            if not spec.websocket:
                raise RoutingError(501, 'WebSocket proxying is not enabled for this service')
            if not self._websocket_requested():
                raise RoutingError(400, 'Invalid WebSocket handshake')
        if self.command not in spec.methods:
            raise RoutingError(405, 'Method not allowed')
        if not path_allowed(spec.paths, remainder):
            raise RoutingError(404, 'Unknown service endpoint')
        if spec.raw.get('health_check', True) and ctx.proxy_catalog.availability(key) != 'healthy':
            raise RoutingError(503, 'Service is not ready')
        return spec, remainder

    def _dispatch_service(self, writer, request_path):
        ctx = self.context
        try:
            spec, remainder = self._service_target(request_path)
        except RoutingError as exc:
            key, _ = parse_service_request(request_path)
            spec = ctx.proxies.get(key)
            if exc.status == 401 and spec is not None and spec.raw.get('browser'):
                self.close_connection = True
                writer.start(401, {'WWW-Authenticate': 'Basic realm="Gateway service", charset="UTF-8"',
                                   'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store'})
                writer.write('请登录：用户名任意，密码为网关 API Key。'.encode())
                writer.finish()
                return
            raise
        cookie = None
        if spec.raw.get('browser') and (
                self.headers.get('Authorization', '').startswith('Basic ') or bearer_is_gateway_key(self) or
                local_browser_navigation(self)):
            cookie = session_cookie(self, spec)
        writer = ServiceWriter(writer, spec, cookie)
        if urlsplit(request_path).path == spec.prefix and self.command in ('GET', 'HEAD'):
            writer.start(308, {'Location': './' + spec.key + '/' +
                              ('?' + urlsplit(request_path).query if urlsplit(request_path).query else '')})
            writer.finish()
            return
        timeout = spec.timeout if spec.timeout is not None else ctx.settings.api_timeout
        target = service_backend_url(spec, parse_service_request(self.path)[1])
        headers = self._service_headers(spec)
        if self._websocket_requested():
            forward_websocket(self, writer, target, headers, ctx.settings, timeout)
            return
        body = self._service_body(spec.max_body_bytes)
        ctx.transport.forward(self, writer, target, self.command, body, headers, timeout=timeout)

    def _dispatch_registered_apps(self, writer, path):
        if not self._authorized(path) or self._known_console_authorization():
            raise RoutingError(401, 'Invalid API key', code='invalid_request_error')
        store = AppRegistrationStore(self.context.paths.registry)
        prefix = '/gateway-api/v1/apps'
        try:
            if path == prefix and self.command == 'GET':
                rows = [{
                    'key': spec.key, 'alias': spec.alias, 'kind': spec.kind,
                    'prefix': spec.prefix, 'endpoint': spec.endpoint, 'upstream': spec.upstream,
                    'auth': spec.raw.get('auth'),
                } for spec in store.list_registered().values()]
                self._json(writer, {'apps': sorted(rows, key=lambda row: row['key'])})
                return
            if path == prefix:
                raise RoutingError(405, 'Method not allowed')
            if not path.startswith(prefix + '/'):
                raise RoutingError(404, 'Not found')
            key = path[len(prefix) + 1:]
            if '/' in key or not key:
                raise RoutingError(404, 'Not found')
            if self.command == 'PUT':
                spec = store.register(key, parse_payload(self._body()))
                self.context.reload_apps()
                self._json(writer, {
                    'key': spec.key, 'alias': spec.alias, 'kind': spec.kind,
                    'prefix': spec.prefix, 'endpoint': spec.endpoint, 'upstream': spec.upstream,
                    'auth': spec.raw.get('auth'),
                })
                return
            if self.command == 'DELETE':
                store.remove(key)
                self.context.reload_apps()
                self._json(writer, {'deleted': True, 'key': key})
                return
            raise RoutingError(405, 'Method not allowed')
        except ConfigError as exc:
            raise RoutingError(400, str(exc)) from None

    def _serve_published_app(self, app, filename, missing):
        remainder = urlsplit(self.path).path[len(app.prefix):] or '/'
        if remainder not in ('/', '/index.html'):
            raise RoutingError(404, 'Not found')
        page = self.context.paths.static / filename
        if not page.is_file():
            raise RoutingError(404, missing)
        self._send_document(page.read_bytes())

    def _redirect_published_page(self, path, filename, kind):
        if path != filename or self.command not in ('GET', 'HEAD'):
            return False
        app = next((item for item in self.context.apps.values() if item.kind == kind), None)
        if app is None:
            return False
        query = urlsplit(self.path).query
        location = app.endpoint + (('?' + query) if query else '')
        self._static_cache_control = 'no-cache'
        self.send_response(301)
        self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        self.end_headers()
        return True

    def _send_document(self, body):
        self._static_cache_control = 'no-cache'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _send_guide(self, writer):
        ctx = self.context
        with ctx._catalog_lock:
            apps, proxies, specs = dict(ctx.apps), dict(ctx.proxies), dict(ctx.specs)
        payload = build_guide(apps, proxies, specs, ctx.discovery.models(),
                              mcp_hub=ctx.mcp_guide.snapshot(self.headers.get('Host')))
        if wants_html(self.headers.get('Accept')):
            self._send_document(render_guide(payload))
            return
        self._json(writer, payload)

    def _json(self, writer, payload):
        writer.start(200, {'Content-Type': 'application/json', 'Cache-Control': 'no-store'})
        writer.write(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode())
        writer.finish()

    def dispatch(self):
        ctx = self.context
        self._static_cache_control = None
        self._console_response = urlsplit(self.path).path.startswith(('/console-api', '/chat-api', '/mcp-admin-api'))
        writer = ResponseWriter(self)
        self.connection.settimeout(ctx.settings.client_write_timeout)
        path = urlsplit(self.path).path
        try:
            if git_admin.is_git_path(path):
                git_admin.dispatch(self, writer)
                return
            if is_admin_path(path):
                ctx.mcp_admin.dispatch(self, writer)
                return
            if path in ('/mcp-hub', '/mcp-hub/'):
                if self.command not in ('GET', 'HEAD'):
                    raise RoutingError(405, 'Method not allowed')
                if path == '/mcp-hub':
                    writer.start(308, {'Location': '/mcp-hub/', 'Cache-Control': 'no-store'})
                    writer.finish()
                    return
                page = ctx.paths.static / 'monitor.html'
                if not page.is_file():
                    raise RoutingError(503, 'MCP Hub 管理页面尚未发布')
                self._send_document(page.read_bytes())
                return
            if path == '/gateway-api' or path.startswith('/gateway-api/'):
                self._dispatch_registered_apps(writer, path)
                return
            app, mode = match_app(self.path, ctx.apps)
            if app is not None:
                if self._known_console_authorization():
                    raise RoutingError(401, f'Console session does not authorize {app.kind} requests')
                if mode == 'legacy':
                    if app.kind == 'device-gateway' and self.command not in ('GET', 'HEAD'):
                        raise RoutingError(405, '设备网关写入需要完整 API 路径')
                    legacy = next(item for item in app.legacy_prefixes if matches_prefix(self.path, item))
                    writer.start(301, {'Location': rewrite_legacy(self.path, legacy, app.prefix)})
                    writer.finish()
                    return
                if path == app.prefix:
                    if app.kind == 'device-gateway' and self.command not in ('GET', 'HEAD'):
                        raise RoutingError(405, '设备网关写入需要完整 API 路径')
                    writer.start(301, {'Location': slash_redirect(self.path, app.prefix)})
                    writer.finish()
                    return
                if app.kind == 'device-gateway':
                    ctx.native_devices.dispatch(self, writer, app)
                    return
                if app.kind == 'knowledge':
                    body = self._body()
                    ctx.transport.forward(
                        self, writer,
                        knowledge_backend_url(self.path, knowledge_upstream(app, ctx.settings), app.prefix),
                        self.command, body, dict(self.headers),
                        timeout=knowledge_timeout(app, ctx.settings),
                    )
                    return
                if app.kind == 'http':
                    if dispatch_device_workbenches(self, writer, app):
                        return
                    target = knowledge_backend_url(self.path, app.upstream.rstrip('/'), app.prefix)
                    if mounted_auth_enabled(app) and urlsplit(target).path == APP_SESSION:
                        ctx.mounted_auth.session(self, writer, app)
                        return
                    # Authenticate before reading potentially large request bodies.
                    if mounted_auth_enabled(app):
                        ctx.mounted_auth.headers(self, app, target, None)
                    body = self._body()
                    headers = (ctx.mounted_auth.headers(self, app, target, body)
                               if mounted_auth_enabled(app) else dict(self.headers))
                    ctx.transport.forward(
                        self, writer,
                        target,
                        self.command, body, headers,
                        timeout=app.timeout if app.timeout is not None else ctx.settings.api_timeout,
                    )
                    return
                if app.kind == 'video':
                    body = self._body()
                    ctx.video.dispatch(self, writer, self.path, self.command, body, self.headers)
                    return
                if app.kind == 'monitor':
                    self._serve_published_app(app, 'monitor.html', 'Monitor page is not published')
                    return
                if app.kind == 'agents':
                    self._serve_published_app(app, 'agents.html', 'Agents page is not published')
                    return
                raise RoutingError(404, f'Unsupported app kind: {app.kind}')
            if is_service_path(self.path):
                self._dispatch_service(writer, normalize_proxy_path(self.path))
                return
            request_path = normalize_proxy_path(self.path)
            path = urlsplit(request_path).path
            if path == '/chat-api' or path.startswith('/chat-api/'):
                identifier = self._chat_request_target(request_path)
                if self.command == 'GET':
                    result = ctx.chat_store.list() if identifier is None else ctx.chat_store.get(identifier)
                elif self.command == 'PUT':
                    result = ctx.chat_store.put(identifier, parse_payload(self._body()))
                else:
                    result = ctx.chat_store.delete(identifier, parse_payload(self._body()))
                self._json(writer, result)
                return
            if path == '/console-api' or path.startswith('/console-api/'):
                self._console_session_target(request_path)
                try:
                    session = ctx.console_sessions.issue(ctx.console_sessions.local_origin(self, issuing=True))
                except (OSError, UnicodeError):
                    raise RoutingError(503, 'Console credentials are unavailable') from None
                self._json(writer, session)
                return
            if path == '/monitor-api' or path.startswith('/monitor-api/'):
                if not self._authorized(path):
                    self.close_connection = True
                    writer.error(401, 'Invalid API key', code='invalid_request_error')
                    return
                if self.command not in ('GET', 'HEAD'):
                    raise RoutingError(405, 'Read-only endpoint')
                if self._content_length():
                    raise RoutingError(400, 'Monitor requests must not contain a body')
                key, include_output = monitor_target(request_path)
                self._json(writer, ctx.monitor_api.snapshot() if key is None else ctx.monitor_api.detail(key, include_output))
                return
            if path == '/agents-api/v1/snapshot':
                if not self._authorized(path):
                    self.close_connection = True
                    writer.error(401, 'Invalid API key', code='invalid_request_error')
                    return
                if self.command not in ('GET', 'HEAD'):
                    raise RoutingError(405, 'Read-only endpoint')
                self._json(writer, ctx.agent_monitor.snapshot())
                return
            if path == '/agents-api/v1/stream':
                if not self._authorized(path):
                    self.close_connection = True
                    writer.error(401, 'Invalid API key', code='invalid_request_error')
                    return
                self._stream_agent_events(writer)
                return
            if not path.startswith(('/api/', '/v1/')):
                if path in ('/', '/index.html') and self.command in ('GET', 'HEAD'):
                    ctx.refresh()
                    self._send_document(render_home(ctx.apps, ctx.proxies, static_dir=ctx.paths.static))
                    return
                if path in ('/monitor.html', '/agents.html'):
                    ctx.refresh()
                    if self._redirect_published_page(path, '/monitor.html', 'monitor'):
                        return
                    if self._redirect_published_page(path, '/agents.html', 'agents'):
                        return
                location = asset_redirect(self, ctx.proxies)
                if location and not os.path.isfile(self.translate_path(self.path)):
                    self.close_connection = True  # The redirected request may still have an unread body.
                    writer.start(307, {'Location': location, 'Cache-Control': 'no-store', 'Vary': 'Referer'})
                    writer.finish()
                    return
                if path in ('/', '/index.html', '/monitor.html', '/agents.html'):
                    self._static_cache_control = 'no-cache'
                elif re.fullmatch(r'/(monitor|agent)-assets/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(?:js|css|svg|png|webp|woff2?)', path):
                    self._static_cache_control = 'public, max-age=31536000, immutable'
                if self.command == 'GET':
                    super().do_GET()
                elif self.command == 'HEAD':
                    super().do_HEAD()
                else:
                    writer.error(405, 'Method not allowed')
                return
            ctx.refresh()
            # These exact read-only routes stay open. Every other /api and /v1
            # route, including named and Ollama proxies, requires the gateway key.
            if path in PUBLIC_READ_API:
                if self.command not in ('GET', 'HEAD'):
                    raise RoutingError(405, 'Read-only endpoint')
                if path == '/api/guide':
                    self._send_guide(writer)
                    return
                self._json(writer, ctx.monitoring.models() if path == '/api/models' else ctx.monitoring.system())
                return
            if not self._authorized(path):
                self.close_connection = True
                writer.error(401, 'Invalid API key', code='invalid_request_error')
                return
            if path.rstrip('/') == '/v1/models':
                if self.command not in ('GET', 'HEAD'):
                    raise RoutingError(405, 'Read-only endpoint')
                self._json(writer, ctx.monitoring.openai_models())
                return
            body = self._body()
            route = ctx.resolve(request_path, self.command, body, self.headers)
            self._execute(writer, route)
        except RoutingError as exc:
            self.close_connection = True
            writer.error(exc.status, str(exc), code=exc.code)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True
        except Exception:
            self.close_connection = True
            log.exception('Gateway request failed')
            try:
                writer.error(500, 'Gateway request failed')
            except OSError:
                pass

    def _execute(self, writer, route):
        ctx = self.context
        ticket = None
        handed_off = False
        started = time.monotonic()
        request_id = uuid.uuid4().hex
        capture = None
        try:
            if route.capability:
                tokens = estimate_kv_tokens(route.body, route.backend.params, ctx.settings.chars_per_token) if route.capability == 'chat' else 0
                ticket = ctx.scheduler.submit(route.backend.key, route.capability, tokens,
                                              priority=int(route.stream), params=route.backend.params)
                if route.stream:
                    writer.start_stream(route.protocol)
                deadline = started + ctx.settings.queue_timeout
                while not ticket.acquire(timeout=min(ctx.settings.keepalive, max(0, deadline - time.monotonic()))):
                    if time.monotonic() >= deadline:
                        # Publish released admission before the client receives completion.
                        ticket.release()
                        writer.error(504, 'Inference queue wait timed out', protocol=route.protocol if route.stream else None)
                        return
                    if route.stream and route.protocol != 'ollama':
                        writer.write(b': keepalive\n\n')
                    elif self._client_disconnected():
                        writer.outcome = 'cancelled'
                        return
            credentials = route.backend.credentials
            if credentials is None:
                credentials = backend_credentials(ctx.paths, ctx.specs.get(route.backend.key))
            headers = ctx.auth.backend_headers(dict(self.headers), credentials)
            headers['X-Request-ID'] = request_id
            timeout = ctx.settings.monitor_timeout if urlsplit(route.url).path.rstrip('/').split('/')[-1] in ('health', 'metrics', 'slots') else ctx.settings.api_timeout
            handed_off = True
            capture = ctx.transport.forward(self, writer, route.url, self.command, route.body, headers,
                                            ticket=ticket, stream=route.stream, protocol=route.protocol,
                                            timeout=timeout, capture=bool(ctx.settings.access_log and ctx.settings.log_body and route.capability != 'tts'))
        except QueueFull as exc:
            writer.start(429, {'Content-Type': 'application/json', 'Retry-After': '30'})
            writer.write(json.dumps({'error': {'message': str(exc), 'type': 'server_error'}}).encode())
            writer.finish()
        except BackendUncertain:
            writer.error(503, 'Backend completion is uncertain; confirm idle or restart backend then gateway',
                         protocol=route.protocol if route.stream else None)
        except BackendAuthError as exc:
            writer.error(503, str(exc), protocol=route.protocol if route.stream else None)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            writer.outcome = 'cancelled'
            raise
        except ValueError as exc:
            writer.error(400, str(exc), code='invalid_request_error')
        finally:
            if ticket and not handed_off:
                ticket.release()
            ctx.logger.write(request_id=request_id, path=self.path, method=self.command,
                             model=route.backend.key, capability=route.capability,
                             elapsed=time.monotonic() - started, status=writer.status,
                             body=route.body, response=capture, outcome=writer.outcome)

    def _client_disconnected(self):
        return _client_disconnected(self)


class GatewayServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def __init__(self, address, context):
        def handler(*args, **kwargs):
            return ProxyHandler(*args, context=context, **kwargs)
        self.context = context
        super().__init__(address, handler)

    def server_close(self):
        self.context.monitor_api.close()
        super().server_close()


def create_server(context, host='127.0.0.1', port=8888):
    return GatewayServer((host, port), context)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Local model API gateway')
    parser.add_argument('--project-root')
    parser.add_argument('--host', default=os.environ.get('UI_HOST', '0.0.0.0'))
    parser.add_argument('--port', type=int, default=int(os.environ.get('UI_PORT', 8888)))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='[gateway] %(message)s')
    ctx = GatewayContext(project_paths(args.project_root))
    with create_server(ctx, args.host, args.port) as server:
        log.info('Listening on http://%s:%s/; scheduling config takes effect on restart', args.host, server.server_port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
