import concurrent.futures
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

from local_llm_deploy.gateway.js_video_devices import JsVideoStore, canonical_json, manifest_hash, stable_digest
from local_llm_deploy.gateway.routing import RoutingError


def identity(prefix):
    return prefix + '-' + str(uuid.uuid4())


def delivery(owner):
    item = {
        'deliveryId': identity('delivery'), 'projectId': identity('p'), 'originWorkspaceId': owner,
        'ownerWorkspaceId': owner, 'revisionId': identity('r'), 'revisionNumber': 1, 'recordSequence': 1,
        'id': 'D0043', 'title': '不同设备制作的视频 🎬', 'status': 'pending', 'availability': 'local',
        'files': [{'name': 'video.mp4', 'role': 'video', 'bytes': 24, 'sha256': 'a' * 64},
                  {'name': '文案.md', 'role': 'copy', 'bytes': 10, 'sha256': 'b' * 64, 'channel': 'youtube'}],
        'accountId': 'account', 'videoType': 'ai-tech-explainer', 'language': 'zh',
        'channels': ['youtube'], 'channelTitles': {'youtube': '你好，世界'},
        'youtubeMetadata': {'description': '第一行\n第二行', 'tags': ['AI', '技术'], 'version': 1},
        'publications': [], 'currentRevisionPublications': [], 'currentRevisionStatus': 'pending',
    }
    item['manifestHash'] = manifest_hash(item)
    return item


class JsVideoDeviceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='native-js-video-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.home = self.root / 'gateway'
        self.store = JsVideoStore(self.home)
        self.store.initialize()
        self.now = 1700000000000

    def assert_error(self, status, callback, *args, **kwargs):
        with self.assertRaises(RoutingError) as caught:
            callback(*args, **kwargs)
        self.assertEqual(caught.exception.status, status)

    def register(self, name='Mac Studio', workspace=None):
        workspace = workspace or identity('w')
        pairing = self.store.create_pairing(self.now)
        return self.store.register({'workspaceId': workspace, 'name': name, 'workbenchUrl': 'http://127.0.0.1:8791',
                                    'code': pairing['code']}, self.now)

    def report(self, registration, item=None, sequence=1, shared=True, **changes):
        payload = {'workspaceId': registration['workspaceId'], 'sequence': sequence, 'shareProjects': shared,
                   'projects': [{'projectId': item['projectId'], 'title': item['title']}] if item else [],
                   'deliveries': [item] if item else []}
        payload.update(changes)
        return self.store.heartbeat(payload, registration['token'], self.now)

    def test_explicit_initialize_pairing_expiry_single_use_and_private_files(self):
        empty = JsVideoStore(self.root / 'empty')
        self.assertFalse(empty.path.exists())
        self.assert_error(503, empty.index)
        self.assertEqual(empty.initialize(), empty.initialize())
        pairing = self.store.create_pairing(self.now)
        payload = {'workspaceId': identity('w'), 'name': 'Mac', 'workbenchUrl': 'http://localhost:8791', 'code': pairing['code']}
        self.assert_error(401, self.store.register, payload, self.now + 600000)
        result = self.store.register(payload, self.now)
        self.assert_error(401, self.store.register, {**payload, 'workspaceId': identity('w')}, self.now)
        second_code = self.store.create_pairing(self.now)['code']
        self.assert_error(409, self.store.register, {**payload, 'code': second_code}, self.now)
        state = self.store.path.read_text()
        self.assertNotIn(result['token'], state)
        self.assertNotIn(pairing['code'], state)
        self.assertIn(hashlib.sha256(result['token'].encode()).hexdigest(), state)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.home.stat().st_mode & 0o777, 0o700)

    def test_independent_same_aliases_restart_offline_and_credential_redaction(self):
        first, second = self.register(), self.register('MacBook Pro')
        items = [delivery(first['workspaceId']), delivery(second['workspaceId'])]
        for registration, item in zip((first, second), items):
            self.report(registration, item)
            self.store.configure_proxy(registration['workspaceId'], 'http://127.0.0.1:8791', 'private-workbench-token')
        index = JsVideoStore(self.home).index(self.now)
        self.assertEqual(len(index['deliveries']), 2)
        self.assertEqual([item['id'] for item in index['deliveries']], ['D0043', 'D0043'])
        self.assertEqual(len(index['projects']), 2)
        self.assertTrue(all(item['online'] for item in index['devices']))
        self.assertFalse(any(item['online'] for item in self.store.index(self.now + 90001)['devices']))
        for credential in (first['token'], second['token'], 'private-workbench-token', 'tokenHash'):
            self.assertNotIn(credential, json.dumps(index))

    def test_replay_stale_sequences_manifest_tampering_and_failed_transactions(self):
        registration = self.register()
        item = delivery(registration['workspaceId'])
        self.report(registration, item, 2)
        self.assertEqual(self.report(registration, item, 2), {'ok': True, 'sequence': 2})
        self.assertTrue(self.report(registration, item, 1)['ignored'])
        self.assert_error(401, self.report, {**registration, 'token': 'wrong'}, item, 3)
        self.assert_error(409, self.report, registration, {**item, 'title': '篡改'}, 3)
        changed = {**item, 'publications': [{'platform': 'youtube', 'url': 'https://example.com/video'}]}
        self.assert_error(409, self.report, registration, changed, 3)
        self.assert_error(409, self.report, registration, item, 2, projects=[])
        self.assertEqual(self.store.index(self.now)['deliveries'][0]['publications'], [])
        changed['recordSequence'] = 2
        self.report(registration, changed, 3)
        self.assertEqual(self.store.index(self.now)['deliveries'][0]['publications'], changed['publications'])

    def test_visibility_does_not_erase_owner_or_version_high_watermarks(self):
        owner, other = self.register(), self.register('Other')
        first = delivery(owner['workspaceId'])
        self.report(owner, first)
        newer = {**first, 'revisionId': identity('r'), 'revisionNumber': 2, 'recordSequence': 2, 'title': '新版本'}
        newer['manifestHash'] = manifest_hash(newer)
        self.report(owner, newer, 2)
        self.report(owner, sequence=3, shared=False)
        self.assertEqual(self.store.index(self.now)['deliveries'], [])
        self.assert_error(409, self.report, owner, first, 4)
        self.assert_error(409, self.report, other, {**newer, 'ownerWorkspaceId': other['workspaceId']})
        self.report(other, {**first, 'readOnly': True})
        self.report(owner, newer, 4)
        combined = self.store.index(self.now)['deliveries'][0]
        self.assertEqual(combined['revisionNumber'], 2)
        self.assertFalse(combined['readOnly'])
        self.assertEqual(len(combined['locations']), 2)

    def test_readonly_legacy_copies_merge_conflicts_fail_and_designated_owner_can_claim(self):
        first, second, owner = self.register(), self.register('Copy'), self.register('Owner')
        item = delivery(owner['workspaceId'])
        item.update(ownerWorkspaceId=None, readOnly=True, publications=[{'platform': 'youtube', 'revisionId': None,
                                                                      'manifestHash': None, 'legacyVersionUnknown': True}])
        self.report(first, item)
        conflicting = {**item, 'title': '不同内容'}
        conflicting['manifestHash'] = manifest_hash(conflicting)
        self.assert_error(409, self.report, second, conflicting)
        self.report(second, item)
        self.assertEqual(len(self.store.index(self.now)['deliveries']), 1)
        self.assertEqual(len(self.store.index(self.now)['deliveries'][0]['locations']), 2)
        state = json.loads(self.store.path.read_text())
        self.assertNotIn(item['deliveryId'], state['records'])
        self.assertIn(item['deliveryId'] + '/' + item['revisionId'], state['revisionFingerprints'])
        self.report(owner, {**item, 'ownerWorkspaceId': owner['workspaceId'], 'readOnly': False})
        self.assertEqual(self.store.index(self.now)['deliveries'][0]['ownerWorkspaceId'], owner['workspaceId'])

    def test_replica_availability_only_routes_matching_selected_revision(self):
        owner, replica = self.register(), self.register('Replica')
        first = delivery(owner['workspaceId'])
        self.report(owner, {**first, 'availability': 'missing'})
        self.report(replica, {**first, 'readOnly': True})
        self.store.configure_proxy(replica['workspaceId'], 'http://127.0.0.1:8792', 'replica-token')
        combined = self.store.index(self.now)['deliveries'][0]
        self.assertEqual(combined['location']['workspaceId'], replica['workspaceId'])
        self.assertEqual(combined['availability'], 'local')
        newer = {**first, 'revisionId': identity('r'), 'revisionNumber': 2, 'recordSequence': 2, 'availability': 'missing'}
        self.report(owner, newer, 2)
        combined = self.store.index(self.now)['deliveries'][0]
        self.assertEqual(combined['location']['workspaceId'], owner['workspaceId'])
        self.assertEqual(combined['availability'], 'missing')

    def test_revocation_removes_proxy_and_device_token_cannot_remove_other_device(self):
        first, second = self.register(), self.register('Other')
        self.store.configure_proxy(first['workspaceId'], 'http://127.0.0.1:8791', 'workbench-token')
        self.assertEqual(self.store.proxy(first['workspaceId'])['token'], 'workbench-token')
        self.assert_error(401, self.store.remove, first['workspaceId'], second['token'])
        self.store.remove(first['workspaceId'], first['token'])
        self.assert_error(404, self.store.proxy, first['workspaceId'])
        self.assertNotIn(first['workspaceId'], json.loads(self.store.proxies_path.read_text()))
        # A stale manually-restored mapping cannot bypass current membership.
        self.store.configure_proxy(first['workspaceId'], 'http://127.0.0.1:8791', 'workbench-token')
        self.assert_error(404, self.store.proxy, first['workspaceId'])
        self.assert_error(401, self.report, first)

    def test_input_validation_and_duplicate_identity(self):
        registration = self.register()
        item = delivery(registration['workspaceId'])
        self.assert_error(403, self.report, registration, {**item, 'ownerWorkspaceId': identity('w')})
        self.assert_error(400, self.report, registration, item, deliveries=[item, item])
        for value in (True, 0, -1, 1.5, 9007199254740992):
            self.assert_error(400, self.report, registration, item, value)
        for name in ('../secret', '.hidden', 'folder/file', 'folder\\file'):
            bad = copy.deepcopy(item)
            bad['files'][0]['name'] = name
            bad['manifestHash'] = manifest_hash(bad)
            self.assert_error(400, self.report, registration, bad)
        for url in ('file:///tmp', 'http://user:pass@example.com', 'http://example.com?x=1', 'http://example.com/#hash'):
            self.assert_error(400, self.store.configure_proxy, registration['workspaceId'], url, 'token')

    def test_explicit_migration_preserves_credentials_records_and_refuses_overwrite(self):
        registration = self.register()
        item = delivery(registration['workspaceId'])
        self.report(registration, item)
        self.store.configure_proxy(registration['workspaceId'], 'http://127.0.0.1:8791', 'workbench-secret')
        (self.home / 'gateway-token').write_text('standalone-admin-secret')
        before = self.store.path.read_bytes()
        target = JsVideoStore(self.root / 'migrated')
        result = target.import_legacy(self.home)
        self.assertTrue(result['imported'])
        self.assertEqual(target.index(self.now), self.store.index(self.now))
        self.assertEqual(target.proxy(registration['workspaceId']), self.store.proxy(registration['workspaceId']))
        self.assertFalse((target.home / 'gateway-token').exists())
        payload = {'workspaceId': registration['workspaceId'], 'sequence': 2, 'shareProjects': False, 'projects': [], 'deliveries': []}
        self.assertTrue(target.heartbeat(payload, registration['token'], self.now)['ok'])
        self.assert_error(409, target.import_legacy, self.home)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(JsVideoStore(self.root / 'absent').import_legacy(self.root / 'missing'),
                         {'imported': False, 'reason': 'source_missing'})

    def test_concurrent_pairing_updates_and_killed_holder_leave_no_stale_lock(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(lambda _: JsVideoStore(self.home).create_pairing(self.now), range(24)))
        self.assertEqual(len(json.loads(self.store.path.read_text())['pairings']), 24)
        script = ('import fcntl,sys,time; handle=open(sys.argv[1],"a+"); '
                  'fcntl.flock(handle,fcntl.LOCK_EX); print("locked",flush=True); time.sleep(30)')
        process = subprocess.Popen([sys.executable, '-c', script, str(self.store.lock_path)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.kill() if process.poll() is None else None)
        self.assertEqual(process.stdout.readline().strip(), 'locked')
        process.kill()
        process.wait(timeout=5)
        process.stdout.close()
        self.assertTrue(self.store.create_pairing(self.now)['code'])
        self.assertEqual(len(json.loads(self.store.path.read_text())['pairings']), 25)

    def test_json_canonicalization_uses_javascript_numbers_and_key_order(self):
        value = {'20': 'twenty', '3': 'three', '0': 'zero', 'a': [1.0, 1e-6, 1e-7, 1e20, 1e21, -0.0],
                 '\U0001f600': 'emoji', '\uffff': '\ud800'}
        expected = '{"0":"zero","3":"three","20":"twenty","a":[1,0.000001,1e-7,100000000000000000000,1e+21,0],"😀":"emoji","￿":"\\ud800"}'
        self.assertEqual(canonical_json(value), expected)

    def test_standalone_javascript_hash_and_state_interoperability(self):
        repository = Path(os.environ.get('JS_VIDEO_ROOT', Path(__file__).resolve().parents[4] / 'projects' / 'js-video'))
        if not shutil.which('node') or not (repository / 'tools/network/gateway-store.mjs').is_file():
            self.skipTest('Optional interoperability test requires the sibling js-video checkout and Node')
        registration = self.register()
        item = delivery(registration['workspaceId'])
        # Include nulls, numeric-like keys, Unicode keys, and omitted optional fields.
        item['youtubeMetadata'].update({'nested': {'10': 'ten', '2': 'two', '🎬': None}, 'fraction': 0.000001})
        item['manifestHash'] = manifest_hash(item)
        self.report(registration, item)
        js_root = self.root / 'standalone'
        state_directory = js_root / '.local' / 'devices'
        state_directory.mkdir(parents=True)
        shutil.copy(self.store.path, state_directory / 'gateway.json')
        payload = {'workspaceId': registration['workspaceId'], 'sequence': 1, 'shareProjects': True,
                   'projects': [{'projectId': item['projectId'], 'title': item['title']}], 'deliveries': [item]}
        script = '''
          import fs from 'node:fs';
          const input = JSON.parse(fs.readFileSync(0, 'utf8'));
          const store = await import(input.store);
          const delivery = await import(input.deliveryStore);
          const result = store.heartbeatDevice(input.root, input.payload, input.token, input.now);
          console.log(JSON.stringify({result, index: store.gatewayIndex(input.root, {now:input.now}),
            hash: delivery.manifestHash(input.payload.deliveries[0]), digest: delivery.digest(input.value)}));
        '''
        value = {'numbers': [1e-7, 1e-6, 1e20, 1e21], 'nested': {'20': '二十', '3': None, '🎬': True}}
        process = subprocess.run(['node', '--input-type=module', '-e', script], input=json.dumps({
            'store': (repository / 'tools/network/gateway-store.mjs').as_uri(),
            'deliveryStore': (repository / 'tools/delivery-store.mjs').as_uri(), 'root': str(js_root),
            'payload': payload, 'token': registration['token'], 'now': self.now, 'value': value}),
            text=True, capture_output=True, timeout=20)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result['hash'], item['manifestHash'])
        self.assertEqual(result['digest'], stable_digest(value))
        self.assertEqual(result['index'], self.store.index(self.now))
        # Import JS-rewritten state and repeat the same heartbeat in Python.
        target = JsVideoStore(self.root / 'js-roundtrip')
        target.import_legacy(state_directory)
        self.assertEqual(target.heartbeat(payload, registration['token'], self.now), {'ok': True, 'sequence': 1})


if __name__ == '__main__':
    unittest.main()
