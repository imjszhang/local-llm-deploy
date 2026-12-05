"""Device Agent commands, including its independent macOS LaunchAgent."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import sys

from .client import Agent, AgentError, pair


def _label(home):
    return 'com.local-llm-deploy.git-agent.' + hashlib.sha256(str(home).encode()).hexdigest()[:12]


def daemon(home, operation):
    if sys.platform != 'darwin':
        raise AgentError('自动服务安装目前支持 macOS；其他平台可使用 run 前台运行')
    label = _label(home)
    target = f'gui/{os.getuid()}/{label}'
    plist_path = Path.home() / 'Library' / 'LaunchAgents' / (label + '.plist')
    if operation == 'uninstall':
        if plist_path.exists():
            current = plistlib.loads(plist_path.read_bytes())
            if current.get('Label') != label or str(home) not in current.get('ProgramArguments', []):
                raise AgentError('LaunchAgent 配置归属无法确认')
            subprocess.run(['launchctl', 'bootout', target], capture_output=True)
            plist_path.unlink()
        return {'status': 'uninstalled', 'label': label}
    if not (home / 'config.json').is_file():
        raise AgentError('请先完成设备配对')
    loaded = subprocess.run(['launchctl', 'print', target], capture_output=True).returncode == 0
    if loaded:
        return {'status': 'running', 'label': label}
    payload = {'Label': label, 'ProgramArguments': [sys.executable, '-m', 'local_llm_deploy.git_agent',
               '--home', str(home), 'run'], 'RunAtLoad': True, 'KeepAlive': {'SuccessfulExit': False},
               'ThrottleInterval': 10, 'WorkingDirectory': str(home),
               'EnvironmentVariables': {'PYTHONPATH': str(Path(__file__).resolve().parents[2])},
               'StandardOutPath': str(home / 'agent.log'), 'StandardErrorPath': str(home / 'agent.log')}
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = plist_path.with_suffix('.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'wb') as handle:
        plistlib.dump(payload, handle)
    temporary.replace(plist_path)
    result = subprocess.run(['launchctl', 'bootstrap', f'gui/{os.getuid()}', str(plist_path)],
                            capture_output=True, text=True)
    if result.returncode:
        raise AgentError('无法载入 Agent LaunchAgent，请检查 agent.log 与 launchctl 状态')
    return {'status': 'installed', 'label': label, 'log': str(home / 'agent.log')}


def main(argv=None):
    parser = argparse.ArgumentParser(prog='local-llm git-agent', description='Git 工作区设备执行器')
    parser.add_argument('--home', default=str(Path.home() / '.local-llm/git-agent'))
    commands = parser.add_subparsers(dest='command', required=True)
    pairing = commands.add_parser('pair')
    pairing.add_argument('--url', required=True)
    pairing.add_argument('--code', required=True)
    pairing.add_argument('--name', required=True)
    pairing.add_argument('--root', action='append', required=True)
    running = commands.add_parser('run')
    running.add_argument('--once', action='store_true')
    commands.add_parser('status')
    recovery = commands.add_parser('reconcile')
    recovery.add_argument('--job')
    background = commands.add_parser('daemon')
    background.add_argument('operation', choices=('install', 'uninstall'))
    args = parser.parse_args(argv)
    home = Path(args.home).expanduser().resolve()
    try:
        if args.command == 'pair':
            result = pair(home, args.url, args.code, args.name, args.root)
        elif args.command == 'run':
            agent = Agent(home)
            for signum in (signal.SIGTERM, signal.SIGINT):
                signal.signal(signum, lambda *_: agent.stop_event.set())
            agent.run(once=args.once)
            return 0
        elif args.command == 'daemon':
            result = daemon(home, args.operation)
        elif args.command == 'reconcile':
            agent = Agent(home)
            with agent.journal.instance():
                result = agent.reconcile_uncertain(args.job)
                agent._publish_pending()
        else:
            config_path = home / 'config.json'
            result = {'configured': config_path.is_file(), 'home': str(home), 'running': False}
            if config_path.is_file():
                config = json.loads(config_path.read_text())
                result.update(device_id=config['device_id'], name=config['name'], url=config['url'])
            lock_path = home / 'agent.lock'
            if lock_path.exists():
                import fcntl
                with lock_path.open('r') as handle:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fcntl.flock(handle, fcntl.LOCK_UN)
                    except BlockingIOError:
                        result['running'] = True
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (AgentError, OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
