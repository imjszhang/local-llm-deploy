"""Explicit, reversible import of standalone registries into native gateway apps."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import socket
import tempfile
from urllib.parse import urlsplit
import uuid

from local_llm_deploy.config import ConfigError, load_apps, load_catalog, normalize_app
from local_llm_deploy.storage import atomic_json, file_lock
from .app_registry import (_read_document, _reject_conflicts, load_registered_apps,
                           registration_path, ensure_agents_app, ensure_monitor_app)
from .js_video_devices import JsVideoStore
from .remake_devices import RemakeStore
from .pkm_devices import PkmStore


def _fingerprint(file):
    return hashlib.sha256(file.read_bytes()).hexdigest() if file.exists() else None


def prepare(root, *, js_video_repo=None, remake_repo=None, pkm_repo=None, gateway='http://127.0.0.1:8888'):
    root = Path(root).resolve()
    parsed = urlsplit(gateway)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
        raise ConfigError('gateway 需要统一网关的 HTTP(S) 根地址')
    file = registration_path(root / 'models.json')
    current = _read_document(file) if file.exists() else {}
    items = []
    for protocol, repo, key, prefix, alias in (
        ('js-video', js_video_repo, 'js-video-gateway', '/js-video', 'JS Video · 设备网关'),
        ('video-remake', remake_repo, 'video-remake-gateway', '/remake-gateway', 'Video Remake · 设备网关'),
        ('x-pkm', pkm_repo, 'x-pkm-gateway', '/x-pkm', 'X PKM Research · 设备网关'),
    ):
        if repo is None:
            continue
        repo = Path(repo).expanduser().resolve()
        asset = repo / {'js-video': 'tools/network/web/index.html', 'video-remake': 'web/gateway.html', 'x-pkm': 'working/lib/distributed/network/web/index.html'}[protocol]
        if not asset.is_file():
            raise ConfigError(f'{protocol} 页面资源不存在: {asset}')
        old = current.get(key, {})
        native = old.get('kind') == 'device-gateway'
        home = root / 'data' / 'device-gateways' / protocol
        if native and (old.get('protocol') != protocol or old.get('home') != str(home) or old.get('root') != str(repo)):
            raise ConfigError(f'{key} 已登记不同的原生网关，请先核对配置')
        body = {'type': 'app', 'kind': 'device-gateway', 'protocol': protocol,
                'alias': old.get('alias', alias), 'prefix': old.get('prefix', prefix),
                'home': str(home), 'root': str(repo), 'auth': {'gateway': 'console'}}
        if 'timeout' in old:
            body['timeout'] = old['timeout']
        if protocol == 'video-remake' and 'device_workbenches' in old:
            body['device_workbenches'] = copy.deepcopy(old['device_workbenches'])
        source = repo / {'js-video': '.local/devices', 'video-remake': '.gateway', 'x-pkm': '.local/distributed/devices'}[protocol]
        if protocol == 'video-remake' and (old.get('auth') or {}).get('token_file'):
            source = Path(old['auth']['token_file']).parent
        if protocol == 'video-remake' and not old:
            config_file = repo / 'video-remake.json'
            config = json.loads(config_file.read_text()) if config_file.exists() else {}
            source = repo / config.get('gateway', {}).get('dataDir', '.gateway')
        body = normalize_app(key, body).raw
        items.append({'key': key, 'body': body, 'native': native, 'source': str(source),
                      'legacyUpstream': old.get('upstream'), 'url': gateway.rstrip('/') + body['prefix'] + '/'})
    if not items:
        raise ConfigError('至少指定 --js-video-repo、--remake-repo 或 --pkm-repo')
    return {'root': str(root), 'config': str(file), 'fingerprint': _fingerprint(file), 'items': items}


def summary(plan):
    return {'apps': [{'key': item['key'], 'url': item['url'], 'home': item['body']['home'],
                      'protocol': item['body']['protocol'], 'alreadyNative': item['native']} for item in plan['items']],
            'secondaryListeners': 0}


def _require_stopped(item):
    if item['native'] or item['body']['protocol'] == 'x-pkm':
        return
    source = Path(item['source'])
    name = 'gateway.json' if item['body']['protocol'] == 'js-video' else 'registry.json'
    if not (source / name).exists():
        return
    address = item['legacyUpstream'] or ('http://127.0.0.1:8790' if name == 'gateway.json' else 'http://127.0.0.1:8787')
    parsed = urlsplit(address)
    try:
        connection = socket.create_connection((parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80)), timeout=1)
    except (ConnectionRefusedError, socket.timeout, OSError):
        return
    connection.close()
    raise ConfigError(f"{item['key']} 旧网关仍在监听，请先停止旧网关再迁移")


def install(plan):
    root = Path(plan['root'])
    file = Path(plan['config'])
    for item in plan['items']:
        _require_stopped(item)
    with file_lock(file.with_suffix('.json.lock')):
        if _fingerprint(file) != plan['fingerprint']:
            raise ConfigError('应用登记在准备期间发生变化，请重新运行安装')
        current = _read_document(file) if file.exists() else {}
        registry = root / 'models.json'
        models, proxies = load_catalog(registry) if registry.exists() else ({}, {})
        declared = load_apps(registry) if registry.exists() else {}
        mounted = ensure_agents_app(ensure_monitor_app({**load_registered_apps(file), **declared}))
        for item in plan['items']:
            key = item['key']
            if key in declared:
                raise ConfigError(f'{key} 在 models.json 中已有声明，请先核对配置来源')
            spec = normalize_app(key, item['body'])
            _reject_conflicts(spec, models, proxies, mounted, replacing=key in current)
            mounted[key] = spec
        backup = root / 'data' / 'device-gateway-backups' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8])
        backup.mkdir(parents=True, mode=0o700)
        backup.parent.chmod(0o700)
        atomic_json(backup / 'gateway-apps.json', {'schema_version': 1, 'apps': current})
        imports, stages, moved = [], [], []
        published = False
        try:
            for item in plan['items']:
                body = item['body']
                source, home = Path(item['source']), Path(body['home'])
                if not item['native']:
                    if home.exists() or home.is_symlink():
                        raise ConfigError(f"{item['key']} 目标目录已经存在，请先核对迁移状态")
                    home.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    home.parent.chmod(0o700)
                    stage = Path(tempfile.mkdtemp(prefix='.native-stage-', dir=home.parent))
                    stages.append((stage, home))
                else:
                    stage = home
                if body['protocol'] in ('js-video', 'x-pkm'):
                    store = (PkmStore if body['protocol'] == 'x-pkm' else JsVideoStore)(stage)
                    source_file = source / 'gateway.json'
                    if item['native']:
                        imported = {'gatewayId': store.index()['gatewayId'], 'reused': True}
                    elif source_file.exists():
                        imported = store.import_legacy(source)
                    else:
                        imported = store.initialize()
                    store.index()
                else:
                    store = RemakeStore(stage)
                    source_file = source / 'registry.json'
                    if item['native']:
                        imported = {'gatewayId': store.devices()['gatewayId'], 'reused': True}
                    elif source_file.exists():
                        imported = store.import_legacy(source_file)
                    else:
                        initialized = store.initialize()
                        imported = {'gatewayId': initialized['gatewayId'], 'initialized': True}
                    store.devices()
                # Import helpers return summaries; never emit plaintext admin/device tokens.
                imports.append({'key': item['key'], **imported})
                current[item['key']] = body
            for stage, home in stages:
                if home.exists() or home.is_symlink():
                    raise ConfigError('目标目录在准备期间出现，请重新核对')
                stage.rename(home)
                moved.append(home)
            atomic_json(file, {'schema_version': 1, 'apps': current})
            published = True
        finally:
            for stage, _ in stages:
                if stage.exists():
                    shutil.rmtree(stage)
            if not published:
                for home in moved:
                    shutil.rmtree(home)
    return {**summary(plan), 'imports': imports, 'backup': str(backup),
            'gatewayRestartRequired': True, 'note': '配置已写入；更新代码后仅重启 serve-ui，不重启模型服务。'}
