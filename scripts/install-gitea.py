#!/usr/bin/env python3
"""Install the pinned local Git hosting service."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bootstrap
bootstrap.activate()
from local_llm_deploy.git_service.install import main

if __name__ == "__main__":
    raise SystemExit(main(["install", *sys.argv[1:]]))
