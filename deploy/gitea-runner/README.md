# Local Gitea CI

The runner executes Linux ARM64 jobs in its own Docker daemon. Capacity is 1.
The runner container, including its nested jobs, is limited to 4 CPUs and 4 GiB.
Each job has a 3 GiB memory limit and a 45 minute timeout.

Gitea must have `[actions] ENABLED = true` in its existing app.ini. Restart
Gitea after changing that value. Keep the existing INI option capitalization.

Store the runner registration token at `data/gitea-runner/registration` with
mode 0600. Generate it using `gitea actions generate-runner-token` with the
managed instance's absolute `--config` and `--work-path` arguments. The token
and runner identity are excluded from version control by the data directory rule.

Run from the project root:

```sh
docker compose -f deploy/gitea-runner/compose.yaml up -d
docker compose -f deploy/gitea-runner/compose.yaml logs --tail 50
docker compose -f deploy/gitea-runner/compose.yaml stop
```

`.gitea/workflows/checks.yml` runs on push and pull requests in Gitea.
`.gitea/workflows/browser.yml` runs manually from the repository Actions page.
The repository must have Actions enabled and contain these workflow files.
These jobs use the `linux-arm64` label. macOS launchd tests still require a
native macOS environment.

The runner reaches this Mac using `host.docker.internal:3001`. Workflows that
use checkout should set its `github-server-url` to that address so containers
can reach the otherwise loopback-only Gitea installation.


## Network configuration

Docker Desktop image pulls timed out on the direct Docker Hub route and stalled
on the existing mirror. The host terminal proxy at `127.0.0.1:8081` reached the
official registry successfully. The initial official ARM64 images were fetched
through that proxy, checked against their registry SHA256 digests, and imported.

The runner Docker daemon and job environments use the existing proxy at
`http://host.docker.internal:8081`. Local Gitea traffic bypasses it through
`NO_PROXY` / `no_proxy`. Internet-dependent jobs require that proxy service.
Docker Desktop's global settings are unchanged.

The job image is `node:24-bookworm`, which includes Git and CA certificates.
This avoids repeated checkout dependency installation at the start of each job.

## Verified deployment

Runner 5.2.0 is registered as `local-docker-arm64` and running with restart policy
`unless-stopped`. On 2026-12-06, private validation run 5 completed successfully:

http://127.0.0.1:3001/git-admin/ci-validation/actions/runs/5

The run downloaded `actions/checkout@v4`, checked out the private Gitea repository,
executed Node in an ARM64 job container, and reported success. Earlier validation
runs exposed the missing Git dependency in the slim image; the final standard
image fixes it. The interrupted dependency-install validation was cancelled.

This validates the CI execution path. The project's complete checks run after
its `.gitea/workflows/` files and source are pushed to a Gitea repository with
Actions enabled. Browser tests remain manual.
