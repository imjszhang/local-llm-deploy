"""Compatibility, local storage and migration tests for the native remake app."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from local_llm_deploy.gateway.remake_devices import (
    GATEWAY_SCHEMA, PAIRING_TTL_MS, SESSION_TTL_MS, RemakeStore,
)
from local_llm_deploy.gateway.routing import RoutingError
from local_llm_deploy.storage import atomic_json


AT = int(datetime(2026, 12, 5, tzinfo=timezone.utc).timestamp() * 1000)
STAMP = '2026-12-05T00:00:00.000Z'
DEVICE_ONE = 'd-11111111-1111-4111-8111-111111111111'
DEVICE_TWO = 'd-22222222-2222-4222-8222-222222222222'
PROJECT_ID = 'p-33333333-3333-4333-8333-333333333333'


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class RemakeDeviceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.at = AT
        self.store = RemakeStore(self.root / 'native', now=lambda: self.at)

    def initialize(self):
        return self.store.initialize()

    def register(self, device_id=DEVICE_ONE, name='制作工作站', code=None):
        code = code or self.store.pairing()['code']
        body = {'deviceId': device_id, 'code': code, 'name': name,
                'workbenchUrl': 'http://localhost:8080/remake', 'version': '0.4.0'}
        return self.store.register(body)

    def heartbeat(self, device_id=DEVICE_ONE, **changes):
        return {'deviceId': device_id, 'name': '制作工作站', 'workbenchUrl': 'http://localhost:8080/remake/',
                'version': '0.4.0', 'shareProjects': True,
                'projects': [{'id': PROJECT_ID, 'slug': 'example', 'title': '示例制作'}], **changes}

    def assert_error(self, code, operation, status=None):
        with self.assertRaises(RoutingError) as caught:
            operation()
        self.assertEqual(caught.exception.code, code)
        if status is not None:
            self.assertEqual(caught.exception.status, status)

    def legacy(self):
        devices = []
        for device_id, name, token in ((DEVICE_ONE, 'Mac One', 'B' * 43), (DEVICE_TWO, 'Mac Two', 'C' * 43)):
            devices.append({
                'deviceId': device_id, 'name': name, 'workbenchUrl': 'http://localhost:8080/remake/',
                'version': '0.4.0', 'tokenHash': digest(token), 'registeredAt': STAMP, 'lastSeen': STAMP,
                'shareProjects': True, 'projects': [{'id': PROJECT_ID, 'slug': 'example', 'title': '旧制作', 'updatedAt': STAMP}],
            })
        state = {
            'schema': GATEWAY_SCHEMA, 'gatewayId': 'g-44444444-4444-4444-8444-444444444444',
            'createdAt': STAMP, 'adminTokenHash': digest('A' * 43), 'devices': devices,
            'pairings': [{'codeHash': digest('D' * 22), 'expiresAt': AT + PAIRING_TTL_MS},
                        {'codeHash': digest('E' * 22), 'expiresAt': AT - 1}],
            'sessions': [{'tokenHash': digest('S' * 43), 'expiresAt': AT + SESSION_TTL_MS},
                         {'tokenHash': digest('X' * 43), 'expiresAt': AT - 1}],
            'preservedExtension': {'migration': 'keep exact JSON data'},
        }
        source = self.root / 'legacy' / 'registry.json'
        atomic_json(source, state)
        credential = source.parent / 'admin-token'
        credential.write_text('A' * 43 + '\n')
        return source, credential, state

    def test_constructor_and_uninitialized_reads_do_not_create_state(self):
        for read in (self.store.health, self.store.devices, self.store.projects, lambda: self.store.device(DEVICE_ONE)):
            self.assert_error('GATEWAY_NOT_INITIALIZED', read, 503)
        self.assertFalse(self.store.home.exists())

    def test_initialization_private_permissions_and_no_overwrite(self):
        initialized = self.initialize()
        self.assertRegex(initialized['gatewayId'], r'^g-')
        self.assertRegex(initialized['adminToken'], r'^[A-Za-z0-9_-]{43}$')
        before = self.store.path.read_bytes()
        self.assertNotIn(initialized['adminToken'].encode(), before)
        self.assertEqual(stat.S_IMODE(self.store.home.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.store.home / 'registry.lock').stat().st_mode), 0o600)
        self.assert_error('GATEWAY_ALREADY_INITIALIZED', self.initialize, 409)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.store.health(), {'ok': True, 'service': 'video-remake-gateway'})

    def test_registration_and_heartbeat_keep_original_response_contract(self):
        gateway = self.initialize()
        paired = self.store.pairing()
        self.assertEqual(paired['expiresAt'], '2026-12-05T00:10:00.000Z')
        registered = self.register(code=paired['code'])
        self.assertEqual(set(registered), {'gatewayId', 'deviceToken'})
        self.assertEqual(registered['gatewayId'], gateway['gatewayId'])
        result = self.store.heartbeat(self.heartbeat(), registered['deviceToken'])
        self.assertEqual(result, {'ok': True, 'gatewayId': gateway['gatewayId'], 'lastSeen': STAMP})
        public = self.store.devices()['devices'][0]
        self.assertEqual(public['workbenchUrl'], 'http://localhost:8080/remake/')
        self.assertEqual(public['projectCount'], 1)
        self.assertTrue(public['online'])
        self.assertEqual(set(public), {'deviceId', 'name', 'workbenchUrl', 'version', 'lastSeen', 'registeredAt',
                                       'shareProjects', 'online', 'projectCount'})
        self.assertNotIn(registered['deviceToken'], json.dumps(self.store.devices()))
        self.assertNotIn('tokenHash', json.dumps(self.store.projects()))
        self.at += 90001
        self.assertFalse(self.store.device(DEVICE_ONE)['online'])
        self.assertFalse(self.store.projects()['projects'][0]['locations'][0]['online'])

    def test_project_identity_merges_locations_without_merging_equal_slugs(self):
        self.initialize()
        one, two = self.register(), self.register(DEVICE_TWO)
        for device_id, token in ((DEVICE_ONE, one['deviceToken']), (DEVICE_TWO, two['deviceToken'])):
            self.store.heartbeat(self.heartbeat(device_id, projects=[
                {'id': PROJECT_ID, 'slug': 'example', 'title': '共享制作', 'status': 'draft', 'updatedAt': '2026-12-05T08:00:00+08:00'},
                {'slug': 'old-project', 'title': '没有永久编号'},
            ]), token)
        projects = self.store.projects()['projects']
        self.assertEqual(len(projects), 3)
        self.assertEqual(projects[0]['key'], PROJECT_ID)
        self.assertEqual(len(projects[0]['locations']), 2)
        self.assertEqual(projects[0]['locations'][0]['url'], 'http://localhost:8080/remake/#project=example')
        self.assertEqual(projects[0]['locations'][0]['updatedAt'], STAMP)
        self.store.heartbeat(self.heartbeat(DEVICE_ONE, shareProjects=False), one['deviceToken'])
        self.assertEqual(self.store.device(DEVICE_ONE)['projectCount'], 0)
        self.assertEqual(json.loads(self.store.path.read_text())['devices'][0]['projects'], [])
        self.assertEqual(len(self.store.projects()['projects']), 2)

    def test_pairing_is_single_use_expires_and_failed_duplicate_does_not_consume_it(self):
        self.initialize()
        first = self.store.pairing()['code']
        self.register(code=first)
        self.assert_error('GATEWAY_PAIRING_INVALID', lambda: self.register(DEVICE_TWO, code=first), 401)
        second = self.store.pairing()['code']
        self.assert_error('GATEWAY_DEVICE_EXISTS', lambda: self.register(code=second), 409)
        self.register(DEVICE_TWO, code=second)
        expired = self.store.pairing()['code']
        self.at += PAIRING_TTL_MS
        self.assert_error('GATEWAY_PAIRING_INVALID', lambda: self.register(f'd-{uuid4()}', code=expired), 401)

    def test_concurrent_registration_consumes_pairing_once(self):
        self.initialize()
        code = self.store.pairing()['code']
        def join(device_id):
            try:
                self.register(device_id, code=code)
                return 'registered'
            except RoutingError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(join, (DEVICE_ONE, DEVICE_TWO)))
        self.assertCountEqual(results, ['registered', 'GATEWAY_PAIRING_INVALID'])
        self.assertEqual(len(self.store.devices()['devices']), 1)

    def test_device_credentials_are_scoped_and_revocation_invalidates_proxy_lookup(self):
        self.initialize()
        one, two = self.register(), self.register(DEVICE_TWO)
        before = self.store.path.read_bytes()
        self.assert_error('GATEWAY_UNAUTHORIZED', lambda: self.store.heartbeat(self.heartbeat(), two['deviceToken']), 401)
        self.assert_error('GATEWAY_UNAUTHORIZED', lambda: self.store.unregister({'deviceId': DEVICE_ONE}, two['deviceToken']), 401)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.store.revoke(DEVICE_ONE), {'deviceId': DEVICE_ONE, 'revoked': True})
        self.assert_error('GATEWAY_NOT_FOUND', lambda: self.store.device(DEVICE_ONE), 404)
        self.assert_error('GATEWAY_UNAUTHORIZED', lambda: self.store.heartbeat(self.heartbeat(), one['deviceToken']), 401)
        self.assertEqual(self.store.unregister({'deviceId': DEVICE_TWO}, two['deviceToken']), {'ok': True, 'deviceId': DEVICE_TWO})

    def test_management_auth_and_session_expiry_match_legacy_behavior(self):
        initialized = self.initialize()
        self.assert_error('GATEWAY_UNAUTHORIZED', lambda: self.store.devices(auth={}), 401)
        self.assert_error('GATEWAY_UNAUTHORIZED', lambda: self.store.pairing(auth={'bearer': 'wrong'}), 401)
        session = self.store.create_session({'token': initialized['adminToken']})
        auth = {'session': session['sessionToken']}
        self.store.authorize_admin(auth)
        self.assertEqual(self.store.projects(auth=auth)['projects'], [])
        self.at += SESSION_TTL_MS
        before = self.store.path.read_bytes()
        self.assert_error('GATEWAY_UNAUTHORIZED', lambda: self.store.devices(auth=auth), 401)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.store.delete_session(session['sessionToken']), {'ok': True})
        self.store.pairing(auth={'bearer': initialized['adminToken']})

    def test_invalid_fields_urls_and_project_summaries_leave_heartbeat_unchanged(self):
        self.initialize()
        token = self.register()['deviceToken']
        invalid = [
            self.heartbeat(secret='must not be retained'),
            self.heartbeat(shareProjects='true'),
            self.heartbeat(workbenchUrl='http://user:password@localhost/'),
            self.heartbeat(workbenchUrl='http://localhost/?token=secret'),
            self.heartbeat(workbenchUrl='javascript:alert(1)'),
            self.heartbeat(projects=[{'slug': 'same', 'title': 'one'}, {'slug': 'same', 'title': 'two'}]),
            self.heartbeat(projects=[{'slug': '../outside', 'title': 'invalid'}]),
            self.heartbeat(projects=[{'slug': 'okay', 'title': 'invalid', 'sourcePath': '/private'}]),
            self.heartbeat(projects=[{'slug': 'okay', 'title': 'invalid', 'id': 'p-not-uuid'}]),
            self.heartbeat(name='bad\x00name'),
        ]
        before = self.store.path.read_bytes()
        for body in invalid:
            self.assert_error('GATEWAY_INVALID', lambda: self.store.heartbeat(body, token), 400)
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_import_preserves_two_devices_pairings_sessions_and_all_credentials(self):
        source, credential, state = self.legacy()
        original, original_secret = source.read_bytes(), credential.read_bytes()
        result = self.store.import_legacy(source, admin_token_file=credential)
        self.assertEqual(result, {'gatewayId': state['gatewayId'], 'imported': True, 'devices': 2, 'pairings': 2, 'sessions': 2})
        self.assertEqual(json.loads(self.store.path.read_text()), state)
        self.assertEqual((self.store.home / 'admin-token').read_bytes(), original_secret)
        self.assertEqual(stat.S_IMODE((self.store.home / 'admin-token').stat().st_mode), 0o600)
        self.assertFalse(self.store.import_legacy(source, admin_token_file=credential)['imported'])
        self.store.authorize_admin({'session': 'S' * 43})
        self.store.authorize_admin({'bearer': 'A' * 43})
        self.store.heartbeat(self.heartbeat(), 'B' * 43)
        self.store.unregister({'deviceId': DEVICE_TWO}, 'C' * 43)
        self.register(DEVICE_TWO, code='D' * 22)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(credential.read_bytes(), original_secret)

    def test_import_never_overwrites_a_newer_heartbeat_or_different_gateway(self):
        source, _, _ = self.legacy()
        self.store.import_legacy(source)
        self.at += 1000
        self.store.heartbeat(self.heartbeat(), 'B' * 43)
        before = self.store.path.read_bytes()
        self.assert_error('GATEWAY_IMPORT_CONFLICT', lambda: self.store.import_legacy(source), 409)
        self.assertEqual(self.store.path.read_bytes(), before)
        another = RemakeStore(self.root / 'other')
        another.initialize()
        self.assert_error('GATEWAY_IMPORT_CONFLICT', lambda: another.import_legacy(source), 409)

    def test_bad_import_or_symlink_source_never_initializes_destination(self):
        source, credential, state = self.legacy()
        credential.write_text('W' * 43)
        self.assert_error('GATEWAY_STORE_INVALID', lambda: self.store.import_legacy(source, admin_token_file=credential), 503)
        self.assertFalse(self.store.home.exists())
        linked = self.root / 'linked.json'
        linked.symlink_to(source)
        self.assert_error('GATEWAY_STORE_INVALID', lambda: self.store.import_legacy(linked), 503)
        state['devices'].append(state['devices'][0])
        atomic_json(source, state)
        self.assert_error('GATEWAY_STORE_INVALID', lambda: self.store.import_legacy(source), 503)
        self.assertFalse(self.store.home.exists())

    def test_symlink_registry_home_and_lock_are_rejected(self):
        source, _, _ = self.legacy()
        self.store.home.symlink_to(source.parent, target_is_directory=True)
        self.assert_error('GATEWAY_STORE_INVALID', self.store.devices, 503)
        self.store.home.unlink()
        self.initialize()
        self.store.path.unlink()
        self.store.path.symlink_to(source)
        self.assert_error('GATEWAY_STORE_INVALID', self.store.devices, 503)
        self.store.path.unlink()
        atomic_json(self.store.path, json.loads(source.read_text()))
        lock = self.store.home / 'registry.lock'
        lock.unlink()
        lock.symlink_to(source)
        before = source.read_bytes()
        self.assert_error('GATEWAY_STORE_INVALID', self.store.pairing, 503)
        self.assertEqual(source.read_bytes(), before)

    def test_failed_atomic_write_preserves_state_and_releases_lock(self):
        self.initialize()
        before = self.store.path.read_bytes()
        with patch('local_llm_deploy.gateway.remake_devices.atomic_json', side_effect=OSError('test disk failure')):
            self.assert_error('GATEWAY_STORE_INVALID', self.store.pairing, 503)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertIn('code', self.store.pairing())

    def test_pairing_limit_and_expiry_pruning(self):
        self.initialize()
        state = json.loads(self.store.path.read_text())
        state['pairings'] = [{'codeHash': digest(str(index)), 'expiresAt': self.at + 1} for index in range(100)]
        atomic_json(self.store.path, state)
        before = self.store.path.read_bytes()
        self.assert_error('GATEWAY_LIMIT', self.store.pairing, 429)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.at += 1
        self.store.pairing()
        self.assertEqual(len(json.loads(self.store.path.read_text())['pairings']), 1)


if __name__ == '__main__':
    unittest.main()
