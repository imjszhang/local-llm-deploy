"""Device registries hosted in the gateway process; no secondary HTTP listener."""
from __future__ import annotations

import html
import json
from pathlib import Path
import re
import threading
import time
from urllib.parse import quote, urlsplit

from .mounted_auth import SESSION
from .routing import RoutingError, normalize_proxy_path

MAX_BODY = 1024 * 1024
READ = ('GET', 'HEAD')
DEVICE_ROUTES = ('/api/gateway/register', '/api/gateway/heartbeat',
                 '/api/gateway/unregister', '/api/gateway/leave')
ASSETS = {
    'x-pkm': {'/': ('index.html', 'text/html; charset=utf-8'),
              '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
              '/style.css': ('style.css', 'text/css; charset=utf-8')},
    'js-video': {'/': ('index.html', 'text/html; charset=utf-8'),
                 '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                 '/style.css': ('style.css', 'text/css; charset=utf-8')},
    'video-remake': {'/': ('gateway.html', 'text/html; charset=utf-8'),
                     '/gateway.js': ('gateway.js', 'text/javascript; charset=utf-8'),
                     '/gateway.css': ('gateway.css', 'text/css; charset=utf-8')},
}


class NativeDeviceGateways:
    def __init__(self, context):
        self.context = context
        self.attempts = {}
        self.attempt_lock = threading.Lock()

    def _route(self, handler, app):
        parsed = urlsplit(handler.path)
        decoded = normalize_proxy_path(parsed.path)
        return decoded[len(app.prefix):] or '/', parsed.query

    def _store(self, app):
        if app.raw['protocol'] == 'x-pkm':
            from .pkm_devices import PkmStore
            return PkmStore(Path(app.home))
        if app.raw['protocol'] == 'js-video':
            from .js_video_devices import JsVideoStore
            return JsVideoStore(Path(app.home))
        from .remake_devices import RemakeStore
        return RemakeStore(Path(app.home))

    def _authorize(self, handler, app, *, workbench=False):
        if not self.context.mounted_auth.credentials(handler, app, workbench=workbench)[-1]:
            raise RoutingError(401, '请通过统一网关登录')

    def preflight(self, handler, app):
        route, query = self._route(handler, app)
        protocol = app.raw['protocol']
        if handler.command in READ and handler._content_length():
            raise RoutingError(400, '读取设备网关不接受请求体')
        if handler.command not in READ and not route.startswith('/workbenches/'):
            handler._content_length(MAX_BODY)
            if query:
                raise RoutingError(400, '网关写入请求不接受查询参数')
        if route == SESSION:
            return
        if handler.command == 'POST' and route in DEVICE_ROUTES:
            # Pairing/device tokens are checked against this registry after the bounded body read.
            origin = self.context.mounted_auth.origin(handler)
            origins = handler.headers.get_all('Origin', [])
            if (origins and origins != [origin]) or handler.headers.get('Sec-Fetch-Site') == 'cross-site':
                raise RoutingError(403, '请从同一网关入口发起设备请求')
            return
        if handler.command in READ and (route in ASSETS[protocol] or route == '/api/gateway/health'
                                         or (protocol == 'video-remake' and route == '/status')):
            return
        self._authorize(handler, app, workbench=route.startswith('/workbenches/'))

    def _limit(self, handler, app, route, *, failed=False):
        key = (app.key, handler.client_address[0], route)
        now = time.monotonic()
        with self.attempt_lock:
            self.attempts = {key: item for key, item in self.attempts.items() if item[1] > now}
            count, until = self.attempts.get(key, (0, now + 60))
            if not failed and count >= 12:
                raise RoutingError(429, '认证尝试过于频繁，请稍后重试')
            if failed:
                if key not in self.attempts and len(self.attempts) >= 1000:
                    self.attempts.pop(next(iter(self.attempts)))
                self.attempts[key] = (count + 1, until)

    @staticmethod
    def _json(writer, value, status=200):
        content = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        writer.start(status, {'Content-Type': 'application/json; charset=utf-8',
                             'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'},
                     content_length=len(content))
        writer.write(content)
        writer.finish()

    @staticmethod
    def _body(handler):
        raw = handler._body(MAX_BODY)
        if not raw:
            return {}
        if handler.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
            raise RoutingError(415, '请求需要 application/json')
        try:
            value = json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except (ValueError, UnicodeDecodeError):
            raise RoutingError(400, '请求需要有效 JSON 对象') from None

    @staticmethod
    def _bearer(handler):
        values = handler.headers.get_all('Authorization', [])
        if len(values) != 1 or not re.fullmatch(r'Bearer [A-Za-z0-9_-]{43}', values[0]):
            raise RoutingError(401, '设备凭据无效')
        return values[0][7:]

    def _asset(self, writer, app, route):
        filename, mime = ASSETS[app.raw['protocol']][route]
        subdir = {'js-video': 'tools/network/web', 'x-pkm': 'working/lib/distributed/network/web', 'video-remake': 'web'}[app.raw['protocol']]
        file = Path(app.root) / subdir / filename
        if not file.is_file():
            raise RoutingError(503, '设备网关页面资源尚未安装')
        content = file.read_bytes()
        writer.start(200, {'Content-Type': mime, 'Cache-Control': 'no-store',
                          'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
                          'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; media-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"},
                     content_length=len(content))
        writer.write(content)
        writer.finish()

    def _proxy(self, handler, writer, app, url, suffix, query, token=None):
        # Never forward the root API key, app cookies or caller-supplied proxy assertions.
        headers = {key: value for key, value in handler.headers.items()
                   if key.lower() not in ('authorization', 'cookie', 'origin', 'referer', 'forwarded', 'x-real-ip')
                   and not key.lower().startswith(('x-gateway-', 'x-forwarded-'))}
        origin = urlsplit(url)
        headers['Origin'] = f'{origin.scheme}://{origin.netloc}'
        if token:
            headers['Authorization'] = 'Bearer ' + token
        target = url.rstrip('/') + '/' + quote(suffix, safe="/!$&'()*+,;=:@-._~") + ('?' + query if query else '')
        self.context.transport.forward(handler, writer, target, handler.command, handler._body(), headers,
                                       timeout=app.timeout or self.context.settings.api_timeout)

    def dispatch(self, handler, writer, app):
        route = ''
        try:
            route, query = self._route(handler, app)
            self.preflight(handler, app)
            protocol = app.raw['protocol']
            read = handler.command in READ
            if route == SESSION:
                return self.context.mounted_auth.session(handler, writer, app)
            if read and route in ASSETS[protocol]:
                return self._asset(writer, app, route)
            store = self._store(app)
            if route == '/api/gateway/health' and read:
                return self._json(writer, {'ok': True, 'service': protocol + '-gateway', 'native': True})
            if route == '/api/gateway/register' and handler.command == 'POST':
                self._limit(handler, app, route)
                return self._json(writer, store.register(self._body(handler)), 201)
            if route == '/api/gateway/heartbeat' and handler.command == 'POST':
                return self._json(writer, store.heartbeat(self._body(handler), self._bearer(handler)))
            if route in ('/api/gateway/unregister', '/api/gateway/leave') and handler.command == 'POST':
                body = self._body(handler)
                token = self._bearer(handler)
                result = (store.remove(body.get('workspaceId'), token) if protocol in ('js-video', 'x-pkm')
                          else store.unregister(body, token))
                return self._json(writer, result)
            if route == '/api/gateway/pairings' and handler.command == 'POST':
                if self._body(handler):
                    raise RoutingError(400, '生成配对码不接受额外参数')
                result = store.create_pairing() if protocol in ('js-video', 'x-pkm') else store.pairing()
                return self._json(writer, result, 201)
            removing = re.fullmatch(r'/api/gateway/devices/([a-z0-9-]+)', route)
            if removing and handler.command == 'DELETE':
                if self._body(handler):
                    raise RoutingError(400, '撤销设备不接受额外参数')
                result = store.remove(removing[1]) if protocol in ('js-video', 'x-pkm') else store.revoke(removing[1])
                return self._json(writer, result)
            if protocol in ('js-video', 'x-pkm'):
                return self._js_video(handler, writer, app, store, route, query, read)
            return self._remake(handler, writer, app, store, route, query, read)
        except RoutingError as error:
            # Authentication and framing checks can reject before reading the body.
            # Never let those bytes become a subsequent request on this socket.
            handler.close_connection = True
            if route == '/api/gateway/register' and error.status in (400, 401):
                self._limit(handler, app, route, failed=True)
            self._json(writer, {'error': str(error), 'code': getattr(error, 'code', 'invalid_request_error')}, error.status)

    def _js_video(self, handler, writer, app, store, route, query, read):
        if read and route in ('/api/library', '/api/gateway/devices', '/api/gateway/projects', '/api/gateway/deliveries'):
            index = store.index()
            value = {'kind': 'gateway', **index} if route == '/api/library' else index[route.rsplit('/', 1)[1]]
            return self._json(writer, value)
        configuring = re.fullmatch(r'/api/gateway/proxies/(w-[a-f0-9-]+)', route)
        if configuring and handler.command == 'PUT':
            body = self._body(handler)
            if set(body) != {'url', 'token'}:
                raise RoutingError(400, '设备代理配置需要 url 和 token')
            return self._json(writer, store.configure_proxy(configuring[1], body['url'], body['token']))
        proxy = re.fullmatch(r'/devices/(w-[a-f0-9-]+)/(api/(?:library|projects|deliveries(?:/[a-z0-9-]+/revisions/[a-z0-9-]+/(?:manifest|files/[^/]+))?))', route)
        if proxy and read:
            mapping = store.proxy(proxy[1])
            return self._proxy(handler, writer, app, mapping['url'], proxy[2], query, mapping['token'])
        raise RoutingError(404, '视频设备网关入口不存在')

    def _remake(self, handler, writer, app, store, route, query, read):
        if route == '/api/gateway/devices' and read:
            return self._json(writer, store.devices())
        if route == '/api/gateway/projects' and read:
            return self._json(writer, store.projects())
        if route == '/status' and read:
            rows = ''.join('<tr><td>' + html.escape(device['name']) + '</td><td>' +
                           ('在线' if device['online'] else '离线') + '</td><td>' +
                           html.escape(device['lastSeen']) + '</td></tr>' for device in store.devices()['devices'])
            content = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta http-equiv="refresh" content="30">'
                       '<title>设备状态</title><h1>设备状态</h1><table><tr><th>设备</th><th>状态</th><th>最近心跳</th></tr>' + rows + '</table></html>').encode()
            writer.start(200, {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store'}, content_length=len(content))
            writer.write(content)
            return writer.finish()
        mappings = app.raw.get('device_workbenches', {})
        # A stale mapping must never keep a revoked device reachable.
        active = {device['deviceId'] for device in store.devices()['devices']}
        if route == '/api/v1/device-workbenches' and read:
            return self._json(writer, {'data': {'devices': {key: './workbenches/' + key + '/' for key in mappings if key in active}}})
        proxy = re.fullmatch(r'/workbenches/(d-[a-f0-9-]+)(/.*)?', route)
        if proxy:
            identifier = proxy[1]
            if identifier not in active or identifier not in mappings:
                raise RoutingError(404, '设备尚未配置工作台入口或已撤销')
            if proxy[2] is None:
                if not read:
                    raise RoutingError(400, '工作台入口需要尾部斜线')
                writer.start(308, {'Location': app.prefix + route + '/' + ('?' + query if query else '')})
                return writer.finish()
            return self._proxy(handler, writer, app, mappings[identifier], proxy[2][1:], query)
        raise RoutingError(404, '视频设备网关入口不存在')
