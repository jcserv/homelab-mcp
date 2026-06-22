# python-mcp-template

Batteries-included template for building **Python MCP servers** for homelab
integrations — wired to plug into [LibreChat](https://www.librechat.ai/).

Ships the full toolchain: `uv` + `pyproject.toml`, strict `ruff` + `mypy`,
`pytest` with coverage, pre-commit, GitHub Actions CI (lint → typecheck → test
+ helm-lint), a Helm chart with GHCR release automation, Dependabot, and a
`uv`-based Dockerfile. Built on the official
[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (`FastMCP`).

## What you get

- **Both transports**, chosen at runtime: `stdio` (local dev / MCP Inspector)
  and `streamable-http` (homelab + LibreChat).
- **Optional bearer-token auth** on the HTTP transport (env-configured, matches
  LibreChat `headers.Authorization`). No-op for stdio.
- **A realistic example integration** — a typed `httpx` client to a generic
  service plus a tool, resource, and prompt. Copy it per integration.

## Quickstart

```bash
make setup        # uv sync + install pre-commit hook
cp .env.example .env
make dev          # launch MCP Inspector against the server (stdio)
```

Run the gauntlet locally (mirrors CI):

```bash
make check        # lint + typecheck + test
```

Serve over HTTP for LibreChat / homelab:

```bash
make serve        # streamable-http on APP_HOST:APP_PORT
# or
docker compose up
```

## Configuration

All env vars are `APP_`-prefixed (see `.env.example`):

| Var | Default | Notes |
|-----|---------|-------|
| `APP_TRANSPORT` | `stdio` | `stdio` or `streamable-http` |
| `APP_HOST` | `0.0.0.0` | HTTP bind host |
| `APP_PORT` | `8000` | HTTP port |
| `APP_AUTH_TOKEN` | _(unset)_ | set to enforce `Authorization: Bearer` |
| `APP_STATELESS_HTTP` | `false` | for horizontally-scaled HTTP |
| `APP_JSON_RESPONSE` | `false` | JSON instead of SSE responses |
| `APP_HOMELAB_BASE_URL` | `http://localhost:9000` | example service URL |
| `APP_HOMELAB_TOKEN` | _(unset)_ | example service token |

## Adding an integration

See [`docs/adding-an-integration.md`](docs/adding-an-integration.md). Short
version: copy the `clients/homelab.py` pattern → `clients/<svc>.py`, add
`tools/<svc>.py`, register it in `src/app/tools/__init__.py`, add tests.

## LibreChat

See [`docs/librechat.md`](docs/librechat.md) for the `librechat.yaml`
`mcpServers` block and homelab deploy notes.

```yaml
mcpServers:
  homelab:
    type: streamable-http
    url: http://mcp-homelab:8000/mcp
    headers:
      Authorization: "Bearer ${HOMELAB_MCP_TOKEN}"
    timeout: 60000
```

## Releases & Helm

A Helm chart lives in `charts/app/`. The `release.yml` workflow publishes a
multi-arch Docker image and an OCI chart package to GHCR on every push to `main`
— **but the template repo ships it disabled**: `release.yml`'s `push:` trigger
is commented out so the template never publishes on its own pushes
(`workflow_dispatch` stays active for manual runs).

When you adopt this template, uncomment the `push: branches: [main]` block in
`.github/workflows/release.yml` to turn on auto-publish. The chart version is
stamped from CI (`1.0.<run_number>`) at publish time; the source `Chart.yaml`
keeps a dev default. See [`docs/librechat.md`](docs/librechat.md#deploy-with-helm)
for install instructions.

## Layout

```
src/app/
  server.py        # builds FastMCP, picks transport
  config.py        # pydantic-settings Settings
  auth.py          # bearer-token middleware (HTTP only)
  clients/         # typed httpx clients (one per service)
  tools/           # register(mcp) wires tools/resources/prompts
tests/             # in-memory client + respx-mocked HTTP
```
