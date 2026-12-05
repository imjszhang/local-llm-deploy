#!/usr/bin/env python3
"""将设备登记迁移为 8888 进程内应用；旧网关需先停止，可用 --dry-run 预览。"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bootstrap  # noqa: E402,F401
from local_llm_deploy.gateway.device_install import install, prepare, summary  # noqa: E402
from local_llm_deploy.gateway.routing import RoutingError  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--js-video-repo', type=Path)
    parser.add_argument('--remake-repo', type=Path)
    parser.add_argument('--pkm-repo', type=Path)
    parser.add_argument('--gateway', default='http://127.0.0.1:8888')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    plan = prepare(ROOT, js_video_repo=args.js_video_repo, remake_repo=args.remake_repo, pkm_repo=args.pkm_repo, gateway=args.gateway)
    result = summary(plan) if args.dry_run else install(plan)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, RoutingError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
