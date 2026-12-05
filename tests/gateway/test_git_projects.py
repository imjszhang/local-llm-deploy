"""The normal gateway mount authenticates project and device traffic separately."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest

from local_llm_deploy.config import ProjectPaths
from local_llm_deploy.gateway.app import GatewayContext, create_server
from local_llm_deploy.gateway.app_registry import load_mounted_apps
from local_llm_deploy.gateway.git_admin import register_projects
from local_llm_deploy.git_service.config import ConfigStore
from local_llm_deploy.git_service.server import make_server
from local_llm_deploy.git_agent.client import Agent, pair


class ProjectGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.paths = ProjectPaths(self.root)
        (self.root / '.api-key').write_text('test-git-admin')
        (self.root / 'static/projects-assets').mkdir(parents=True)
        (self.root / 'static/projects.html').write_text('<html>Projects</html>')
        (self.root / 'static/projects-assets/projects-test.js').write_text('/* test */')
        (self.root / 'static/projects-manifest.json').write_text(json.dumps({'files': [
            {'path': 'projects.html'}, {'path': 'projects-assets/projects-test.js'}]}))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        store = ConfigStore(self.paths)
        config = store.load()
        config['listen']['port'] = port
        config['app']['upstream'] = f'http://127.0.0.1:{port}'
        store.save(config)
        register_projects(self.paths)
        self.service = make_server(self.paths)
        threading.Thread(target=self.service.serve_forever, daemon=True).start()
        context = GatewayContext(self.paths, specs={}, apps=load_mounted_apps(self.paths.registry),
                                 agent_monitor=SimpleNamespace(start=lambda: None))
        self.gateway = create_server(context, port=0)
        threading.Thread(target=self.gateway.serve_forever, daemon=True).start()
        self.origin = f'http://127.0.0.1:{self.gateway.server_port}'
        self.cookie = None

    def tearDown(self):
        for server in (self.gateway, self.service):
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def request(self, path, method='GET', body=None, headers=None):
        incoming = {'Origin': self.origin, 'Content-Type': 'application/json', 'X-Gateway-App-Request': '1'}
        if self.cookie:
            incoming['Cookie'] = self.cookie
        incoming.update(headers or {})
        connection = http.client.HTTPConnection('127.0.0.1', self.gateway.server_port, timeout=10)
        connection.request(method, path, json.dumps(body) if body is not None else None, incoming)
        response = connection.getresponse()
        raw = response.read()
        result = response.status, dict(response.getheaders()), raw
        connection.close()
        return result

    def api(self, path, method='GET', body=None):
        status, _, raw = self.request('/projects/api/v1/' + path, method, body)
        self.assertEqual(status, 200, raw)
        return json.loads(raw)['data']

    def login(self):
        status, headers, _ = self.request('/projects/api/v1/gateway-session', 'POST',
                                          headers={'Authorization': 'Bearer test-git-admin'})
        self.assertEqual(status, 200)
        self.cookie = headers['Set-Cookie'].split(';')[0]

    def test_explicit_login_assets_scope_and_offline_admin(self):
        self.assertEqual(self.request('/projects/')[0], 200)
        self.assertEqual(self.request('/projects/projects-assets/projects-test.js')[0], 200)
        self.assertEqual(self.request('/projects/api/v1/gateway-session', 'POST')[0], 401)
        self.assertEqual(self.request('/projects/api/v1/state')[0], 401)
        self.login()
        project = self.api('projects', 'POST', {'name': 'Project through gateway'})
        self.assertEqual(self.api('state')['projects'][0]['id'], project['id'])
        self.assertEqual(self.request('/git-admin-api/v1/status')[0], 401)
        self.assertEqual(self.request('/git-admin-api/v1/status', headers={
            'Authorization': 'Bearer test-git-admin'})[0], 200)
        self.assertEqual(self.request('/projects/api/v1/state', headers={'Origin': 'https://invalid.example'})[0], 403)
        self.assertEqual(self.request('/git-agent-api/v1/claim', 'POST', {})[0], 401)
        self.assertEqual(self.request('/git-agent-api/v1/shell', 'POST', {})[0], 404)

    def test_two_agents_register_preview_commit_and_revoke(self):
        self.login()
        project = self.api('projects', 'POST', {'name': 'Two devices'})
        repository = self.api('repositories', 'POST', {'project_id': project['id'], 'name': 'Example',
                                                      'remote_url': 'https://example.invalid/repo.git'})
        agents, workspaces = [], []
        for index in (1, 2):
            root = self.root / f'device-{index}'
            root.mkdir()
            checkout = root / 'repo'
            subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
            subprocess.run(['git', '-C', str(checkout), 'config', 'user.name', 'Test'], check=True)
            subprocess.run(['git', '-C', str(checkout), 'config', 'user.email', 'test@example.invalid'], check=True)
            pairing = self.api('pairings', 'POST', {})
            home = self.root / f'agent-{index}'
            device = pair(home, self.origin, pairing['code'], f'Device {index}', [str(root)])
            agent = Agent(home)
            registration = self.api('workspaces', 'POST', {'repository_id': repository['id'],
                                    'device_id': device['device_id'], 'path': str(checkout)})
            agent.run(once=True)
            workspace = self.api('state')['workspaces']
            workspace = next(row for row in workspace if row['id'] == registration['workspace']['id'])
            self.assertEqual(workspace['status'], 'ready')
            agents.append(agent)
            workspaces.append(workspace)
        first = workspaces[0]
        (Path(first['path']) / 'hello.txt').write_text('hello\n')
        def job(operation, parameters, expected=None, key=None):
            return self.api('jobs', 'POST', {'operation': operation, 'workspace_id': first['id'],
                            'parameters': parameters, 'expected_state': expected or {},
                            'idempotency_key': key or operation})
        preview = job('preview', {'paths': ['hello.txt']})
        agents[0].run(once=True)
        result = self.api('jobs/' + preview['id'])
        self.assertEqual(result['status'], 'succeeded', result)
        expected = result['result']['expected_state']
        commit = job('commit', {'paths': ['hello.txt'], 'message': 'First commit'}, expected)
        self.assertEqual(job('commit', {'paths': ['hello.txt'], 'message': 'First commit'}, expected)['id'], commit['id'])
        agents[0].run(once=True)
        committed = self.api('jobs/' + commit['id'])
        self.assertEqual(committed['status'], 'succeeded', committed)
        self.assertEqual(subprocess.check_output(['git', '-C', first['path'], 'rev-list', '--count', 'HEAD'], text=True).strip(), '1')
        second_device = workspaces[1]['device_id']
        self.api('devices/' + second_device, 'DELETE')
        with self.assertRaisesRegex(ValueError, '401'):
            agents[1].run(once=True)
