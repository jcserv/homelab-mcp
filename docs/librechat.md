# Wiring into LibreChat

LibreChat discovers MCP servers via the `mcpServers` block in `librechat.yaml`.
This template runs `streamable-http` for that path.

## librechat.yaml

```yaml
mcpServers:
  homelab:
    type: streamable-http
    url: http://mcp-homelab:8000/mcp
    headers:
      Authorization: "Bearer ${HOMELAB_MCP_TOKEN}"
    timeout: 60000          # ms; raise for slow tools
    # chatMenu: true        # surface tools in the chat menu
```

- `url` ends in `/mcp` — the default streamable-http path FastMCP mounts.
- `${HOMELAB_MCP_TOKEN}` is interpolated from LibreChat's environment. It must
  equal the server's `APP_AUTH_TOKEN`.
- Service name `mcp-homelab` assumes both run on the same Docker network (see
  below). Use `http://host.docker.internal:8000/mcp` for a host-run server.

## Deploy in the homelab

The LibreChat stack lives in `~/Developer/homelab`. Two options:

### Same compose network

Add this server as a service alongside LibreChat so it's reachable by name:

```yaml
services:
  mcp-homelab:
    image: python-mcp-template
    env_file: .env            # APP_TRANSPORT=streamable-http, APP_AUTH_TOKEN=...
    networks: [librechat]     # share LibreChat's network
    restart: unless-stopped
```

No published port needed if only LibreChat talks to it (internal `:8000`).

### Behind Traefik

If you front it with Traefik (e.g. for external access):

```yaml
labels:
  - traefik.enable=true
  - traefik.http.routers.mcp-homelab.rule=Host(`mcp.homelab.example`)
  - traefik.http.services.mcp-homelab.loadbalancer.server.port=8000
```

Then point `url: https://mcp.homelab.example/mcp`. The bearer token still gates
access — keep `APP_AUTH_TOKEN` set whenever the server is publicly routable.

## Deploy with Helm

A chart ships in `charts/app/` and is published to GHCR as an OCI package on
release. Install it straight from the registry:

```bash
helm install homelab-mcp \
  oci://ghcr.io/jcserv/charts/python-mcp-template \
  --version 1.0.42 \
  -f values.yaml
```

Example `values.yaml` overrides:

```yaml
image:
  repository: ghcr.io/jcserv/python-mcp-template
  tag: latest

# Wire the bearer token from a pre-created Secret.
app:
  authTokenSecret: auth-token
existingSecret:
  name: mcp-secrets
  keys:
    APP_HOMELAB_TOKEN: homelab-token

# Off by default — LibreChat reaches it in-cluster via the Service.
ingress:
  enabled: false
```

```bash
kubectl create secret generic mcp-secrets \
  --from-literal=auth-token="$APP_AUTH_TOKEN" \
  --from-literal=homelab-token="$APP_HOMELAB_TOKEN"
```

Point LibreChat at the in-cluster Service (no ingress needed):

```yaml
mcpServers:
  homelab:
    type: streamable-http
    url: http://homelab-mcp-python-mcp-template:8000/mcp
    headers:
      Authorization: "Bearer ${HOMELAB_MCP_TOKEN}"
```

The Service name is `<release>-python-mcp-template`. The `/health` route (used
by the chart's probes) is unauthenticated; `/mcp` still requires the token.

## Verify

```bash
# No token -> 401
curl -i http://localhost:8000/mcp

# With token -> MCP handshake proceeds
curl -i -H "Authorization: Bearer $APP_AUTH_TOKEN" \
     -H "Accept: text/event-stream" \
     http://localhost:8000/mcp
```

In LibreChat, the `homelab` tools appear in the chat tool menu once the server
is reachable and the token matches.
