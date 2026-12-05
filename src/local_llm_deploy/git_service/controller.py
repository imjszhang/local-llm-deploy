"""Local lifecycle control shared by the CLI and the gateway."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import time

from ..lifecycle import launchd
from ..lifecycle.manager import foreground_service, start_service, stop_service
from ..lifecycle.observe import health_ready, observe_instances
from ..lifecycle.types import LifecycleError
from .config import ConfigStore


class GitController:
    key = "git-service"
    alias = "Git Projects"
    ready_path = "/health"

    def __init__(self, paths):
        self.paths = paths
        self.store = ConfigStore(paths)
        self.label = "com.local-llm-deploy." + self.key

    @contextmanager
    def operation(self):
        self.paths.run.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.paths.run / ("." + self.key + ".control.lock"), os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "a+") as stream:
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LifecycleError(f"{self.key} 已有管理操作正在执行") from None
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    def _build(self, options=None, *, validate=True):
        from ..backends.builders import build_git_service
        return build_git_service(self.paths, options, validate=validate)

    def _assert_managed(self):
        return None

    def _prepare(self):
        from .config import ensure_secrets
        ensure_secrets(self.paths)

    def _check_name(self):
        try:
            catalog = json.loads(self.paths.registry.read_text())
        except (OSError, ValueError):
            return
        if isinstance(catalog, dict) and self.key in catalog:
            raise LifecycleError(f"核心服务名称 {self.key} 与模型注册表条目冲突，请先解决名称冲突")

    def _preflight(self):
        return None

    def plan(self, options=None):
        self._assert_managed()
        self._check_name()
        return self._build(options, validate=False).as_dict()

    def status(self):
        config = self.store.load()
        listen = config["listen"]
        row = {"key": self.key, "alias": self.alias, "kind": "core", "pid": None,
               "host": listen["host"], "port": listen["port"], "status": "stopped",
               "management": "launchd" if sys.platform == "darwin" else "process",
               "healthy": None, "configured": self.store.path.is_file(),
               "config_revision": config["revision"]}
        return self._observe(row)

    def _observe(self, row):
        observation = observe_instances(self.paths, {}, probe=False).get(self.key)
        if observation:
            row.update({name: getattr(observation, name) for name in ("pid", "host", "port", "status", "management")})
            if observation.pid and observation.status not in ("starting", "unverified"):
                row["healthy"] = health_ready(row["host"], row["port"], self.ready_path, timeout=.5)
                row["status"] = "ready" if row["healthy"] else "unhealthy"
        return row

    def start(self, options=None):
        self._assert_managed()
        self._check_name()
        with self.operation():
            spec = self._build(options)
            self._preflight()
            self._prepare()
            start_service(spec, self.paths, models={})
        return self.status()

    def stop(self, *, timeout=10.0):
        self._assert_managed()
        with self.operation():
            stop_service(self.paths, self.key, models={}, label=self.label, timeout=timeout)
        return self.status()

    def restart(self, options=None):
        self._assert_managed()
        self._check_name()
        with self.operation():
            spec = self._build(options)
            self._prepare()
            stop_service(self.paths, self.key, models={}, label=self.label)
            self._preflight()
            start_service(spec, self.paths, models={})
        return self.status()

    def foreground(self, options=None):
        self._assert_managed()
        self._check_name()
        self._preflight()
        self._prepare()
        return foreground_service(self._build(options), self.paths, models={}, startup_guard=self.operation)

    def daemon(self, action, options=None):
        self._assert_managed()
        if action == "start":
            return self.start(options)
        if action not in ("install", "uninstall"):
            raise LifecycleError("daemon 操作无效")
        with self.operation():
            if action == "uninstall":
                launchd.uninstall(self.label, root=self.paths.root)
            else:
                self._check_name()
                spec = self._build(options)
                self._prepare()
                if launchd.loaded(self.label):
                    raise LifecycleError("服务已加载，请先停止后再更新启动配置")
                launchd.install(spec)
        return self.status()

    def redact_log(self, content):
        paths = [self.paths.api_key]
        secret_directory = self.paths.root / "data/git-service/secrets"
        if secret_directory.is_dir():
            paths.extend(secret_directory.iterdir())
        for path in paths:
            if not path.is_file() or path.stat().st_size > 16384:
                continue
            try:
                value = path.read_text().strip()
            except (OSError, UnicodeError):
                continue
            if value:
                content = content.replace(value, "<redacted>")
        content = re.sub(r"(?i)\b(?:Bearer|token)\s+[^\s\"',;]+", "Bearer <redacted>", content)
        content = re.sub(r"(?i)(https?://)[^\s/@]+:[^\s/@]+@", r"\1<redacted>@", content)
        content = re.sub(r"(?i)((?:password|secret|token|api[_-]?key)\s*[:=]\s*)[^\s,;]+", r"\1<redacted>", content)
        return content

    def logs(self, limit=200):
        if type(limit) is not int or not 0 <= limit <= 1000:
            raise ValueError("日志行数必须在 0–1000 之间")
        if not limit:
            return ""
        try:
            with (self.paths.logs / (self.key + ".log")).open("rb") as stream:
                stream.seek(0, os.SEEK_END)
                stream.seek(max(0, stream.tell() - 1024 * 1024))
                text = stream.read().decode("utf-8", errors="replace")
        except FileNotFoundError:
            return ""
        return self.redact_log("\n".join(text.splitlines()[-limit:]) + ("\n" if text else ""))

    def follow_logs(self, limit=200):
        yield self.logs(limit)
        path = self.paths.logs / (self.key + ".log")
        offset = path.stat().st_size if path.exists() else 0
        inode = path.stat().st_ino if path.exists() else None
        while True:
            time.sleep(.5)
            try:
                stat = path.stat()
                if stat.st_ino != inode or stat.st_size < offset:
                    offset = 0
                inode = stat.st_ino
                with path.open("rb") as stream:
                    stream.seek(offset)
                    content = stream.read(1024 * 1024)
                    offset = stream.tell()
                if content:
                    yield self.redact_log(content.decode("utf-8", errors="replace"))
            except FileNotFoundError:
                continue
