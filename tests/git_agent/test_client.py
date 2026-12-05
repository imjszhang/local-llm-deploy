from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

from local_llm_deploy.git_agent.client import Agent, AgentError, pair
from local_llm_deploy.git_service.server import ProjectServer


class AgentIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.server = ProjectServer(('127.0.0.1', 0), self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.url = f'http://127.0.0.1:{self.server.server_port}/agent/v1'
        self.store = self.server.store
        self.project = self.store.project({'name': 'Test project'})
        self.repository = self.store.repository({'project_id': self.project['id'], 'name': 'test',
                                                 'remote_url': 'https://example.invalid/test.git'})

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def device(self, name):
        root = self.root / name
        root.mkdir()
        repo = root / 'repo'
        repo.mkdir()
        subprocess.run(['git', 'init', '-b', 'main', str(repo)], check=True, capture_output=True)
        for key, value in (('user.name', 'Test'), ('user.email', 'test@example.invalid')):
            subprocess.run(['git', '-C', str(repo), 'config', key, value], check=True)
        home = self.root / (name + '-agent')
        device = pair(home, self.url, self.store.create_pairing()['code'], name, [str(root)])
        workspace = self.store.register_workspace({'repository_id': self.repository['id'],
                                                   'device_id': device['device_id'], 'path': str(repo)})['workspace']
        agent = Agent(home)
        agent.run(once=True)
        return agent, repo, workspace

    def test_two_agents_and_lost_commit_receipt(self):
        first, repo, workspace = self.device('first')
        second, other_repo, other_workspace = self.device('second')
        self.assertNotEqual(workspace['id'], other_workspace['id'])
        (repo / 'file.txt').write_text('hello\n')
        preview = self.store.create_job({'operation': 'preview', 'workspace_id': workspace['id'],
                                        'parameters': {'paths': ['file.txt']}, 'idempotency_key': 'preview'})
        first.run(once=True)
        state = self.store.job(preview['id'])['result']['expected_state']
        commit = self.store.create_job({'operation': 'commit', 'workspace_id': workspace['id'],
                                       'parameters': {'paths': ['file.txt'], 'message': 'first commit'},
                                       'expected_state': state, 'idempotency_key': 'commit'})
        original = first.client.post
        lost = [False]

        def lose_receipt(route, payload=None):
            value = original(route, payload)
            if route == 'complete' and not lost[0]:
                lost[0] = True
                raise AgentError('simulated receipt loss')
            return value

        first.client.post = lose_receipt
        with self.assertRaises(AgentError):
            first.run(once=True)
        self.assertEqual(self.store.job(commit['id'])['status'], 'succeeded')
        resumed = Agent(first.home)
        resumed.run(once=True)
        self.assertEqual(subprocess.check_output(['git', '-C', str(repo), 'rev-list', '--count', 'HEAD']).strip(), b'1')
        second.run(once=True)
        self.assertFalse((other_repo / 'file.txt').exists())
        self.assertEqual(len(self.store.devices()), 2)

    def test_revoked_device_cannot_claim(self):
        agent, _, _ = self.device('revoked')
        self.store.revoke(agent.config['device_id'])
        with self.assertRaisesRegex(AgentError, '401'):
            agent.run(once=True)


if __name__ == '__main__':
    unittest.main()
