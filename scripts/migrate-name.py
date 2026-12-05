#!/usr/bin/env python3
"""Plan and apply the file portion of a stopped JS Mesh deployment migration.

Never moves directories, edits databases/secrets, or stops/starts services.
Plans contain paths and hashes only; source data stays in private backups.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile

OLD_LABEL = 'com.local-llm-deploy.'
NEW_LABEL = 'com.js-mesh.'
CONFIG_FILES = ('models.json', 'engines.json', 'data/gateway-apps.json', 'data/git-service/config.json')
PATH_FIELDS = frozenset(('root', 'roots', 'home', 'cwd', 'path', 'directory', 'binary', 'work_path', 'git_common_dir',
                        'key_file', 'api_key_file', 'api_token_file', 'token_file',
                        'internal_key_file', 'webhook_key_file', 'model_path', 'model_dir',
                        'cpp_dir', 'python', 'log_path', 'pid_path', 'chat_template_file',
                        'mmproj', 'working_directory'))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def absolute(value):
    # Do not resolve symlinks: the old compatibility link may already exist.
    return Path(os.path.abspath(os.path.expanduser(str(value))))


class Migration:
    def __init__(self, old_root, new_root, home):
        self.old_root, self.new_root, self.home = map(absolute, (old_root, new_root, home))
        if self.old_root == self.new_root:
            raise ValueError('Old and new roots must differ')
        self.mapping = sorted(((str(self.old_root), str(self.new_root)),
                               (str(self.home / '.local-llm'), str(self.home / '.js-mesh')),
                               (str(self.home / '.local/share/local-llm-deploy'),
                                str(self.home / '.local/share/js-mesh'))), key=lambda row: -len(row[0]))

    def path(self, value):
        if not isinstance(value, str):
            return value
        for old, new in self.mapping:
            if value == old or value.startswith(old + '/'):
                return new + value[len(old):]
        return value

    @staticmethod
    def module(value):
        if value == 'local_llm_deploy' or value.startswith('local_llm_deploy.'):
            return 'js_mesh' + value[len('local_llm_deploy'):]
        return value

    @staticmethod
    def label(value):
        return NEW_LABEL + value[len(OLD_LABEL):] if value and value.startswith(OLD_LABEL) else value

    def argv(self, values):
        result = []
        opaque = False
        for value in values:
            if not isinstance(value, str):
                raise ValueError('Program arguments must be strings')
            if opaque:
                result.append(value)
                opaque = False
            else:
                result.append(self.module(self.path(value)))
                opaque = value in ('--api-key', '--token', '--password', '--secret', '--code')
        return result

    def env(self, env):
        result = {}
        for key, value in env.items():
            name = 'JS_MESH_' + key[len('LOCAL_LLM_'):] if key.startswith('LOCAL_LLM_') else key
            if name in result or (name != key and name in env):
                raise ValueError('Both legacy and new environment keys exist: ' + name)
            if key in ('LOCAL_LLM_SERVICE_SPEC', 'JS_MESH_SERVICE_SPEC'):
                value = json.dumps(self.spec(json.loads(value)), separators=(',', ':'))
            elif key in ('PYTHONPATH', 'PATH'):
                value = ':'.join(self.path(part) for part in value.split(':'))
            elif key.endswith(('_ROOT', '_MODEL_DIR', '_API_KEY_FILE')) or key in (
                    'GITEA_WORK_DIR', 'DS4_LOCK_FILE', 'LOCAL_LLM_PYTHON', 'JS_MESH_PYTHON'):
                value = self.path(value)
            # Every other environment value is opaque, including tokens and keys.
            result[name] = value
        return result

    def spec(self, spec):
        result = copy.deepcopy(spec)
        for key in ('cwd', 'log_path', 'pid_path', 'model_path', 'api_key_file'):
            if key in result:
                result[key] = self.path(result[key])
        for key in ('label', 'supervisor_label'):
            if key in result:
                result[key] = self.label(result[key])
        if 'argv' in result:
            result['argv'] = self.argv(result['argv'])
        if 'env' in result:
            result['env'] = self.env(result['env'])
        return result

    def plist(self, data):
        result = copy.deepcopy(data)
        label = result.get('Label', '')
        if not label.startswith((OLD_LABEL, NEW_LABEL)):
            raise ValueError('LaunchAgent is outside the project namespace')
        result['Label'] = self.label(label)
        for key in ('WorkingDirectory', 'StandardOutPath', 'StandardErrorPath', 'Program'):
            if key in result:
                result[key] = self.path(result[key])
        if 'ProgramArguments' in result:
            result['ProgramArguments'] = self.argv(result['ProgramArguments'])
        if 'EnvironmentVariables' in result:
            result['EnvironmentVariables'] = self.env(result['EnvironmentVariables'])
        if label.startswith((OLD_LABEL + 'git-agent.', NEW_LABEL + 'git-agent.')):
            args = result.get('ProgramArguments', [])
            if '--home' not in args or args.index('--home') + 1 >= len(args):
                raise ValueError('Agent home must be explicit before renaming its label')
            home = args[args.index('--home') + 1]
            if not Path(home).is_absolute():
                raise ValueError('Agent home must be absolute')
            result['Label'] = NEW_LABEL + 'git-agent.' + digest(home.encode())[:12]
        return result

    def config(self, value, field=None):
        if isinstance(value, dict):
            return {key: self.config(item, key) for key, item in value.items()}
        if isinstance(value, list):
            return [self.config(item, field) for item in value]
        return self.path(value) if field in PATH_FIELDS else value

    def render(self, path):
        data = path.read_bytes()
        if path.suffix == '.plist':
            result = self.plist(plistlib.loads(data))
            target = path.with_name(result['Label'] + '.plist')
            output = plistlib.dumps(result)
        else:
            target = path
            output = (json.dumps(self.config(json.loads(data)), ensure_ascii=False, indent=2) + '\n').encode()
        return target, output

    def plan(self):
        entries = []
        paths = sorted((self.home / 'Library/LaunchAgents').glob(OLD_LABEL + '*.plist'))
        paths += [self.old_root / name for name in CONFIG_FILES if (self.old_root / name).is_file()]
        for source in paths:
            if source.is_symlink():
                raise ValueError('Refusing symlink input: ' + str(source))
            target, output = self.render(source)
            before = source.read_bytes()
            if before == output:
                continue
            if target != source and target.exists():
                raise ValueError('Destination exists: ' + str(target))
            label = plistlib.loads(before)['Label'] if source.suffix == '.plist' else None
            entries.append({'source': str(source), 'target': str(target), 'sha256': digest(before),
                            'output_sha256': digest(output), 'label': label})
        return {'version': 1, 'old_root': str(self.old_root), 'new_root': str(self.new_root),
                'home': str(self.home), 'files': entries,
                'directory_moves': [{'source': old, 'target': new} for old, new in self.mapping],
                'manual_review': ['Gitea app.ini path fields and generated repository hooks',
                                  'Python environments and console-script shebangs',
                                  'Agent workspace path records and live service PID records',
                                  'External app configs, SSH host aliases, Git remotes and launchers']}


def write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def loaded(label):
    if sys.platform != 'darwin':
        raise ValueError('LaunchAgent apply requires macOS')
    return subprocess.run(['launchctl', 'print', f'gui/{os.getuid()}/{label}'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0


def apply_plan(plan, backup, is_loaded=loaded):
    if plan.get('version') != 1:
        raise ValueError('Unsupported plan version')
    migration = Migration(plan['old_root'], plan['new_root'], plan['home'])
    if migration.plan() != plan:
        raise ValueError('Inputs or plan changed; regenerate and review the plan')
    for entry in plan['files']:
        if entry['label'] and (is_loaded(entry['label']) or is_loaded(Path(entry['target']).stem)):
            raise ValueError('Unload both old and new LaunchAgents before applying: ' + entry['label'])
    backup = absolute(backup)
    backup.mkdir(parents=True, mode=0o700, exist_ok=False)
    write_private(backup / 'plan.json', (json.dumps(plan, indent=2) + '\n').encode())
    prepared = []
    for index, entry in enumerate(plan['files']):
        source = Path(entry['source'])
        data = source.read_bytes()
        if digest(data) != entry['sha256']:
            raise ValueError('Input changed during backup: ' + str(source))
        target, output = migration.render(source)
        write_private(backup / f'{index:04d}.original', data)
        prepared.append((source, target, output))
    for source, target, output in prepared:
        if target != source and target.exists():
            raise ValueError('Destination appeared during apply: ' + str(target))
        write_private(target, output)
        if target != source:
            source.unlink()
    return {'applied': len(prepared), 'backup': str(backup), 'services_started': False, 'directories_moved': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--old-root')
    parser.add_argument('--new-root')
    parser.add_argument('--home', default=str(Path.home()))
    parser.add_argument('--plan', help='Write a private JSON plan; default is dry-run summary')
    parser.add_argument('--apply', metavar='PLAN', help='Apply the exact reviewed plan after unloading services')
    parser.add_argument('--backup', help='New private backup directory, required with --apply')
    args = parser.parse_args()
    try:
        if args.apply:
            if not args.backup:
                parser.error('--apply requires --backup')
            result = apply_plan(json.loads(Path(args.apply).read_text()), args.backup)
        else:
            if not args.old_root or not args.new_root:
                parser.error('--old-root and --new-root are required for planning')
            result = Migration(args.old_root, args.new_root, args.home).plan()
            if args.plan:
                output = absolute(args.plan)
                if output.exists():
                    raise ValueError('Plan destination already exists')
                write_private(output, (json.dumps(result, indent=2) + '\n').encode())
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, KeyError, plistlib.InvalidFileException) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
