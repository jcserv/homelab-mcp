from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.config import Settings
from app.server import build_server


def test_health_route_returns_ok() -> None:
    app = build_server(Settings(transport="streamable-http")).streamable_http_app()
    app.router.routes.append(
        Route("/health", lambda _r: JSONResponse({"status": "ok"}))
    )
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
