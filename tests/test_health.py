from __future__ import annotations

import httpx
import respx
from starlette.testclient import TestClient

from app.config import Settings
from app.server import add_observability_routes, build_server


def _client(settings: Settings) -> TestClient:
    app = build_server(settings).streamable_http_app()
    add_observability_routes(app, settings)
    return TestClient(app)


def test_health_reports_backends(mock_home_assistant: respx.MockRouter) -> None:
    mock_home_assistant.get("/api/").mock(
        return_value=httpx.Response(200, json={"message": "API running."})
    )
    settings = Settings(
        transport="streamable-http",
        home_assistant_base_url="http://ha.test",
        home_assistant_token="test-token",
    )
    resp = _client(settings).get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["backends"]["home_assistant"]["up"] is True


def test_health_tolerates_down_backend(
    mock_home_assistant: respx.MockRouter,
) -> None:
    mock_home_assistant.get("/api/").mock(return_value=httpx.Response(500))
    settings = Settings(
        transport="streamable-http",
        home_assistant_base_url="http://ha.test",
        home_assistant_token="test-token",
    )
    resp = _client(settings).get("/health")
    assert resp.status_code == 200
    assert resp.json()["backends"]["home_assistant"]["up"] is False


def test_metrics_endpoint_returns_prometheus_text() -> None:
    settings = Settings(transport="streamable-http")
    resp = _client(settings).get("/metrics")
    assert resp.status_code == 200
    assert "mcp_tool_calls_total" in resp.text
