from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.auth import BearerAuthMiddleware


def _app(token: str | None) -> TestClient:
    async def ok(_request: object) -> PlainTextResponse:
        return PlainTextResponse("ok")

    app = Starlette(
        routes=[Route("/mcp", ok), Route("/health", ok), Route("/metrics", ok)]
    )
    app.add_middleware(BearerAuthMiddleware, token=token)
    return TestClient(app)


def test_noop_when_token_unset() -> None:
    client = _app(None)
    assert client.get("/mcp").status_code == 200


def test_missing_header_rejected() -> None:
    client = _app("secret")
    assert client.get("/mcp").status_code == 401


def test_wrong_token_rejected() -> None:
    client = _app("secret")
    resp = client.get("/mcp", headers={"Authorization": "Bearer nope"})
    assert resp.status_code == 401


def test_wrong_scheme_rejected() -> None:
    client = _app("secret")
    resp = client.get("/mcp", headers={"Authorization": "Basic secret"})
    assert resp.status_code == 401


@pytest.mark.parametrize("header", ["Bearer secret", "bearer secret"])
def test_correct_token_accepted(header: str) -> None:
    client = _app("secret")
    resp = client.get("/mcp", headers={"Authorization": header})
    assert resp.status_code == 200


def test_health_bypasses_auth() -> None:
    client = _app("secret")
    assert client.get("/health").status_code == 200


def test_metrics_bypasses_auth() -> None:
    client = _app("secret")
    assert client.get("/metrics").status_code == 200
