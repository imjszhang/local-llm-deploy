"""Gitea is an independent managed process with its own data and SSH listener."""
from __future__ import annotations

import configparser
from pathlib import Path
import socket
import sys
import urllib.request

from ..lifecycle.process import check_port
from ..lifecycle.types import LifecycleError
from .controller import GitController


def validate_installed_config(config):
    directory = Path(config["work_path"])
    path = directory / "custom/conf/app.ini"
    if not path.is_file():
        raise LifecycleError("Gitea 尚未安装，请先运行 git-service install")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string("[DEFAULT]\n" + path.read_text())
        expected = {"HTTP_ADDR": config["http_host"], "HTTP_PORT": str(config["http_port"]),
                    "ROOT_URL": config["public_url"].rstrip("/") + "/",
                    "SSH_LISTEN_HOST": config["ssh_host"], "SSH_LISTEN_PORT": str(config["ssh_port"]),
                    "SSH_PORT": str(config["ssh_port"]), "APP_DATA_PATH": str(directory / "data")}
        matching = all(parser.get("server", key, fallback=None) == value for key, value in expected.items())
        matching = matching and parser.get("database", "PATH", fallback=None) == str(directory / "data/gitea.db")
        matching = matching and parser.get("repository", "ROOT", fallback=None) == str(directory / "repositories")
    except (OSError, ValueError, configparser.Error):
        matching = False
    if not matching:
        raise LifecycleError("Git 配置与已安装 Gitea app.ini 不一致，请恢复已安装配置或在独立目录验证迁移后切换")


class GiteaController(GitController):
    key = "gitea"
    alias = "Gitea"
    ready_path = "/api/healthz"

    def _build(self, options=None, *, validate=True):
        from ..backends.builders import build_gitea
        return build_gitea(self.paths, options, validate=validate)

    def _assert_managed(self):
        if self.store.load()["gitea"]["management"] == "external":
            raise LifecycleError("Gitea 由外部部署管理，本项目仅连接和查询")

    def _prepare(self):
        config = self.store.load()["gitea"]
        path = Path(config["work_path"]) / "custom/conf/app.ini"
        if not path.is_file():
            raise LifecycleError("Gitea 尚未安装，请先运行 git-service install")

    def _preflight(self):
        config = self.store.load()["gitea"]
        check_port(config["ssh_host"], config["ssh_port"])

    def status(self):
        config = self.store.load()["gitea"]
        external = config["management"] == "external"
        installed = Path(config["binary"]).is_file() and (Path(config["work_path"]) / "custom/conf/app.ini").is_file()
        row = {"key": self.key, "alias": self.alias, "kind": "core", "pid": None,
               "host": config["http_host"], "port": config["http_port"],
               "status": "external" if external else "stopped" if installed else "not-installed",
               "management": "external" if external else "launchd" if sys.platform == "darwin" else "process",
               "healthy": None, "configured": self.store.path.is_file(), "endpoint": config["public_url"],
               "version": config.get("version", ""), "ssh_port": config["ssh_port"], "ssh_healthy": None}
        if not external:
            self._observe(row)
        else:
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(config["public_url"].rstrip("/") + self.ready_path, timeout=.5) as response:
                    row["healthy"] = response.status == 200
            except OSError:
                row["healthy"] = False
        if external or row["pid"]:
            try:
                host = "127.0.0.1" if config["ssh_host"] == "0.0.0.0" else config["ssh_host"]
                with socket.create_connection((host, config["ssh_port"]), timeout=.5) as connection:
                    row["ssh_healthy"] = connection.recv(256).startswith(b"SSH-")
            except OSError:
                row["ssh_healthy"] = False
        return row
