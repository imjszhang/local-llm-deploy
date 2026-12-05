"""Static dispatch for the few core services owned by this deployment."""
from __future__ import annotations

CORE_KEYS = ("mcp-hub", "git-service", "gitea")


def controller_for(key, paths):
    if key == "mcp-hub":
        from ..mcp_hub.controller import HubController
        return HubController(paths)
    if key == "git-service":
        from ..git_service.controller import GitController
        return GitController(paths)
    if key == "gitea":
        from ..git_service.gitea_controller import GiteaController
        return GiteaController(paths)
    raise ValueError("未知核心服务")


def core_status(paths):
    return [controller_for(key, paths).status() for key in CORE_KEYS]


def configured_core_keys(paths):
    keys = []
    if (paths.root / "data/mcp-hub/config.json").is_file():
        keys.append("mcp-hub")
    if (paths.root / "data/git-service/config.json").is_file():
        keys.extend(("git-service", "gitea"))
    return keys
