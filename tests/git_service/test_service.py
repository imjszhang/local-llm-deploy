from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_llm_deploy.config import ProjectPaths
from local_llm_deploy.git_service.config import ConfigStore, GitConfigError, ensure_secrets
from local_llm_deploy.git_service.server import make_server
from local_llm_deploy.git_service.store import GitError, GitStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.paths = ProjectPaths(Path(self.temp.name))
        self.clock = [1000.0]
        self.store = GitStore(self.paths, now=lambda: self.clock[0], lease_seconds=10)
        self.project = self.store.project({'name': '项目'})
        self.repo = self.store.repository({'project_id': self.project['id'], 'name': 'code',
                                          'remote_url': 'ssh://git@example.test/team/code.git'})
        self.device = self.pair()
        registered = self.store.register_workspace({'repository_id': self.repo['id'],
                            'device_id': self.device['device_id'], 'path': '/tmp/example'})
        self.workspace = registered['workspace']
        job = self.store.claim(self.device['token'], {})
        self.complete(job, {'workspace': {'id': self.workspace['id'], 'path': '/tmp/example',
                                         'git_common_dir': '/tmp/example/.git', 'kind': 'clone'},
                            'snapshot': {'sequence': 0, 'head': 'abc'}})

    def pair(self):
        pairing = self.store.create_pairing()
        return self.store.pair({'name': 'Mac', 'code': pairing['code'], 'protocol_version': 1})

    def identity(self, job):
        return {'job_id': job['id'], 'attempt': job['attempt'], 'lease_token': job['lease_token']}

    def complete(self, job, result=None):
        return self.store.complete(self.device['token'], dict(self.identity(job), status='succeeded', result=result or {}))

    def create(self, operation='fetch', key='test', **changes):
        payload = {'workspace_id': self.workspace['id'], 'operation': operation, 'idempotency_key': key,
                   'parameters': {}, 'expected_state': {'head': 'abc'}}
        payload.update(changes)
        return payload, self.store.create_job(payload)

    def test_lost_claim_response_returns_same_attempt(self):
        self.create()
        first = self.store.claim(self.device['token'], {})
        second = self.store.claim(self.device['token'], {})
        self.assertEqual(self.identity(first), self.identity(second))
        self.store.started(self.device['token'], self.identity(first))
        self.assertIsNone(self.store.claim(self.device['token'], {}))

    def test_idempotency_conflict_and_revision(self):
        payload, job = self.create()
        self.assertEqual(self.store.create_job(payload)['id'], job['id'])
        with self.assertRaises(GitError):
            self.store.create_job(dict(payload, parameters={'remote': 'other'}))
        with self.assertRaises(GitError):
            self.store.project({'revision': 0, 'name': 'wrong'}, self.project['id'])
        updated = self.store.project({'revision': 1, 'name': 'new'}, self.project['id'])
        self.assertEqual(updated['revision'], 2)

    def test_uncertain_blocks_writes_and_accepts_late_completion(self):
        _, first = self.create(key='one')
        claimed = self.store.claim(self.device['token'], {})
        self.store.started(self.device['token'], self.identity(claimed))
        self.clock[0] += 11
        self.assertEqual(self.store.job(first['id'])['status'], 'uncertain')
        self.create(key='two')
        self.assertIsNone(self.store.claim(self.device['token'], {}))
        self.complete(claimed)
        self.assertIsNotNone(self.store.claim(self.device['token'], {}))

    def test_other_device_and_revocation(self):
        self.create()
        job = self.store.claim(self.device['token'], {})
        other = self.pair()
        with self.assertRaises(GitError):
            self.store.complete(other['token'], dict(self.identity(job), status='succeeded'))
        self.store.revoke(self.device['device_id'])
        with self.assertRaises(GitError):
            self.complete(job)
        self.assertEqual(self.store.job(job['id'])['status'], 'uncertain')

    def test_late_result_after_manual_resolution_is_acknowledged_without_overwrite(self):
        self.create()
        job = self.store.claim(self.device['token'], {})
        self.clock[0] += 11
        self.store.jobs()
        self.store.resolve(job['id'], {'status': 'failed', 'confirmed_stopped': True, 'note': 'checked'})
        late = self.complete(job, {'head': 'different'})
        self.assertEqual(late['status'], 'failed')
        self.assertEqual(late['result']['note'], 'checked')
        self.assertTrue(late['late_result_received'])

    def test_snapshot_sequence_and_workspace_owner(self):
        body = {'workspace_id': self.workspace['id'], 'sequence': 5, 'snapshot': {'head': 'new'}}
        self.store.snapshot(self.device['token'], body)
        old = self.store.snapshot(self.device['token'], dict(body, sequence=4, snapshot={'head': 'old'}))
        self.assertEqual(old['snapshot']['head'], 'new')
        with self.assertRaises(GitError):
            self.store.snapshot(self.pair()['token'], body)

    def test_same_common_directory_uncertain_blocks_worktree(self):
        registered = self.store.register_workspace({'repository_id': self.repo['id'],
                            'device_id': self.device['device_id'], 'path': '/tmp/linked'})
        job = self.store.claim(self.device['token'], {})
        self.complete(job, {'workspace': {'id': registered['workspace']['id'], 'path': '/tmp/linked',
                                         'git_common_dir': '/tmp/example/.git', 'kind': 'worktree'},
                            'snapshot': {'sequence': 1, 'head': 'def'}})
        self.create(key='one')
        self.store.claim(self.device['token'], {})
        self.clock[0] += 11
        self.create(key='two', workspace_id=registered['workspace']['id'])
        self.assertIsNone(self.store.claim(self.device['token'], {}))

    def test_clone_reservation_and_maintenance(self):
        payload = {'operation': 'clone', 'repository_id': self.repo['id'], 'device_id': self.device['device_id'],
                   'parameters': {'path': '/tmp/new'}, 'idempotency_key': 'clone'}
        job = self.store.create_job(payload)
        self.assertEqual(job['id'], self.store.create_job(payload)['id'])
        self.assertEqual(len(self.store.list('workspaces')), 2)
        self.store.set_maintenance(True)
        self.assertIsNone(self.store.claim(self.device['token'], {}))
        with self.assertRaises(GitError):
            self.create(key='maintenance')

    def test_pairing_single_use_and_remote_credentials(self):
        pair = self.store.create_pairing()
        body = {'name': 'one', 'protocol_version': 1, 'code': pair['code']}
        self.store.pair(body)
        with self.assertRaises(GitError):
            self.store.pair(body)
        with self.assertRaises(GitError):
            self.store.repository({'project_id': self.project['id'], 'name': 'bad',
                                   'remote_url': 'https://user:secret@example.test/repo.git'})

    def test_hosted_create_is_durable_idempotent_and_respects_maintenance(self):
        class Client:
            base_url = 'https://example.test'
            calls = 0

            def create_repository(client, payload):
                client.calls += 1
                return dict(payload, provider=client.base_url, provider_id=55,
                            remote_url='ssh://git@example.test/team/hosted.git')

        client = Client()
        payload = {'project_id': self.project['id'], 'name': 'hosted', 'owner': 'team'}
        created = self.store.hosted_repository(payload, client)
        self.assertEqual(self.store.hosted_repository(payload, client)['id'], created['id'])
        self.assertEqual(client.calls, 1)
        hosted_job = next(job for job in self.store.jobs() if job['operation'] == 'create_repository')
        self.assertEqual(hosted_job['status'], 'succeeded')
        self.assertEqual(hosted_job['result']['repository_id'], created['id'])
        self.store.set_maintenance(True)
        with self.assertRaises(GitError):
            self.store.hosted_repository(dict(payload, name='blocked'), client)
        self.assertEqual(client.calls, 1)

    def test_hosted_create_unknown_is_visible_to_backup_and_reconciles(self):
        class Client:
            base_url = 'https://example.test'
            calls = 0

            def create_repository(client, payload):
                client.calls += 1
                if client.calls == 1:
                    raise GitError('response lost', 503)
                return dict(payload, provider=client.base_url, provider_id=56,
                            remote_url='ssh://git@example.test/team/recovered.git')

        client = Client()
        payload = {'project_id': self.project['id'], 'name': 'recovered', 'owner': 'team'}
        with self.assertRaises(GitError):
            self.store.hosted_repository(payload, client)
        active = self.store.active_jobs()
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]['status'], 'uncertain')
        recovered = self.store.hosted_repository(payload, client)
        self.assertEqual(self.store.active_jobs(), [])
        self.assertEqual(self.store.job(active[0]['id'])['result']['repository_id'], recovered['id'])

    def test_backup_restores_revoked_device_and_projects(self):
        self.store.revoke(self.device['device_id'])
        backup = Path(self.temp.name) / 'backup.sqlite3'
        self.store.backup(backup)
        restored_root = Path(self.temp.name) / 'restored'
        target = restored_root / 'data/git-service/state.sqlite3'
        target.parent.mkdir(parents=True)
        target.write_bytes(backup.read_bytes())
        restored = GitStore(restored_root)
        self.assertEqual(restored.list('projects')[0]['id'], self.project['id'])
        with self.assertRaises(GitError):
            restored.heartbeat(self.device['token'], {})


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.paths = ProjectPaths(Path(self.temp.name))
        self.paths.api_key.write_text('root-test-key\n')
        self.server = make_server(self.paths, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)
        self.token = ensure_secrets(self.paths)['internal_key']

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, path, method='GET', payload=None, headers=None):
        body = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.url + path, data=body, method=method,
                          headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except HTTPError as error:
            return error.code, json.loads(error.read())

    def test_admin_and_device_credentials_are_distinct(self):
        self.assertEqual(self.request('/api/v1/state')[0], 401)
        status, response = self.request('/api/v1/pairings', 'POST', {}, {'Authorization': 'Bearer ' + self.token})
        self.assertEqual(status, 200)
        _, device = self.request('/agent/v1/pair', 'POST',
                                 {'code': response['data']['code'], 'name': 'test', 'protocol_version': 1})
        self.assertEqual(self.request('/api/v1/state', headers={'Authorization': 'Bearer ' + device['data']['token']})[0], 401)
        self.assertEqual(self.request('/agent/v1/heartbeat', 'POST', {}, {'Authorization': 'Bearer ' + self.token})[0], 401)

    def test_signature_binds_request_and_rejects_replay(self):
        config = ConfigStore(self.paths).load()
        import time
        stamp, nonce = str(int(time.time())), 'a' * 32
        key = Path(config['app']['key_file']).read_bytes()
        message = '\n'.join(('v1', 'git-projects', '/projects', 'GET', '/api/v1/state', stamp, nonce,
                             hashlib.sha256(b'').hexdigest()))
        signature = hmac.new(key, message.encode(), hashlib.sha256).hexdigest()
        headers = {'X-Gateway-App-Authorization': 'v1.' + stamp + '.' + nonce + '.' + signature}
        self.assertEqual(self.request('/api/v1/state', headers=headers)[0], 200)
        self.assertEqual(self.request('/api/v1/state', headers=headers)[0], 401)
        self.assertEqual(self.request('/api/v1/projects', headers=headers)[0], 401)

    def test_configuration_revision_and_loopback(self):
        store = ConfigStore(self.paths)
        config = store.load()
        self.assertEqual(store.save(config)['revision'], 1)
        with self.assertRaises(GitConfigError):
            store.save(config)
        config['listen']['host'] = '0.0.0.0'
        with self.assertRaises(GitConfigError):
            store.save(config)


class HostingTests(unittest.TestCase):
    def test_lost_create_response_reconciles_existing_private_repository(self):
        from local_llm_deploy.git_service.hosting import GiteaClient
        client = GiteaClient({'public_url': 'http://127.0.0.1:3001', 'api_token_file': '/unused'})
        calls = []
        repository = {'id': 7, 'name': 'code', 'owner': {'login': 'owner'}, 'private': True,
                      'ssh_url': 'ssh://git@example.test/owner/code.git',
                      'html_url': 'https://example.test/owner/code'}

        def request(method, path, payload=None):
            calls.append((method, path))
            if path == '/user':
                return {'login': 'owner'}
            if method == 'POST':
                raise GitError('response lost', 503)
            if len(calls) == 2:
                raise GitError('not found', 404, 'hosting_not_found')
            return repository

        client.request = request
        result = client.create_repository({'project_id': 'project', 'name': 'code'})
        self.assertEqual(result['provider_id'], 7)
        self.assertEqual(calls[-1], ('GET', '/repos/owner/code'))

    def test_summary_uses_stable_repository_id_after_rename(self):
        from local_llm_deploy.git_service.hosting import GiteaClient
        client = GiteaClient({'public_url': 'http://127.0.0.1:3001', 'api_token_file': '/unused'})
        calls = []

        def request(method, path, payload=None):
            calls.append(path)
            if path == '/repositories/7':
                return {'name': 'new', 'owner': {'login': 'new-owner'},
                        'ssh_url': 'ssh://git@example.test/new-owner/new.git',
                        'clone_url': 'https://example.test/new-owner/new.git'}
            return []

        client.request = request
        result = client.summary({'provider_id': 7, 'name': 'old', 'owner': 'old-owner'})
        self.assertEqual(result['name'], 'new')
        self.assertEqual(calls, ['/repositories/7', '/repos/new-owner/new/pulls?state=open&limit=20'])
