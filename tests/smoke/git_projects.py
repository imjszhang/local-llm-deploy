"""Real Gitea + gateway + two independent Agent homes, using private test repos."""
from __future__ import annotations

import argparse
import http.client
import json
import os
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
from unittest.mock import patch

from tests.smoke.git_hosting import hosting_fixture, free_port, git
from local_llm_deploy.gateway.app import GatewayContext, create_server
from local_llm_deploy.gateway.app_registry import load_mounted_apps
from local_llm_deploy.gateway.git_admin import register_projects
from local_llm_deploy.git_service.config import ConfigStore
from local_llm_deploy.git_service.server import make_server
from local_llm_deploy.git_agent.client import Agent, AgentError, pair


def validate(binary):
    with hosting_fixture(binary) as fixture:
        root, paths = fixture['root'], fixture['paths']
        config_store = ConfigStore(paths)
        config = config_store.load()
        config['listen']['port'] = free_port()
        config['app']['upstream'] = 'http://127.0.0.1:' + str(config['listen']['port'])
        config_store.save(config)
        source_static = Path(__file__).resolve().parents[2] / 'static'
        shutil.copytree(source_static, root / 'static')
        register_projects(paths)
        service = make_server(paths)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        context = GatewayContext(paths, specs={}, apps=load_mounted_apps(paths.registry),
                                 agent_monitor=SimpleNamespace(start=lambda: None))
        gateway = create_server(context, port=0)
        threading.Thread(target=gateway.serve_forever, daemon=True).start()
        origin = f'http://127.0.0.1:{gateway.server_port}'
        cookie = None

        def api(path, payload=None, method=None):
            nonlocal cookie
            headers = {'Origin': origin, 'Content-Type': 'application/json', 'X-Gateway-App-Request': '1'}
            if cookie:
                headers['Cookie'] = cookie
            if path == 'gateway-session':
                headers['Authorization'] = 'Bearer ' + paths.api_key.read_text().strip()
            connection = http.client.HTTPConnection('127.0.0.1', gateway.server_port, timeout=30)
            connection.request(method or ('POST' if payload is not None else 'GET'), '/projects/api/v1/' + path,
                               json.dumps(payload) if payload is not None else None, headers)
            response = connection.getresponse()
            data = json.loads(response.read())
            if response.status != 200:
                raise AssertionError((response.status, data))
            if response.getheader('Set-Cookie'):
                cookie = response.getheader('Set-Cookie').split(';')[0]
            connection.close()
            return data.get('data', data)

        sequence = 0
        def execute(agent, operation, workspace=None, parameters=None, expected=None, repository=None):
            nonlocal sequence
            sequence += 1
            payload = {'operation': operation, 'parameters': parameters or {},
                       'expected_state': expected or {}, 'idempotency_key': f'smoke-{sequence}',
                       'device_id': agent.config['device_id']}
            if workspace:
                payload['workspace_id'] = workspace['id']
            if repository:
                payload['repository_id'] = repository['id']
            submitted = api('jobs', payload)
            agent.run(once=True)
            result = api('jobs/' + submitted['id'])
            assert result['status'] == 'succeeded', result
            return result

        try:
            with patch.dict(os.environ, {'GIT_SSH_COMMAND': fixture['ssh_env']['GIT_SSH_COMMAND']}):
                api('gateway-session', method='POST')
                project = api('projects', {'name': 'Two Agent integration'})
                repository = api('repositories', {'project_id': project['id'], 'name': 'projects-smoke', 'create_hosted': True})
                agents = []
                for number in (1, 2):
                    directory = root / f'device-{number}'
                    directory.mkdir()
                    pairing = api('pairings', {})
                    home = root / f'agent-{number}'
                    pair(home, origin, pairing['code'], f'Agent {number}', [str(directory)])
                    agents.append(Agent(home))
                a, b = agents
                cloned = execute(a, 'clone', parameters={'path': str(root / 'device-1/main')}, repository=repository)
                first = cloned['result']['workspace']
                git(['config', 'user.name', 'Smoke'], cwd=first['path'])
                git(['config', 'user.email', 'smoke@example.invalid'], cwd=first['path'])
                (Path(first['path']) / 'note.txt').write_text('initial\n')
                preview = execute(a, 'preview', first, {'paths': ['note.txt']})
                committed = execute(a, 'commit', first, {'paths': ['note.txt'], 'message': 'Initial'}, preview['result']['expected_state'])
                snapshot = committed['result']['snapshot']
                branch = snapshot['branch']
                execute(a, 'push', first, {'remote': 'origin', 'local_ref': 'HEAD', 'remote_ref': 'refs/heads/' + branch}, {'head': snapshot['head']})
                second = execute(b, 'clone', parameters={'path': str(root / 'device-2/main')}, repository=repository)['result']['workspace']
                worktree = execute(a, 'worktree', first, {'path': str(root / 'device-1/feature'), 'name': 'feature', 'base': snapshot['head']}, {'head': snapshot['head']})
                assert worktree['result']['workspace']['git_common_dir'] == first['git_common_dir']
                (Path(first['path']) / 'note.txt').write_text('updated on A\n')
                preview = execute(a, 'preview', first, {'paths': ['note.txt']})
                committed = execute(a, 'commit', first, {'paths': ['note.txt'], 'message': 'Update'}, preview['result']['expected_state'])
                updated_head = committed['result']['snapshot']['head']
                sequence += 1
                push = api('jobs', {'operation': 'push', 'workspace_id': first['id'],
                                   'parameters': {'remote': 'origin', 'local_ref': 'HEAD', 'remote_ref': 'refs/heads/' + branch},
                                   'expected_state': {'head': updated_head}, 'idempotency_key': f'smoke-{sequence}'})
                original_post = a.client.post
                def lose_receipt(route, payload=None):
                    if route == 'complete':
                        raise AgentError('simulated lost push receipt')
                    return original_post(route, payload)
                with patch.object(a.client, 'post', side_effect=lose_receipt):
                    try:
                        a.run(once=True)
                    except AgentError:
                        pass
                    else:
                        raise AssertionError('Lost receipt simulation did not run')
                assert api('jobs/' + push['id'])['status'] == 'running'
                a = Agent(a.home)
                a.run(once=True)
                assert api('jobs/' + push['id'])['status'] == 'succeeded'
                b_snapshot = execute(b, 'status', second)['result']['snapshot']
                updated = execute(b, 'ff_update', second, {'remote': 'origin'}, {'head': b_snapshot['head']})
                assert updated['result']['snapshot']['head'] == updated_head
                assert (Path(second['path']) / 'note.txt').read_text() == 'updated on A\n'
                assert git(['rev-list', '--count', 'HEAD'], cwd=first['path']).stdout.strip() == '2'
                # Persisted catalogue and device credentials survive a full service restart.
                service.shutdown()
                service.server_close()
                service = make_server(paths)
                threading.Thread(target=service.serve_forever, daemon=True).start()
                restored = api('state')
                assert len(restored['workspaces']) == 3
                assert len(restored['devices']) == 2
                api('devices/' + b.config['device_id'], method='DELETE')
                try:
                    b.run(once=True)
                except AgentError as error:
                    assert '401' in str(error)
                else:
                    raise AssertionError('Revoked Agent reconnected')
                result = {'gitea_version': config['gitea']['version'], 'gateway_signed_session': True,
                          'two_independent_agents': True, 'clone_commit_push': True, 'shared_worktree': True,
                          'lost_push_receipt_recovered': True, 'second_agent_fast_forward': True,
                          'service_restart': True, 'revocation': True, 'jobs': len(restored['jobs'])}
        finally:
            gateway.shutdown()
            gateway.server_close()
            service.shutdown()
            service.server_close()
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    result = validate(args.binary)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
