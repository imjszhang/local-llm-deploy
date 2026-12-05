import json
import unittest

from local_llm_deploy.config import ConfigError, normalize_app
from tests.gateway import test_mounted_auth as support


class DeviceWorkbenchTests(unittest.TestCase):
    setUp = support.MountedAuthTests.setUp
    tearDown = support.MountedAuthTests.tearDown
    request = support.MountedAuthTests.request
    raw = support.MountedAuthTests.raw
    local = support.MountedAuthTests.local
    login = support.MountedAuthTests.login

    def configure(self):
        self.ids = ['d-00000000-0000-4000-8000-000000000001', 'd-00000000-0000-4000-8000-000000000002']
        self.backend.RequestHandlerClass = support.Echo
        self.config = {'type': 'app', 'kind': 'http', 'alias': 'Notes', 'prefix': '/notes',
                       'upstream': self.url, 'auth': {'gateway': 'console', 'upstream': 'bearer-file',
                                                    'token_file': str(self.root / 'unused-token')},
                       'device_workbenches': {self.ids[0]: self.url, self.ids[1]: self.url + '/second'}}
        self.assertEqual(self.request('/gateway-api/v1/apps/notes', self.config, method='PUT')[0], 200)

    def test_routes_require_parent_session_and_preserve_device_paths_without_credentials(self):
        self.configure()
        index = '/notes/api/v1/device-workbenches'
        route = '/notes/workbenches/' + self.ids[0] + '/'
        self.assertEqual(self.raw(index)[0], 401)
        self.assertEqual(self.raw(route)[0], 401)
        cookie = self.login()
        headers = {'Cookie': cookie}
        status, _, body = self.raw(index, headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['data']['devices'][self.ids[0]], './workbenches/' + self.ids[0] + '/')
        self.assertNotIn(self.url.encode(), body)
        for device_id, base in zip(self.ids, ['', '/second']):
            path = '/notes/workbenches/' + device_id + '/api/projects?archived=true'
            status, _, body = self.raw(path, headers={**headers, 'X-Gateway-App-Authorization': 'fake', 'X-Forwarded-Host': 'evil'})
            self.assertEqual(status, 200)
            echoed = json.loads(body)
            self.assertEqual(echoed['path'], base + '/api/projects?archived=true')
            for name in ('Cookie', 'Authorization', 'X-Gateway-App-Authorization', 'X-Forwarded-Host'):
                self.assertNotIn(name, echoed['headers'])
        self.assertEqual(self.raw(route + 'api/projects/example', 'POST',
                                 {**headers, 'Origin': self.local()['Origin'], 'X-Remake-Action': 'archive'}, '{}')[0], 200)
        self.assertEqual(self.raw(route, 'POST', headers, '{}')[0], 403)
        self.assertEqual(self.raw(route, headers={**headers, 'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(self.raw(route, headers={**headers, 'Authorization': 'Bearer invalid'})[0], 401)
        self.assertEqual(self.raw('/notes/workbenches/unknown/', headers=headers)[0], 404)
        self.assertEqual(self.raw(route + '%2e%2e/api/gateway/devices', headers=headers)[0], 400)
        self.assertEqual(self.raw(route.rstrip('/'), headers=headers)[0], 308)
        self.raw('/notes/api/v1/gateway-session', 'DELETE', {**self.local(), **headers})
        self.assertEqual(self.raw(route, headers=headers)[0], 401)

    def test_invalid_mapping_configuration(self):
        self.configure()
        for mapping in ([], {'bad': self.url}, {self.ids[0]: 'file:///tmp/private'},
                        {self.ids[0]: 'http://user:secret@example.com'}, {self.ids[0]: self.url + '?x=y'}):
            with self.assertRaises(ConfigError):
                normalize_app('notes', {**self.config, 'device_workbenches': mapping})
