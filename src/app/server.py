"""FastMCP server: build, register tools, pick transport at runtime."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from app import tools
from app.auth import BearerAuthMiddleware
from app.config import Settings, get_settings


def build_server(settings: Settings | None = None) -> FastMCP:
    """Construct a FastMCP instance with all integrations registered."""
    settings = settings or get_settings()
    mcp = FastMCP(
        settings.server_name,
        host=settings.host,
        port=settings.port,
        stateless_http=settings.stateless_http,
        json_response=settings.json_response,
    )
    tools.register(mcp)
    return mcp


# Module-level instance so the MCP CLI / Inspector can discover it:
#   uv run mcp dev src/app/server.py
mcp = build_server()


def main() -> None:
    """Console entry point: dispatch on the configured transport."""
    settings = get_settings()

    if settings.transport == "streamable-http":
        _run_http(mcp, settings)
    else:
        mcp.run(transport="stdio")


def _run_http(mcp: FastMCP, settings: Settings) -> None:
    """Serve streamable-http, wrapping the app in bearer-token auth."""
    import uvicorn
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    app = mcp.streamable_http_app()
    # Probe target for k8s / Traefik; FastMCP only serves /mcp. The auth
    # middleware allowlists /health so probes work even with a token set.
    app.router.routes.append(
        Route("/health", lambda _r: JSONResponse({"status": "ok"}))
    )
    app.add_middleware(BearerAuthMiddleware, token=settings.auth_token)
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
