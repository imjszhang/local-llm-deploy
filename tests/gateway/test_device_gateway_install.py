"""Installer tests use isolated registries and never contact an actual gateway."""
import copy
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from local_llm_deploy.config import ConfigError
from local_llm_deploy.gateway.device_install import install, prepare, summary
from local_llm_deploy.gateway.js_video_devices import JsVideoStore
from local_llm_deploy.gateway.remake_devices import RemakeStore
from local_llm_deploy.gateway.routing import RoutingError
from local_llm_deploy.storage import atomic_json


class DeviceGatewayInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='device-gateway-install-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.gateway_root = self.root / 'gateway'
        self.gateway_root.mkdir()
        self.registry = self.gateway_root / 'data' / 'gateway-apps.json'
        self.js_repo = self.root / 'js-video'
        self.remake_repo = self.root / 'video-remake'
        for repo, asset in ((self.js_repo, 'tools/network/web/index.html'), (self.remake_repo, 'web/gateway.html')):
            path = repo / asset
            path.parent.mkdir(parents=True)
            path.write_text('<!doctype html><title>fixture</title>')
        self.secrets = []

    def closed_upstream(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        return f'http://127.0.0.1:{port}'

    def legacy(self):
        js = JsVideoStore(self.js_repo / '.local' / 'devices')
        js.initialize()
        js_registration = js.register({'workspaceId': 'w-' + str(uuid4()), 'name': '工作机',
                                       'workbenchUrl': 'http://127.0.0.1:8791', 'code': js.create_pairing()['code']})
        js.configure_proxy(js_registration['workspaceId'], 'http://127.0.0.1:8791', 'private-workbench-credential')
        (js.home / 'gateway-token').write_text('standalone-js-admin-secret')
        remake = RemakeStore(self.remake_repo / '.gateway')
        remake_admin = remake.initialize()['adminToken']
        (remake.home / 'admin-token').write_text(remake_admin)
        remake_device_id = 'd-' + str(uuid4())
        remake_registration = remake.register({'deviceId': remake_device_id, 'name': '另一台机器',
                                               'workbenchUrl': 'http://127.0.0.1:8786', 'version': '0.4.0',
                                               'code': remake.pairing()['code']})
        mappings = {remake_device_id: 'http://127.0.0.1:8786'}
        apps = {
            'js-video-gateway': {'type': 'app', 'kind': 'http', 'alias': 'JS Video', 'prefix': '/js-video',
                                 'upstream': self.closed_upstream(), 'auth': {'gateway': 'console', 'upstream': 'bearer-file',
                                                                           'token_file': str(js.home / 'gateway-token')}},
            'video-remake-gateway': {'type': 'app', 'kind': 'http', 'alias': 'Video Remake', 'prefix': '/remake-gateway',
                                     'upstream': self.closed_upstream(), 'device_workbenches': mappings,
                                     'auth': {'gateway': 'console', 'upstream': 'bearer-file',
                                              'token_file': str(remake.home / 'admin-token')}},
        }
        atomic_json(self.registry, {'schema_version': 1, 'apps': apps})
        self.secrets = [js_registration['token'], remake_registration['deviceToken'], remake_admin,
                        'standalone-js-admin-secret', 'private-workbench-credential']
        return js, remake, apps

    def plan(self):
        return prepare(self.gateway_root, js_video_repo=self.js_repo, remake_repo=self.remake_repo)

    def assert_redacted(self, value):
        serialized = json.dumps(value)
        for credential in self.secrets:
            self.assertNotIn(credential, serialized)

    def test_prepare_is_readonly_and_summary_is_redacted(self):
        js, remake, _ = self.legacy()
        paths = (self.registry, js.path, remake.path)
        before = {path: path.read_bytes() for path in paths}
        result = summary(self.plan())
        self.assertEqual(result['secondaryListeners'], 0)
        self.assertEqual({app['protocol'] for app in result['apps']}, {'js-video', 'video-remake'})
        self.assert_redacted(result)
        self.assertFalse((self.gateway_root / 'data' / 'device-gateways').exists())
        self.assertFalse((self.gateway_root / 'data' / 'device-gateway-backups').exists())
        self.assertEqual(before, {path: path.read_bytes() for path in paths})

    def test_migration_backup_credentials_mappings_and_repeat_install(self):
        js, remake, old_apps = self.legacy()
        source_before = {path: path.read_bytes() for path in (js.path, js.proxies_path, remake.path)}
        result = install(self.plan())
        self.assert_redacted(result)
        self.assertTrue(result['gatewayRestartRequired'])
        backup = Path(result['backup']) / 'gateway-apps.json'
        self.assertEqual(json.loads(backup.read_text())['apps'], old_apps)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(backup.parent.stat().st_mode & 0o777, 0o700)
        apps = json.loads(self.registry.read_text())['apps']
        self.assertTrue(all(app['kind'] == 'device-gateway' and 'upstream' not in app for app in apps.values()))
        self.assertEqual(apps['video-remake-gateway']['device_workbenches'], old_apps['video-remake-gateway']['device_workbenches'])
        native_js = JsVideoStore(apps['js-video-gateway']['home'])
        native_remake = RemakeStore(apps['video-remake-gateway']['home'])
        self.assertEqual(json.loads(native_js.path.read_text()), json.loads(js.path.read_text()))
        self.assertEqual(json.loads(native_remake.path.read_text()), json.loads(remake.path.read_text()))
        self.assertFalse((native_js.home / 'gateway-token').exists())
        self.assertFalse((native_remake.home / 'admin-token').exists())
        persisted = {path: path.read_bytes() for path in (native_js.path, native_js.proxies_path, native_remake.path)}
        repeated = install(self.plan())
        self.assertTrue(all(app['alreadyNative'] for app in repeated['apps']))
        self.assert_redacted(repeated)
        self.assertEqual(persisted, {path: path.read_bytes() for path in persisted})
        self.assertEqual(source_before, {path: path.read_bytes() for path in source_before})

    def test_live_legacy_listener_refuses_before_any_import(self):
        js, _, apps = self.legacy()
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        apps['js-video-gateway']['upstream'] = f'http://127.0.0.1:{listener.getsockname()[1]}'
        atomic_json(self.registry, {'schema_version': 1, 'apps': apps})
        before = self.registry.read_bytes()
        with self.assertRaisesRegex(ConfigError, '仍在监听'):
            install(self.plan())
        self.assertEqual(self.registry.read_bytes(), before)
        self.assertFalse((self.gateway_root / 'data' / 'device-gateways').exists())
        self.assertTrue(js.path.exists())

    def test_registry_change_and_mount_conflicts_reject_before_import(self):
        _, _, apps = self.legacy()
        plan = self.plan()
        modified = copy.deepcopy(apps)
        modified['other'] = {'type': 'app', 'kind': 'http', 'alias': 'Other', 'prefix': '/other', 'upstream': self.closed_upstream()}
        atomic_json(self.registry, {'schema_version': 1, 'apps': modified})
        with self.assertRaisesRegex(ConfigError, '准备期间'):
            install(plan)
        del modified['js-video-gateway']
        modified['other']['prefix'] = '/js-video'
        atomic_json(self.registry, {'schema_version': 1, 'apps': modified})
        with self.assertRaisesRegex(ConfigError, '冲突'):
            install(self.plan())
        self.assertFalse((self.gateway_root / 'data' / 'device-gateways').exists())

    def test_target_collision_is_not_silently_adopted_without_legacy_source(self):
        existing = JsVideoStore(self.gateway_root / 'data' / 'device-gateways' / 'js-video')
        existing.initialize()
        before = existing.path.read_bytes()
        plan = prepare(self.gateway_root, js_video_repo=self.js_repo)
        with self.assertRaises((ConfigError, RoutingError)):
            install(plan)
        self.assertEqual(existing.path.read_bytes(), before)
        self.assertFalse(self.registry.exists())

    def test_missing_native_state_is_not_silently_reinitialized(self):
        self.legacy()
        result = install(self.plan())
        home = next(Path(app['home']) for app in result['apps'] if app['protocol'] == 'js-video')
        (home / 'gateway.json').unlink()
        before = self.registry.read_bytes()
        with self.assertRaises((ConfigError, RoutingError)):
            install(self.plan())
        self.assertFalse((home / 'gateway.json').exists())
        self.assertEqual(self.registry.read_bytes(), before)

    def test_second_import_failure_leaves_no_first_target_or_partial_registration(self):
        _, remake, _ = self.legacy()
        remake.path.write_text('{invalid-json')
        before = self.registry.read_bytes()
        with self.assertRaises((ConfigError, RoutingError)):
            install(self.plan())
        self.assertEqual(self.registry.read_bytes(), before)
        self.assertFalse((self.gateway_root / 'data' / 'device-gateways' / 'js-video' / 'gateway.json').exists(),
                         'A failed batch must not leave a first import that prevents retry')
        self.assertEqual(list((self.gateway_root / 'data' / 'device-gateways').glob('.native-stage-*')), [])

    def test_registry_publication_failure_rolls_back_new_homes_and_can_retry(self):
        self.legacy()
        before = self.registry.read_bytes()

        def fail_publication(path, value):
            if Path(path).resolve() == self.registry.resolve():
                raise OSError('simulated registry write failure')
            return atomic_json(path, value)

        with patch('local_llm_deploy.gateway.device_install.atomic_json', side_effect=fail_publication):
            with self.assertRaisesRegex(OSError, 'simulated registry'):
                install(self.plan())
        self.assertEqual(self.registry.read_bytes(), before)
        homes = self.gateway_root / 'data' / 'device-gateways'
        self.assertFalse((homes / 'js-video').exists())
        self.assertFalse((homes / 'video-remake').exists())
        self.assertEqual(list(homes.glob('.native-stage-*')), [])
        self.assertEqual(len(install(self.plan())['apps']), 2)

    def test_cli_dry_run_prints_only_reviewable_summary(self):
        self.legacy()
        script = Path(__file__).resolve().parents[2] / 'scripts' / 'install-device-gateways.py'
        spec = importlib.util.spec_from_file_location('test_native_device_installer_script', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        before = self.registry.read_bytes()
        output = io.StringIO()
        with patch.object(module, 'ROOT', self.gateway_root), patch('sys.argv', [str(script), '--dry-run',
                '--js-video-repo', str(self.js_repo), '--remake-repo', str(self.remake_repo)]), redirect_stdout(output):
            self.assertEqual(module.main(), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result['secondaryListeners'], 0)
        self.assert_redacted(result)
        self.assertEqual(self.registry.read_bytes(), before)
        self.assertFalse((self.gateway_root / 'data' / 'device-gateways').exists())

    def test_native_registration_cannot_be_repointed_to_another_repository(self):
        self.legacy()
        install(self.plan())
        alternative = self.root / 'another-js-video'
        asset = alternative / 'tools/network/web/index.html'
        asset.parent.mkdir(parents=True)
        asset.write_text('<title>Another</title>')
        with self.assertRaisesRegex(ConfigError, '不同的原生网关'):
            prepare(self.gateway_root, js_video_repo=alternative)


if __name__ == '__main__':
    unittest.main()
