"""Versioned configuration for project services, separate from model registration."""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
from urllib.parse import urlsplit

from ..storage import atomic_json, file_lock


class GitConfigError(ValueError):
    pass


def root_path(paths=None):
    selected = paths if isinstance(paths, (str, Path)) else getattr(paths, 'root', None)
    return Path(selected or Path.cwd()).expanduser().resolve()


def default_config(paths=None):
    root = root_path(paths)
    home = root / 'data/git-service'
    return {'schema_version': 1, 'revision': 0,
            'listen': {'host': '127.0.0.1', 'port': 8900},
            'gitea': {'management': 'managed', 'binary': str(root / 'tools/gitea'),
                      'work_path': str(root / 'data/gitea'), 'http_host': '127.0.0.1', 'http_port': 3001,
                      'ssh_host': '127.0.0.1', 'ssh_port': 2222,
                      'public_url': 'http://127.0.0.1:3001',
                      'api_token_file': str(home / 'secrets/gitea.token'), 'version': '', 'sha256': ''},
            'app': {'key': 'git-projects', 'prefix': '/projects', 'upstream': 'http://127.0.0.1:8900',
                    'key_file': str(home / 'secrets/app.key')},
            'internal_key_file': str(home / 'secrets/internal.key'),
            'webhook_key_file': str(home / 'secrets/webhook.key'),
            'lease_seconds': 90, 'offline_seconds': 90}


def http_url(value, field='URL'):
    if not isinstance(value, str):
        raise GitConfigError(field + ' 必须是 HTTP(S) 地址')
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
                or parsed.fragment or parsed.query or any(c.isspace() for c in value) or '\\' in value):
            raise ValueError()
        parsed.port
    except ValueError:
        raise GitConfigError(field + ' 必须是不含凭据、查询和片段的 HTTP(S) 地址') from None
    return value.rstrip('/')


def validate_config(raw, paths=None):
    defaults = default_config(paths)
    if not isinstance(raw, dict) or set(raw) - set(defaults):
        raise GitConfigError('Git 配置包含未知字段')
    result = copy.deepcopy(defaults)
    for key, value in raw.items():
        if isinstance(defaults[key], dict):
            if not isinstance(value, dict) or set(value) - set(defaults[key]):
                raise GitConfigError(key + ' 包含未知字段')
            result[key].update(copy.deepcopy(value))
        else:
            result[key] = value
    if result['schema_version'] != 1 or type(result['revision']) is not int or result['revision'] < 0:
        raise GitConfigError('Git 配置版本无效')
    if result['listen']['host'] not in ('127.0.0.1', '::1'):
        raise GitConfigError('项目服务须监听 loopback 地址')
    for parent, field in (('listen', 'port'), ('gitea', 'http_port'), ('gitea', 'ssh_port')):
        value = result[parent][field]
        if type(value) is not int or not 1 <= value <= 65535:
            raise GitConfigError(parent + '.' + field + ' 必须为有效端口')
    if result['gitea']['management'] not in ('managed', 'external'):
        raise GitConfigError('gitea.management 必须为 managed 或 external')
    for name in ('http_host', 'ssh_host'):
        value = result['gitea'][name]
        if not isinstance(value, str) or not value or any(c.isspace() for c in value):
            raise GitConfigError('gitea.' + name + ' 无效')
    for key in ('lease_seconds', 'offline_seconds'):
        if type(result[key]) is not int or not 5 <= result[key] <= 3600:
            raise GitConfigError(key + ' 必须为 5–3600 秒')
    result['gitea']['public_url'] = http_url(result['gitea']['public_url'])
    host = result['listen']['host']
    authority = '[' + host + ']' if ':' in host else host
    result['app']['upstream'] = 'http://' + authority + ':' + str(result['listen']['port'])
    if result['app']['key'] != 'git-projects' or result['app']['prefix'] != '/projects':
        raise GitConfigError('项目应用固定使用 git-projects 和 /projects')
    root = root_path(paths)
    for mapping, field in ((result['gitea'], 'binary'), (result['gitea'], 'work_path'),
                           (result['gitea'], 'api_token_file'), (result['app'], 'key_file'),
                           (result, 'internal_key_file'), (result, 'webhook_key_file')):
        value = mapping[field]
        if not isinstance(value, str) or not value or '\x00' in value or '\n' in value:
            raise GitConfigError(field + ' 必须为有效路径')
        path = Path(value).expanduser()
        mapping[field] = str((path if path.is_absolute() else root / path).resolve())
    for key in ('version', 'sha256'):
        if not isinstance(result['gitea'][key], str):
            raise GitConfigError('gitea.' + key + ' 必须为字符串')
    return result


class ConfigStore:
    def __init__(self, paths):
        self.paths = paths
        self.home = root_path(paths) / 'data/git-service'
        self.path = self.home / 'config.json'

    def load(self):
        try:
            raw = json.loads(self.path.read_text())
        except FileNotFoundError:
            return default_config(self.paths)
        except (ValueError, UnicodeError):
            raise GitConfigError('Git 配置不是有效 JSON') from None
        return validate_config(raw, self.paths)

    def save(self, raw, expected_revision=None):
        candidate = validate_config(raw, self.paths)
        with file_lock(self.path.with_suffix('.lock')):
            current = self.load()
            expected = candidate['revision'] if expected_revision is None else expected_revision
            if type(expected) is not int or expected != current['revision']:
                raise GitConfigError('Git 配置已更新，请重新加载')
            candidate['revision'] = current['revision'] + 1
            atomic_json(self.path, candidate)
        return candidate


def _secret(path, content=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise GitConfigError('密钥文件不能是符号链接')
    if content is None:
        try:
            return path.read_bytes().strip()
        except FileNotFoundError:
            content = secrets.token_urlsafe(32).encode()
    temporary = path.with_name(path.name + '.' + secrets.token_hex(6))
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(content)
    os.replace(temporary, path)
    return content


def ensure_secrets(paths):
    config = ConfigStore(paths).load()
    internal = _secret(config['internal_key_file'])
    _secret(config['webhook_key_file'])
    root_key_path = root_path(paths) / '.api-key'
    if root_key_path.is_file():
        key = root_key_path.read_text().splitlines()[0].strip() if root_key_path.stat().st_size else ''
        if key:
            app = config['app']
            binding = 'js-eyes-mounted-app-v1\n' + app['key'] + '\n' + app['prefix'] + '\n' + app['upstream'].rstrip('/')
            derived = hmac.new(key.encode(), binding.encode(), hashlib.sha256).digest()
            _secret(app['key_file'], derived)
    return {'internal_key_file': config['internal_key_file'], 'app_key_file': config['app']['key_file'],
            'internal_key': internal.decode()}
