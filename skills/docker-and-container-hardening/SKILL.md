---
name: docker-and-container-hardening
description: Write, audit, and optimize production Dockerfiles, .dockerignore files, and container runtime security settings. Use whenever creating or reviewing a Dockerfile, reducing container image size or build times, fixing containers running as root, handling build secrets safely, debugging slow SIGTERM shutdowns (PID 1 issues), or hardening docker-compose and Kubernetes pod securityContext configurations.
---

# Docker and Container Hardening

Build minimal, reproducible, fast-to-build container images that run with least privilege and shut down gracefully in production.

## Core Principles

1. **Separate build-time tools from the runtime image**: Compilers, package managers (`gcc`, `cargo`, `npm`), and headers bloat image size and expand CVE surface. Use multi-stage builds so only compiled artifacts or production dependencies ship in the final stage.
2. **Never run application processes as `root`**: Container escape vulnerabilities are far more dangerous when UID 0 inside the container maps to UID 0 or has write access to mounted volumes. Create and switch to a non-root `USER` in the final stage.
3. **Never bake secrets into image layers**: Every `ENV`, `ARG`, or `COPY .env` instruction persists in image layer history (`docker history`), even if deleted in a later `RUN` step. Use BuildKit secret mounts (`--mount=type=secret`) at build time and runtime env/file injection at deploy time.

## Workflow

### Step 1: Audit an Existing Dockerfile

Run the bundled linter to catch common security, layer-caching, and PID 1 pitfalls before reviewing manually:

```bash
python3 scripts/lint_dockerfile.py path/to/Dockerfile
```

### Step 2: Structure a Hardened Multi-Stage Dockerfile

Order instructions from **least-frequently changed** (base image, OS packages) to **most-frequently changed** (dependency lockfile install, application source code) so Docker layer caching avoids reinstalling dependencies on every code edit.

```dockerfile
# syntax=docker/dockerfile:1

# --- Stage 1: Builder ---
FROM python:3.12-slim-bookworm AS builder

WORKDIR /build

# Install build dependencies only in builder stage
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy lockfiles first so dependency layer caches independently of app source
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    pip install --no-cache-dir uv && uv sync --frozen --no-dev

# --- Stage 2: Minimal Runtime ---
FROM python:3.12-slim-bookworm AS runtime

# Create unprivileged user and group
RUN groupadd --gid 10001 app && \
    useradd --uid 10001 --gid app --shell /usr/sbin/nologin --create-home app

WORKDIR /app

# Copy only virtualenv and app code with non-root ownership
COPY --from=builder --chown=app:app /build/.venv /app/.venv
COPY --chown=app:app src/ /app/src/

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER 10001:10001
EXPOSE 8080

# Use exec-form JSON array so the app receives SIGTERM directly as PID 1
ENTRYPOINT ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8080"]
```

For Node.js, Go, or Rust services:
- **Node.js**: Use `node:22-bookworm-slim` or `gcr.io/distroless/nodejs22-debian12:nonroot`, run `npm ci --omit=dev`, and never run `npm start` as PID 1 (it swallows `SIGTERM`); invoke `["node", "dist/server.js"]` directly or wrap with `tini`.
- **Go / Rust**: Compile static binaries in `golang:1.23-bookworm` / `rust:1.83-slim`, then copy into `gcr.io/distroless/static-debian12:nonroot` (or `scratch` with CA certs + `/etc/passwd` user).

### Step 3: Enforce `.dockerignore` Hygiene

Without `.dockerignore`, `COPY . .` sends `.git/`, `.env`, `node_modules/`, test fixtures, and local virtualenvs into the build context—slowing builds, invalidating caches, and risking credential leaks. Always include:

```gitignore
.git
.env
.env.*
node_modules
.venv
__pycache__
*.log
dist
build
coverage
```

### Step 4: Handle Build Secrets and Signal Propagation

- **Build-time private registries**: Use BuildKit `--mount=type=secret`:
  ```dockerfile
  RUN --mount=type=secret,id=npmrc,target=/root/.npmrc npm ci --omit=dev
  ```
  Never pass tokens via `ARG NPM_TOKEN` or `ENV NPM_TOKEN=...`.
- **Graceful shutdowns (PID 1)**: Shell-form `CMD python app.py` spawns `/bin/sh -c`, which often ignores or fails to forward `SIGTERM`, causing Kubernetes/ECS to wait 30s and `SIGKILL` active requests. Always use exec form `CMD ["python", "app.py"]` (or `ENTRYPOINT ["/usr/bin/tini", "--"]` if spawning child workers).

### Step 5: Harden Container Runtime Configuration

Pair a hardened image with hardened runtime settings in `docker-compose.yml` or Kubernetes `securityContext`:

```yaml
# Kubernetes Pod / Container securityContext baseline
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities:
    drop:
      - ALL
```

If the app needs `/tmp` for ephemeral writes while `readOnlyRootFilesystem: true` is active, mount an `emptyDir` volume at `/tmp` (with `sizeLimit`).

## Verification Checklist

- [ ] **Pinned base images**: Base tags specify exact minor/distro versions (or `@sha256:...` digests), never `:latest`.
- [ ] **Non-root verified**: `docker run --rm <image> id` reports a non-zero UID (`uid=10001` or `nonroot`), never `uid=0(root)`.
- [ ] **No leaked secrets in history**: `docker history --no-trunc <image>` contains zero tokens, passwords, or `.env` values.
- [ ] **Clean graceful shutdown**: Sending `docker stop` terminates the container within 1–2 seconds (exit 0 or 143), not after the 10s/30s `SIGKILL` timeout.
- [ ] **Minimal image size**: Production runtime stage excludes build compilers, package caches, and test directories.
