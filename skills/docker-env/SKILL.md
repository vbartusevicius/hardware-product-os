---
name: docker-env
description: Audit, standardize, or execute repository workflows inside Docker containers using the unified drun.py dispatcher and container-engineer subagent.
argument-hint: "[audit | run <service> <cmd> | standardize]"
triggers:
  - user
  - model
---

Enforce and operate **Docker-first execution** for `$ARGUMENTS` (default: `audit`).

## Modes

### 1. `audit` (Default)
Delegate to **`hardware-product-os:container-engineer`** to inspect the repository:
1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/drun.py" --list` to map all compose services, profiles, and entrypoints.
2. Scan `Dockerfile*`, `docker/`, `compose.yaml` / `docker-compose.yml`, `.github/workflows/`, and `AGENTS.md` for:
   - **Host leakage**: any build, test, lint, or mock-server command still documented or run on the host instead of a compose service (e.g. standalone `Dockerfile.firmware`/`Dockerfile.test` outside `compose.yaml`, host `pio`, host `pytest`, host `python3` with third-party packages).
   - **Pinning & architecture gaps**: floating `:latest` tags, unverified binary downloads, missing SHA-256 checks, amd64 emulation bottlenecks on Apple Silicon, or missing `.dockerignore`. KiCad policy: one digest-pinned Debian 13 `trixie-slim` multi-arch base, exact-versioned KiCad packages from `trixie-backports`, and every apt suite pinned to immutable `snapshot.debian.org` content; reject Launchpad PPAs and floating `kicad/kicad` tags. KiCad upgrades are deliberate portfolio-wide events with before/after DRC and test evidence.
   - **Volume/cache hygiene**: whether PlatformIO/pip/cargo caches use named Docker volumes without polluting the host working tree (e.g. `PLATFORMIO_BUILD_DIR=/tmp/build`).
3. Report a prioritized PASS / RISK / FAIL table with exact file + line references and concrete fixes.

### 2. `run <service> <cmd>`
Use the unified dispatcher so profiles and entrypoints are handled automatically:
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/drun.py" <service> -- <cmd>
```
Pass `--build` if the image does not exist yet, or `--dry-run` to inspect the resolved `docker compose` command first.

### 3. `standardize`
Delegate to **`hardware-product-os:container-engineer`** to bring standalone `Dockerfile.*` files into `compose.yaml` profiles, add missing `.dockerignore`, verify `docker compose config`, and confirm every non-USB workflow runs cleanly in Docker.
