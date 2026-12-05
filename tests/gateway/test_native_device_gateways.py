"""Native mounts exercise the real HTTP router without a second gateway server."""
import http.client
import json
import uuid
import unittest

from local_llm_deploy.config import ConfigError, normalize_app
from local_llm_deploy.gateway.js_video_devices import JsVideoStore
from local_llm_deploy.gateway.remake_devices import RemakeStore
from tests.gateway import test_gateway_app_registration as support


class Workbench(support.Upstream):
    def do_GET(self):
        if '/files/' in self.path:
            self.send_response(206)
            for key, value in {'Content-Type': 'video/mp4', 'Content-Range': 'bytes 4-7/12',
                               'Accept-Ranges': 'bytes', 'ETag': '"file-hash"',
                               'Content-Disposition': 'attachment; filename="clip.mp4"',
                               'X-Request-Range': self.headers.get('Range', ''),
                               'X-Request-Path': self.path,
                               'X-Request-Token': self.headers.get('Authorization', ''),
                               'Content-Length': '4'}.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(b'4567')
            return
        body = json.dumps({'path': self.path, 'headers': dict(self.headers)}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class NativeDeviceGatewayTests(unittest.TestCase):
    setUp = support.AppRegistrationGatewayTests.setUp
    tearDown = support.AppRegistrationGatewayTests.tearDown
    request = support.AppRegistrationGatewayTests.request

    def raw(self, path, method='GET', headers=None, body=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.gateway.server_port, timeout=3)
        if isinstance(body, dict):
            body = json.dumps(body)
            headers = {**(headers or {}), 'Content-Type': 'application/json'}
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def mount(self, protocol, prefix):
        home = self.root / 'data' / protocol
        store = JsVideoStore(home) if protocol == 'js-video' else RemakeStore(home)
        store.initialize()
        repo = self.root / 'repositories' / protocol
        assets = repo / ('tools/network/web' if protocol == 'js-video' else 'web')
        assets.mkdir(parents=True)
        (assets / ('index.html' if protocol == 'js-video' else 'gateway.html')).write_text('<!doctype html><title>Native</title>')
        config = {'kind': 'device-gateway', 'protocol': protocol, 'prefix': prefix,
                  'home': str(home), 'root': str(repo), 'auth': {'gateway': 'console'}}
        status, payload = self.request('/gateway-api/v1/apps/' + protocol, config, method='PUT')
        self.assertEqual(status, 200, payload)
        self.assertEqual(json.loads(payload)['upstream'], '')
        return store, config

    def login(self, prefix):
        status, headers, _ = self.raw(prefix + '/api/v1/gateway-session', 'POST', {
            'Origin': f'http://127.0.0.1:{self.gateway.server_port}',
            'X-Gateway-App-Request': '1', 'X-Local-Console': '1', 'Sec-Fetch-Site': 'same-origin'})
        self.assertEqual(status, 200)
        self.assertIn(f'Path={prefix}/;', headers['Set-Cookie'])
        return headers['Set-Cookie'].split(';')[0]

    def pair(self, prefix):
        status, payload = self.request(prefix + '/api/gateway/pairings', {})
        self.assertEqual(status, 201, payload)
        return json.loads(payload)['code']

    def test_native_config_and_sessions_are_scoped_and_do_not_need_an_upstream(self):
        _, config = self.mount('js-video', '/js-video')
        self.mount('video-remake', '/remake-gateway')
        self.assertEqual(self.raw('/js-video/')[0], 200)
        self.assertEqual(self.raw('/js-video/api/library')[0], 401)
        cookie = self.login('/js-video')
        self.assertEqual(self.raw('/js-video/api/v1/gateway-session', 'POST', {
            'Authorization': '', 'Origin': f'http://127.0.0.1:{self.gateway.server_port}',
            'X-Gateway-App-Request': '1', 'X-Local-Console': '1'})[0], 401)
        self.assertEqual(self.raw('/js-video/api/library', headers={'Cookie': cookie})[0], 200)
        self.assertEqual(self.raw('/remake-gateway/api/gateway/devices', headers={'Cookie': cookie})[0], 401)
        self.assertEqual(self.raw('/js-video/api/library', headers={'Cookie': cookie, 'Authorization': 'Bearer wrong'})[0], 401)
        self.assertEqual(self.raw('/js-video/api/gateway/pairings', 'POST', {'Cookie': cookie}, {})[0], 403)
        for change in ({'upstream': self.url}, {'auth': None}, {'protocol': 'unknown'}, {'home': 'relative'}):
            with self.subTest(change=change), self.assertRaises(ConfigError):
                normalize_app('native', {'type': 'app', **config, **change})
        status, _, payload = self.raw('/js-video/api/gateway/health')
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(payload)['native'])

    def test_js_video_devices_can_pair_heartbeat_and_leave_through_native_mount(self):
        self.mount('js-video', '/js-video')
        identifier = 'w-' + str(uuid.uuid4())
        status, _, payload = self.raw('/js-video/api/gateway/register', 'POST', body={
            'code': self.pair('/js-video'), 'workspaceId': identifier, 'name': '制作机', 'workbenchUrl': self.url})
        self.assertEqual(status, 201, payload)
        token = json.loads(payload)['token']
        headers = {'Authorization': 'Bearer ' + token}
        heartbeat = {'workspaceId': identifier, 'sequence': 1, 'shareProjects': True, 'projects': [], 'deliveries': []}
        self.assertEqual(self.raw('/js-video/api/gateway/heartbeat', 'POST', headers, heartbeat)[0], 200)
        self.assertEqual(self.raw('/js-video/api/gateway/heartbeat', 'POST', {**headers, 'Origin': 'https://other.test'}, heartbeat)[0], 403)
        for route in ('unregister', 'leave'):
            if route == 'leave':
                _, _, payload = self.raw('/js-video/api/gateway/register', 'POST', body={
                    'code': self.pair('/js-video'), 'workspaceId': identifier, 'name': '制作机', 'workbenchUrl': self.url})
                headers = {'Authorization': 'Bearer ' + json.loads(payload)['token']}
            self.assertEqual(self.raw('/js-video/api/gateway/' + route, 'POST', headers, {'workspaceId': identifier})[0], 200)

    def test_rejected_bodies_close_the_connection_before_a_second_request(self):
        self.mount('js-video', '/js-video')
        for method, route in (('POST', '/js-video/api/gateway/pairings'),
                              ('POST', '/js-video'), ('GET', '/js-video/api/gateway/health')):
            connection = http.client.HTTPConnection('127.0.0.1', self.gateway.server_port, timeout=3)
            connection.request(method, route, '{"unused":true}', {'Content-Type': 'application/json'})
            response = connection.getresponse()
            self.assertIn(response.status, (400, 403, 405))
            response.read()
            self.assertTrue(response.will_close)
            connection.request('GET', '/js-video/api/gateway/health')
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            response.read()
            connection.close()

    def test_js_video_proxy_keeps_range_and_uses_only_the_workbench_token(self):
        store, _ = self.mount('js-video', '/js-video')
        self.backend.RequestHandlerClass = Workbench
        identifier = 'w-' + str(uuid.uuid4())
        store.register({'code': store.create_pairing()['code'], 'workspaceId': identifier,
                        'name': '工作台', 'workbenchUrl': self.url})
        token = 'w' * 43
        status, _ = self.request('/js-video/api/gateway/proxies/' + identifier, {'url': self.url, 'token': token}, method='PUT')
        self.assertEqual(status, 200)
        route = '/js-video/devices/' + identifier + '/api/deliveries/delivery-a/revisions/r-a/files/clip.mp4?download'
        cookie = self.login('/js-video')
        for method in ('GET', 'HEAD'):
            status, headers, content = self.raw(route, method, {'Cookie': cookie, 'Range': 'bytes=4-7'})
            self.assertEqual(status, 206)
            self.assertEqual(headers['Content-Range'], 'bytes 4-7/12')
            self.assertEqual(headers['X-Request-Token'], 'Bearer ' + token)
            self.assertEqual(headers['X-Request-Range'], 'bytes=4-7')
            self.assertEqual(content, b'4567' if method == 'GET' else b'')
        special = route.replace('clip.mp4', 'final%23v1%3Fdraft.mp4')
        status, headers, _ = self.raw(special, headers={'Cookie': cookie, 'Range': 'bytes=4-7'})
        self.assertEqual(status, 206)
        self.assertTrue(headers['X-Request-Path'].endswith('/final%23v1%3Fdraft.mp4?download'))
        self.request('/js-video/api/gateway/devices/' + identifier, method='DELETE')
        self.assertEqual(self.raw(route, headers={'Cookie': cookie})[0], 404)

    def test_remake_protocol_and_explicit_workbench_proxy_survive_native_registration(self):
        store, config = self.mount('video-remake', '/remake-gateway')
        self.backend.RequestHandlerClass = Workbench
        identifier = 'd-' + str(uuid.uuid4())
        status, _, payload = self.raw('/remake-gateway/api/gateway/register', 'POST', body={
            'code': self.pair('/remake-gateway'), 'deviceId': identifier, 'name': '制作机',
            'workbenchUrl': self.url, 'version': '0.1.0'})
        self.assertEqual(status, 201, payload)
        headers = {'Authorization': 'Bearer ' + json.loads(payload)['deviceToken']}
        heartbeat = {'deviceId': identifier, 'name': '制作机', 'workbenchUrl': self.url,
                     'version': '0.1.0', 'shareProjects': True, 'projects': [{'slug': 'example', 'title': '视频'}]}
        self.assertEqual(self.raw('/remake-gateway/api/gateway/heartbeat', 'POST', headers, heartbeat)[0], 200)
        config['device_workbenches'] = {identifier: self.url}
        self.assertEqual(self.request('/gateway-api/v1/apps/video-remake', config, method='PUT')[0], 200)
        cookie = self.login('/remake-gateway')
        status, _, payload = self.raw('/remake-gateway/api/v1/device-workbenches', headers={'Cookie': cookie})
        self.assertEqual(status, 200)
        self.assertIn(identifier, json.loads(payload)['data']['devices'])
        route = '/remake-gateway/workbenches/' + identifier + '/api/projects'
        status, _, payload = self.raw(route, headers={'Cookie': cookie, 'Authorization': 'Bearer service-key'})
        self.assertEqual(status, 200)
        upstream_headers = json.loads(payload)['headers']
        self.assertNotIn('Cookie', upstream_headers)
        self.assertNotIn('Authorization', upstream_headers)
        self.assertEqual(self.raw('/remake-gateway/status')[0], 200)
        self.assertEqual(self.raw('/remake-gateway/api/gateway/unregister', 'POST', headers, {'deviceId': identifier})[0], 200)
        self.assertEqual(self.raw(route, headers={'Cookie': cookie})[0], 404)
        self.assertEqual(store.devices()['devices'], [])
