"""FastMCP server: build, register tools, pick transport at runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp.server.fastmcp import FastMCP

from app import tools
from app.auth import BearerAuthMiddleware
from app.clients.home_assistant import HomeAssistantClient
from app.config import Settings, get_settings
from app.registry import registry

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.applications import Starlette
    from starlette.requests import Request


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
    registry.register("home_assistant", HomeAssistantClient.from_settings)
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


def add_observability_routes(app: Starlette, settings: Settings) -> None:
    """Append /health + /metrics to ``app`` and wire backend shutdown cleanup.

    FastMCP only serves /mcp; the auth middleware allowlists both of these so
    they work even when a bearer token is configured. Also registers a shutdown
    handler that closes pooled backend clients.
    """
    from starlette.responses import JSONResponse, Response
    from starlette.routing import Route

    from app import metrics

    async def _health(_r: Request) -> JSONResponse:
        # Aggregate backend health, feed the gauge, and report it inline so
        # one probe surfaces both liveness and per-backend reachability.
        # `detail` (which may carry raw exception text) is logged in health_all
        # but kept out of this unauthenticated body to avoid leaking internals.
        health = await registry.health_all(settings)
        metrics.set_backend_health(health)
        backends = {n: {"name": h.name, "up": h.up} for n, h in health.items()}
        return JSONResponse({"status": "ok", "backends": backends})

    async def _metrics(_r: Request) -> Response:
        payload, content_type = metrics.render()
        return Response(payload, media_type=content_type)

    app.router.routes.append(Route("/health", _health))
    app.router.routes.append(Route("/metrics", _metrics))

    # Close pooled backend clients (e.g. the registry's cached HA instance) on
    # shutdown so we don't leak connections across process lifecycles. Starlette
    # 1.x has no add_event_handler, so we wrap the app's existing lifespan and
    # run cleanup after it tears down.
    import contextlib

    inner_lifespan = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def _lifespan(app: Starlette) -> AsyncIterator[None]:
        async with inner_lifespan(app):
            yield
        await registry.aclose_all()

    app.router.lifespan_context = _lifespan


def _run_http(mcp: FastMCP, settings: Settings) -> None:
    """Serve streamable-http, wrapping the app in bearer-token auth."""
    import uvicorn

    app = mcp.streamable_http_app()
    add_observability_routes(app, settings)
    app.add_middleware(BearerAuthMiddleware, token=settings.auth_token)
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
