"""Pinned Gitea installation and operator commands for Git Projects."""
from __future__ import annotations

import argparse
import configparser
import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import subprocess
import tempfile
import urllib.request
from urllib.parse import urlsplit

from ..lifecycle.types import LifecycleError
from ..storage import atomic_json, file_lock
from .config import ConfigStore
from .gitea_controller import GiteaController

PINNED_VERSION = "28.4.0"
API_TOKEN_SCOPES = "write:repository,write:user,read:issue"
PINNED_SHA256 = {"darwin-arm64": "6c098261255badcfd2ae4c532ae5e388b475d80af728788474bf8270335a6d32"}


def digest_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_private(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content.encode() if isinstance(content, str) else content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        path.chmod(0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _platform():
    system = platform.system().lower()
    machine = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
    if system not in ("darwin", "linux") or machine not in ("arm64", "amd64"):
        raise LifecycleError("安装器支持 macOS/Linux arm64/amd64，可通过 --binary 提供兼容的已验证二进制")
    return system + "-" + machine


def _download(version, expected, destination):
    asset = f"gitea-{version}-{_platform()}"
    url = f"https://dl.gitea.com/gitea/{version}/{asset}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".gitea-download-", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as target, urllib.request.urlopen(url, timeout=60) as response:
            total = 0
            while True:
                data = response.read(1024 * 1024)
                if not data:
                    break
                total += len(data)
                if total > 512 * 1024 * 1024:
                    raise LifecycleError("Gitea 下载超过 512 MiB 限制")
                target.write(data)
        if digest_file(temporary) != expected:
            raise LifecycleError("Gitea 下载校验摘要不匹配")
        os.chmod(temporary, 0o755)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _ini(config):
    host = config["gitea"]
    directory = Path(host["work_path"])
    public = urlsplit(host["public_url"])
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser["DEFAULT"] = {"APP_NAME": "Local Git", "RUN_MODE": "prod", "RUN_USER": getpass.getuser(),
                         "WORK_PATH": str(directory)}
    parser["server"] = {"PROTOCOL": "http", "HTTP_ADDR": host["http_host"], "HTTP_PORT": str(host["http_port"]),
                        "DOMAIN": public.hostname, "ROOT_URL": host["public_url"].rstrip("/") + "/",
                        "APP_DATA_PATH": str(directory / "data"), "START_SSH_SERVER": "true",
                        "SSH_LISTEN_HOST": host["ssh_host"], "SSH_LISTEN_PORT": str(host["ssh_port"]),
                        "SSH_PORT": str(host["ssh_port"]), "SSH_DOMAIN": public.hostname,
                        "BUILTIN_SSH_SERVER_USER": getpass.getuser(), "LFS_START_SERVER": "true",
                        "LFS_JWT_SECRET": secrets.token_urlsafe(32)}
    parser["database"] = {"DB_TYPE": "sqlite3", "PATH": str(directory / "data/gitea.db")}
    parser["repository"] = {"ROOT": str(directory / "repositories"), "DEFAULT_PRIVATE": "private"}
    parser["security"] = {"INSTALL_LOCK": "true", "SECRET_KEY": secrets.token_urlsafe(48),
                          "INTERNAL_TOKEN": secrets.token_urlsafe(64)}
    parser["service"] = {"DISABLE_REGISTRATION": "true", "REQUIRE_SIGNIN_VIEW": "true"}
    parser["session"] = {"PROVIDER": "file"}
    parser["log"] = {"MODE": "console", "LEVEL": "Info", "ROOT_PATH": str(directory / "log")}
    parser["actions"] = {"ENABLED": "false"}
    parser["webhook"] = {"ALLOWED_HOST_LIST": "loopback,private"}
    stream = io.StringIO()
    parser.write(stream)
    # Gitea's root section is unnamed rather than INI's [DEFAULT].
    return stream.getvalue().replace("[DEFAULT]\n", "", 1)


def _gitea_command(config, *args, output_file=None):
    host = config["gitea"]
    directory = Path(host["work_path"])
    command = [host["binary"], "--work-path", str(directory), "--config", str(directory / "custom/conf/app.ini"), *args]
    environment = {**os.environ, "GITEA_WORK_DIR": str(directory)}
    if output_file is None:
        result = subprocess.run(command, capture_output=True, text=True, timeout=90, env=environment)
        output = result.stdout
    else:
        output_file = Path(output_file)
        output_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(output_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            result = subprocess.run(command, stdout=stream, stderr=subprocess.PIPE, text=True,
                                    timeout=90, env=environment)
            stream.flush()
            os.fsync(stream.fileno())
        output = output_file.read_text()
    if result.returncode:
        # User creation and token generation can print secrets. Preserve diagnostics privately.
        error_file = directory / "installation-error.txt"
        write_private(error_file, (output + "\n" + result.stderr)[-65536:])
        raise LifecycleError("Gitea 管理命令失败，诊断已保存到 " + str(error_file))
    return output


def install(paths, *, version=PINNED_VERSION, binary=None, sha256=None, http_port=None,
            ssh_port=None, public_url=None, http_host=None, ssh_host=None,
            admin="git-admin", email="git-admin@localhost.invalid", dry_run=False, register=True):
    store = ConfigStore(paths)
    config = store.load()
    if config["gitea"]["management"] == "external":
        raise LifecycleError("外部 Gitea 实例不能由安装器修改")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("version 必须是固定发布版本")
    expected = sha256 or (PINNED_SHA256.get(_platform()) if version == PINNED_VERSION else None)
    if not expected or not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
        raise ValueError("此版本或平台需要显式提供官方 --sha256 摘要")
    expected = expected.lower()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", admin):
        raise ValueError("管理员用户名无效")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+", email):
        raise ValueError("管理员邮箱无效")
    host = config["gitea"]
    previous = dict(host)
    for key, value in (("http_port", http_port), ("ssh_port", ssh_port), ("public_url", public_url),
                       ("http_host", http_host), ("ssh_host", ssh_host)):
        if value is not None:
            host[key] = value
    if http_port is not None and public_url is None:
        old = urlsplit(host["public_url"])
        host["public_url"] = f"{old.scheme}://{old.hostname}:{http_port}"
    host.update(version=version, sha256=expected)
    from .config import validate_config
    config = validate_config(config, paths)
    host = config["gitea"]
    directory = Path(host["work_path"])
    target = Path(host["binary"])
    manifest_path = directory / "installation.json"
    ini = directory / "custom/conf/app.ini"
    report = {"version": version, "sha256": expected, "binary": str(target), "work_path": str(directory),
              "public_url": host["public_url"], "http_port": host["http_port"], "ssh_port": host["ssh_port"],
              "admin": admin, "dry_run": dry_run}
    from .controller import GitController
    GitController(paths)._check_name()
    GiteaController(paths)._check_name()
    if dry_run:
        return report
    with GiteaController(paths).operation():
        running = GiteaController(paths).status().get("pid")
        if running:
            raise LifecycleError("请先停止 Gitea 再安装或升级")
        from ..lifecycle.process import check_port
        check_port(host["http_host"], host["http_port"])
        check_port(host["ssh_host"], host["ssh_port"])
        if directory.exists() and any(directory.iterdir()) and not ini.exists():
            raise LifecycleError("Gitea 数据目录已有内容但缺少配置，请先恢复配置或使用新的空目录")
        if ini.exists():
            if not manifest_path.exists():
                raise LifecycleError("检测到已有 Gitea 配置且无安装记录，请作为外部实例连接或使用新的数据目录")
            installed = json.loads(manifest_path.read_text())
            fields = ("http_port", "ssh_port", "http_host", "ssh_host", "public_url", "work_path")
            if any(previous.get(key) != host.get(key) for key in fields):
                raise LifecycleError("已有 Gitea 监听配置不同，请保留原配置并在独立目录验证配置迁移")
            if installed["version"] != version or installed["sha256"] != expected:
                raise LifecycleError("版本升级请先备份并在独立目录恢复验证，安装器不会覆盖已有版本")
            if installed.get("admin") != admin:
                raise LifecycleError("管理员名称与安装记录不同，请使用原管理员名称")
            from .gitea_controller import validate_installed_config
            validate_installed_config(host)
        if target.exists():
            if digest_file(target) != expected:
                raise LifecycleError("目标 Gitea 二进制摘要不同，请选择独立安装目录")
        elif binary:
            source = Path(binary).expanduser().resolve()
            if not source.is_file() or digest_file(source) != expected:
                raise LifecycleError("提供的 Gitea 二进制摘要不匹配")
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".installing")
            shutil.copyfile(source, temporary)
            temporary.chmod(0o755)
            os.replace(temporary, target)
        else:
            _download(version, expected, target)
        result = subprocess.run([str(target), "--version"], capture_output=True, text=True, timeout=10)
        if result.returncode or not re.search(r"\bversion " + re.escape(version) + r"\b", result.stdout):
            raise LifecycleError("Gitea 二进制版本验证失败")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        for subdirectory in ("data", "repositories", "custom/conf"):
            (directory / subdirectory).mkdir(parents=True, exist_ok=True, mode=0o700)
        if not ini.exists():
            write_private(ini, _ini(config))
            atomic_json(manifest_path, {**report, "bootstrap_complete": False})
        store.save(config, expected_revision=config["revision"])
        config = store.load()
        _gitea_command(config, "migrate")
        manifest = json.loads(manifest_path.read_text())
        credentials = store.home / "secrets/gitea-admin.txt"
        if not manifest.get("bootstrap_complete"):
            # Random generation keeps the password out of process argv and command history.
            users = _gitea_command(config, "admin", "user", "list")
            exists = any(len(line.split()) > 1 and line.split()[1] == admin for line in users.splitlines())
            if exists and not credentials.is_file():
                raise LifecycleError("管理员已存在但初始化凭据记录缺失，请恢复该记录或通过 Gitea 管理命令重设密码后记录，再重试安装")
            if not exists:
                output = _gitea_command(config, "admin", "user", "create", "--username", admin, "--email", email,
                                         "--admin", "--random-password", "--random-password-length", "32",
                                         "--must-change-password=false", output_file=credentials)
        token_file = Path(config["gitea"]["api_token_file"])
        if not token_file.exists() or manifest.get("token_scopes") != API_TOKEN_SCOPES:
            output = _gitea_command(config, "admin", "user", "generate-access-token", "--username", admin,
                                     "--token-name", "local-git-service-" + secrets.token_hex(6), "--raw",
                                     "--scopes", API_TOKEN_SCOPES)
            token = next((line.strip() for line in reversed(output.splitlines())
                          if re.fullmatch(r"[a-fA-F0-9]{40,128}", line.strip())), None)
            if not token:
                raise LifecycleError("Gitea API 令牌输出格式无法识别")
            write_private(token_file, token + "\n")
        manifest["bootstrap_complete"] = True
        manifest["token_scopes"] = API_TOKEN_SCOPES
        atomic_json(manifest_path, manifest)
        report["admin_credentials_file"] = str(credentials)
        if register:
            from ..gateway.git_admin import register_projects
            register_projects(paths)
        report["installed"] = True
    return report



def upgrade(paths, *, binary, version, sha256, backup):
    """Verify a candidate against a restored snapshot before changing the owned installation."""
    from .backup import create_backup, restore_backup
    from ..config import ProjectPaths
    from .controller import GitController
    from contextlib import ExitStack
    source = Path(binary).expanduser().resolve()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[a-fA-F0-9]{64}", sha256):
        raise ValueError("升级需要固定版本和 SHA256")
    if not source.is_file() or digest_file(source) != sha256.lower():
        raise LifecycleError("候选二进制摘要不匹配")
    version_result = subprocess.run([str(source), "--version"], capture_output=True, text=True, timeout=10)
    if version_result.returncode or not re.search(r"\bversion " + re.escape(version) + r"\b", version_result.stdout):
        raise LifecycleError("候选二进制版本不匹配")
    baseline = ConfigStore(paths).load()
    if baseline['gitea']['management'] != 'managed':
        raise LifecycleError("外部 Gitea 不支持本机升级")
    if version == baseline['gitea']['version'] and sha256.lower() == baseline['gitea']['sha256']:
        return {'version': version, 'changed': False}
    with ExitStack() as guards:
        for controller in (GitController(paths), GiteaController(paths)):
            guards.enter_context(controller.operation())
        snapshot = create_backup(paths, backup, stop=True, _controls_held=True)
        # Keep lifecycle locks throughout the rehearsal so managed services cannot restart.
        with tempfile.TemporaryDirectory(prefix='git-upgrade-') as temporary:
            candidate_root = Path(temporary) / 'candidate'
            restore_backup(backup, candidate_root)
            candidate_paths = ProjectPaths(candidate_root)
            candidate_store = ConfigStore(candidate_paths)
            candidate_config = candidate_store.load()
            shutil.copyfile(source, candidate_root / 'tools/gitea')
            (candidate_root / 'tools/gitea').chmod(0o755)
            if digest_file(candidate_root / 'tools/gitea') != sha256.lower():
                raise LifecycleError("候选二进制在校验后发生变化，服务保持停止")
            candidate_config['gitea'].update(version=version, sha256=sha256.lower())
            candidate_store.save(candidate_config)
            _gitea_command(candidate_store.load(), 'migrate')
        store = ConfigStore(paths)
        config = store.load()
        if config['revision'] != baseline['revision']:
            raise LifecycleError("验证期间配置已修改，请重新检查后升级")
        target = paths.root / 'tools' / ('gitea-' + version + '-' + sha256[:12].lower())
        if target.exists() and digest_file(target) != sha256.lower():
            raise LifecycleError("候选版本安装路径已存在不同内容")
        if not target.exists():
            shutil.copyfile(source, target)
            target.chmod(0o755)
        if digest_file(target) != sha256.lower():
            raise LifecycleError("候选二进制在校验后发生变化，服务保持停止")
        config['gitea'].update(binary=str(target), version=version, sha256=sha256.lower())
        store.save(config)
        try:
            _gitea_command(store.load(), 'migrate')
            _gitea_command(store.load(), 'admin', 'regenerate', 'hooks')
        except (LifecycleError, subprocess.SubprocessError):
            raise LifecycleError("升级迁移未完成，服务保持停止；请用 git-service restore 恢复备份 " + str(backup)) from None
        manifest_path = Path(config['gitea']['work_path']) / 'installation.json'
        manifest = json.loads(manifest_path.read_text())
        manifest.update(binary=str(target), version=version, sha256=sha256.lower())
        atomic_json(manifest_path, manifest)
    return {'version': version, 'changed': True, 'backup': snapshot['path'],
            'candidate_migration_verified': True, 'maintenance': True, 'services_stopped': True}


def main(argv=None, *, paths=None):
    from ..config import project_paths
    paths = paths or project_paths()
    parser = argparse.ArgumentParser(prog="local-llm git-service")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("install")
    setup.add_argument("--version", default=PINNED_VERSION)
    setup.add_argument("--binary", type=Path)
    setup.add_argument("--sha256")
    setup.add_argument("--http-port", type=int)
    setup.add_argument("--ssh-port", type=int)
    setup.add_argument("--http-host")
    setup.add_argument("--ssh-host")
    setup.add_argument("--public-url")
    setup.add_argument("--admin", default="git-admin")
    setup.add_argument("--email", default="git-admin@localhost.invalid")
    setup.add_argument("--dry-run", action="store_true")
    setup.add_argument("--no-register", action="store_true")
    commands.add_parser("mount", help="更新项目入口登记与已构建静态资源清单")
    update = commands.add_parser("upgrade")
    update.add_argument("--binary", type=Path, required=True)
    update.add_argument("--version", required=True)
    update.add_argument("--sha256", required=True)
    update.add_argument("--backup", type=Path, required=True)
    config = commands.add_parser("config")
    config.add_argument("--file", type=Path, help="校验并保存指定 JSON 配置；省略时显示当前配置")
    maintenance = commands.add_parser("maintenance")
    mode = maintenance.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pause", action="store_true")
    mode.add_argument("--resume", action="store_true")
    backup = commands.add_parser("backup")
    backup.add_argument("destination", type=Path)
    backup.add_argument("--stop", action="store_true", help="暂停任务并停止本项目管理的服务，备份后保持停止")
    restore = commands.add_parser("restore")
    restore.add_argument("source", type=Path)
    restore.add_argument("destination", type=Path, help="新的空部署目录")
    args = parser.parse_args(argv)
    if args.command == "install":
        options = vars(args).copy()
        options.pop("command")
        options["register"] = not options.pop("no_register")
        result = install(paths, **options)
    elif args.command == "mount":
        from ..gateway.git_admin import register_projects
        result = register_projects(paths)
    elif args.command == "upgrade":
        result = upgrade(paths, binary=args.binary, version=args.version, sha256=args.sha256, backup=args.backup)
    elif args.command == "config":
        store = ConfigStore(paths)
        result = store.save(json.loads(args.file.read_text())) if args.file else store.load()
    elif args.command == "maintenance":
        from .store import GitStore
        result = GitStore(paths).set_maintenance(args.pause)
    elif args.command == "backup":
        from .backup import create_backup
        result = create_backup(paths, args.destination, stop=args.stop)
    else:
        from .backup import restore_backup
        result = restore_backup(args.source, args.destination)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
