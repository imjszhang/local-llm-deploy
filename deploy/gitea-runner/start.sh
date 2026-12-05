#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
image=gitea/runner:5.2.0-dind
if ! docker image inspect "$image" >/dev/null 2>&1; then
  docker pull "$image"
fi
test -s data/gitea-runner/registration
docker compose -f deploy/gitea-runner/compose.yaml up -d --pull never
