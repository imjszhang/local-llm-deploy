"""Consistent directory snapshots and verified restore into a new deployment root."""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from ..config import ProjectPaths
from ..lifecycle.types import LifecycleError
from ..lifecycle.manager import stop_service
from ..lifecycle.process import check_port
from ..storage import atomic_json, file_lock
from .config import ConfigStore
from .controller import GitController
from .gitea_controller import GiteaController
from .install import digest_file, write_private, _gitea_command


def _copy_tree(source, target):
    for path in source.rglob('*'):
        if path.is_symlink():
            raise LifecycleError('备份源包含符号链接，请先核对其归属和备份范围')
    shutil.copytree(source, target)


def create_backup(paths, destination, *, stop=False, _controls_held=False):
    config_store = ConfigStore(paths)
    if not config_store.path.is_file():
        raise LifecycleError("请先安装和配置 Git 服务后备份")
    config = config_store.load()
    if config['gitea']['management'] != 'managed':
        raise LifecycleError('外部 Gitea 请使用其自身备份流程')
    destination = Path(destination).expanduser().resolve()
    sources = [paths.root / 'data/git-service', Path(config['gitea']['work_path'])]
    if any(destination == source or source in destination.parents for source in sources):
        raise LifecycleError('备份目标必须位于服务数据目录之外')
    if destination.exists():
        raise LifecycleError('备份目标已存在，请选择新目录')
    from .store import GitStore
    with file_lock(paths.run / '.git-backup.lock'), ExitStack() as guards:
        store = GitStore(paths)
        store.set_maintenance(True)
        if store.active_jobs():
            raise LifecycleError('已有运行或结果不确定的任务，请等待完成或核对后再次备份；新任务领取已暂停')
        controllers = [GitController(paths), GiteaController(paths)]
        if not _controls_held:
            for controller in controllers:
                guards.enter_context(controller.operation())
        if stop:
            for controller in controllers:
                stop_service(paths, controller.key, models={}, label=controller.label)
        elif any(controller.status().get('pid') for controller in controllers):
            raise LifecycleError('一致备份需要停止 Git 服务与 Gitea，请指定 --stop 或先停止服务')
        for host, port in ((config['listen']['host'], config['listen']['port']),
                           (config['gitea']['http_host'], config['gitea']['http_port']),
                           (config['gitea']['ssh_host'], config['gitea']['ssh_port'])):
            check_port(host, port)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix='.git-backup-', dir=destination.parent))
        try:
            _copy_tree(sources[0], temporary / 'git-service')
            _copy_tree(sources[1], temporary / 'gitea')
            binary = Path(config['gitea']['binary'])
            if digest_file(binary) != config['gitea']['sha256']:
                raise LifecycleError('Gitea 当前二进制与已记录摘要不一致')
            shutil.copy2(binary, temporary / 'gitea.bin')
            (temporary / 'secrets').mkdir(mode=0o700)
            for name, path in _secret_paths(config).items():
                if Path(path).is_file():
                    shutil.copy2(path, temporary / 'secrets' / name)
            files = {str(path.relative_to(temporary)): digest_file(path)
                     for path in temporary.rglob('*') if path.is_file()}
            manifest = {'schema_version': 1, 'created_at': time.time(), 'source_root': str(paths.root),
                        'source_gitea_path': str(sources[1]), 'gitea_version': config['gitea']['version'],
                        'gitea_sha256': digest_file(binary), 'maintenance': True, 'files': files}
            atomic_json(temporary / 'manifest.json', manifest)
            os.replace(temporary, destination)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
    return {'path': str(destination), 'files': len(files), 'maintenance': True, 'services_stopped': True}


def _secret_paths(config):
    return {'gitea.token': config['gitea']['api_token_file'], 'app.key': config['app']['key_file'],
            'internal.key': config['internal_key_file'], 'webhook.key': config['webhook_key_file']}


def restore_backup(source, destination):
    source = Path(source).expanduser().resolve()
    destination = Path(destination).expanduser().resolve()
    if destination.exists():
        raise LifecycleError('恢复目标必须是不存在的新部署目录')
    manifest = json.loads((source / 'manifest.json').read_text())
    if manifest.get('schema_version') != 1 or not isinstance(manifest.get('files'), dict):
        raise LifecycleError('备份清单无效')
    actual_files = {str(path.relative_to(source)) for path in source.rglob('*') if path.is_file()}
    expected_files = set(manifest['files']) | {'manifest.json'}
    if actual_files != expected_files or any(path.is_symlink() for path in source.rglob('*')):
        raise LifecycleError('备份文件列表或符号链接校验失败')
    for name, expected in manifest['files'].items():
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or digest_file(source / path) != expected:
            raise LifecycleError('备份文件摘要或路径校验失败')
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.git-restore-', dir=destination.parent))
    try:
        (temporary / 'data').mkdir()
        _copy_tree(source / 'git-service', temporary / 'data/git-service')
        _copy_tree(source / 'gitea', temporary / 'data/gitea')
        (temporary / 'tools').mkdir()
        shutil.copy2(source / 'gitea.bin', temporary / 'tools/gitea')
        config_path = temporary / 'data/git-service/config.json'
        config = json.loads(config_path.read_text())
        original_work = config['gitea']['work_path']
        config['gitea']['work_path'] = str(destination / 'data/gitea')
        config['gitea']['binary'] = str(destination / 'tools/gitea')
        config['gitea']['api_token_file'] = str(destination / 'data/git-service/secrets/gitea.token')
        config['app']['key_file'] = str(destination / 'data/git-service/secrets/app.key')
        config['internal_key_file'] = str(destination / 'data/git-service/secrets/internal.key')
        config['webhook_key_file'] = str(destination / 'data/git-service/secrets/webhook.key')
        for name in _secret_paths(config):
            if (source / 'secrets' / name).exists():
                write_private(temporary / 'data/git-service/secrets' / name, (source / 'secrets' / name).read_bytes())
        atomic_json(config_path, config)
        ini = temporary / 'data/gitea/custom/conf/app.ini'
        write_private(ini, ini.read_text().replace(original_work, config['gitea']['work_path']))
        installed = temporary / 'data/gitea/installation.json'
        if installed.exists():
            data = json.loads(installed.read_text())
            data.update(binary=config['gitea']['binary'], work_path=config['gitea']['work_path'])
            atomic_json(installed, data)
        atomic_json(temporary / 'restore.json', {'schema_version': 1, 'source': str(source),
                                                'created_at': time.time(), 'maintenance': True})
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    # Hooks contain the original binary/config paths. Regenerate from the verified binary.
    restored = ConfigStore(ProjectPaths(destination)).load()
    _gitea_command(restored, 'admin', 'regenerate', 'hooks')
    return {'path': str(destination), 'gitea_version': manifest['gitea_version'], 'maintenance': True,
            'next_step': '核对监听地址与设备状态后启动服务，使用 git-service maintenance --resume 恢复领取'}
