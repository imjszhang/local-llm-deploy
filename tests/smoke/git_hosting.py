"""Explicit real Gitea/SSH validation, isolated from the deployed services.

Run: python -m tests.smoke.git_hosting --binary /path/to/verified/gitea
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import subprocess
import tempfile
import urllib.error
import urllib.request

from local_llm_deploy.config import ProjectPaths
from local_llm_deploy.git_service.config import ConfigStore
from local_llm_deploy.git_service.gitea_controller import GiteaController
from local_llm_deploy.git_service.install import install, upgrade, digest_file, _gitea_command


def free_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def git(args, *, cwd=None, env=None, check=True):
    result = subprocess.run(['git', *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
    if check and result.returncode:
        raise AssertionError(f'Git command failed: {result.stderr[-1500:]}')
    return result


@contextmanager
def hosting_fixture(binary, root=None):
    temporary = tempfile.TemporaryDirectory(prefix='git-hosting-smoke-') if root is None else None
    root = Path(root or temporary.name).resolve()
    root.mkdir(parents=True, exist_ok=True)
    paths = ProjectPaths(root)
    if not paths.api_key.exists():
        paths.api_key.write_text(secrets.token_urlsafe(32))
        paths.api_key.chmod(0o600)
    http_port, ssh_port = free_port(), free_port()
    while ssh_port == http_port:
        ssh_port = free_port()
    service_port = free_port()
    while service_port in (http_port, ssh_port):
        service_port = free_port()
    store = ConfigStore(paths)
    initial = store.load()
    initial['listen']['port'] = service_port
    initial['app']['upstream'] = 'http://127.0.0.1:' + str(service_port)
    store.save(initial)
    report = install(paths, binary=binary, http_port=http_port, ssh_port=ssh_port, register=False)
    # Re-running the same installer must reuse this instance and its credentials.
    token_before = Path(ConfigStore(paths).load()['gitea']['api_token_file']).read_text()
    install(paths, binary=binary, register=False)
    assert Path(ConfigStore(paths).load()['gitea']['api_token_file']).read_text() == token_before
    config = ConfigStore(paths).load()
    controller = GiteaController(paths)
    controller.start(argparse.Namespace(management='process', timeout=60))
    try:
        token_output = _gitea_command(config, 'admin', 'user', 'generate-access-token', '--username', 'git-admin',
                                      '--token-name', 'smoke-' + secrets.token_hex(4), '--raw',
                                      '--scopes', 'write:repository,write:user,write:issue')
        token = next(line.strip() for line in reversed(token_output.splitlines())
                     if re.fullmatch(r'[a-fA-F0-9]{40,128}', line.strip()))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def api(path, payload=None, method=None, auth=True):
            data = json.dumps(payload).encode() if payload is not None else None
            headers = {'Content-Type': 'application/json'}
            if auth:
                headers['Authorization'] = 'token ' + token
            request = urllib.request.Request(config['gitea']['public_url'] + '/api/v1' + path,
                                             data=data, headers=headers, method=method)
            with opener.open(request, timeout=15) as response:
                body = response.read()
                return json.loads(body) if body else None

        from local_llm_deploy.git_service.hosting import GiteaClient
        hosted = GiteaClient(config).create_repository({'project_id': 'smoke-project', 'name': 'client-smoke'})
        assert hosted['name'] == 'client-smoke'
        ssh_key = root / 'smoke-identity'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(ssh_key)],
                       check=True, capture_output=True, timeout=10)
        api('/user/keys', {'title': 'smoke-key', 'key': ssh_key.with_suffix('.pub').read_text()})
        ssh_command = ['ssh', '-i', str(ssh_key), '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
                       '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new',
                       '-o', 'UserKnownHostsFile=' + str(root / 'known_hosts')]
        ssh_env = {**os.environ, 'GIT_SSH_COMMAND': shlex.join(ssh_command), 'GIT_TERMINAL_PROMPT': '0'}
        yield {'root': root, 'paths': paths, 'config': config, 'controller': controller, 'api': api,
               'ssh_env': ssh_env, 'ssh_key': ssh_key, 'installation': report}
    finally:
        controller.stop()
        if temporary:
            temporary.cleanup()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix='git-hosting-validation-') as directory:
        directory = Path(directory)
        with hosting_fixture(args.binary, directory / 'source') as fixture:
            root, api, env = fixture['root'], fixture['api'], fixture['ssh_env']
            repo = api('/user/repos', {'name': 'private-smoke', 'private': True, 'auto_init': False})
            checkout = root / 'checkout'
            git(['clone', repo['ssh_url'], str(checkout)], env=env)
            (checkout / 'readme.txt').write_text('private hosting smoke\n')
            git(['add', 'readme.txt'], cwd=checkout, env=env)
            git(['-c', 'user.name=Smoke', '-c', 'user.email=smoke@example.invalid', 'commit', '-m', 'smoke'], cwd=checkout, env=env)
            git(['push', '-u', 'origin', 'HEAD'], cwd=checkout, env=env)
            git(['fetch', 'origin'], cwd=checkout, env=env)
            head = git(['rev-parse', 'HEAD'], cwd=checkout).stdout.strip()
            denied = {**env, 'GIT_SSH_COMMAND': shlex.join(['ssh', '-F', '/dev/null', '-o', 'IdentityFile=none',
                       '-o', 'IdentityAgent=none', '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                       '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile=' + str(root / 'known_hosts')])}
            assert git(['ls-remote', repo['ssh_url']], env=denied, check=False).returncode != 0
            try:
                api('/repos/git-admin/private-smoke', auth=False)
                raise AssertionError('Private repository API accepted anonymous user')
            except urllib.error.HTTPError as error:
                assert error.code in (401, 403, 404)
            fixture['controller'].stop()
            from local_llm_deploy.git_service.backup import create_backup, restore_backup
            backup = create_backup(fixture['paths'], directory / 'backup')
            restored = restore_backup(directory / 'backup', directory / 'restored')
            restored_paths = ProjectPaths(directory / 'restored')
            recovered = GiteaController(restored_paths)
            recovered.start(argparse.Namespace(management='process', timeout=60))
            try:
                remote = git(['ls-remote', repo['ssh_url'], 'HEAD'], env=env).stdout.split()[0]
                assert remote == head
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                        fixture['config']['gitea']['public_url'] + '/api/healthz', timeout=10) as response:
                    assert response.status == 200
            finally:
                recovered.stop()
            # Exercise upgrade orchestration with an equivalent version wrapper around the
            # verified native binary. This is not a cross-release compatibility assertion.
            candidate = root / 'upgrade-candidate'
            candidate.write_text('#!/bin/sh\nexec ' + shlex.quote(str(args.binary.resolve())) + ' "$@"\n')
            candidate.chmod(0o755)
            before = fixture['config']['gitea']
            unchanged = upgrade(fixture['paths'], binary=args.binary, version=before['version'],
                                sha256=before['sha256'], backup=directory / 'unused-backup')
            assert not unchanged['changed'] and not (directory / 'unused-backup').exists()
            upgraded = upgrade(fixture['paths'], binary=candidate, version=before['version'],
                               sha256=digest_file(candidate), backup=directory / 'upgrade-backup')
            assert upgraded['candidate_migration_verified'] and upgraded['services_stopped']
            fixture['controller'].start(argparse.Namespace(management='process', timeout=60))
            assert git(['ls-remote', repo['ssh_url'], 'HEAD'], env=env).stdout.split()[0] == head
            fixture['controller'].stop()
            result = {'gitea_version': fixture['config']['gitea']['version'], 'private_ssh_roundtrip': True,
                      'anonymous_denied': True, 'ssh_key_denied': True, 'repeat_install': True,
                      'backup_restore': True, 'restored_head': head, 'backup_files': backup['files'],
                      'upgrade_orchestration_equivalent_version': True}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
