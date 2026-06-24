from __future__ import annotations

import json

import pytest

from app import metrics
from app.registry import BackendHealth


async def test_instrument_tool_counts_ok(capsys: pytest.CaptureFixture[str]) -> None:
    before = metrics.REGISTRY.get_sample_value(
        "mcp_tool_calls_total",
        {"tool": "t_ok", "tier": "READ", "result": "ok"},
    )
    async with metrics.instrument_tool("t_ok", "READ", entity_id="light.x"):
        pass
    after = metrics.REGISTRY.get_sample_value(
        "mcp_tool_calls_total",
        {"tool": "t_ok", "tier": "READ", "result": "ok"},
    )
    assert (after or 0) == (before or 0) + 1

    line = json.loads(capsys.readouterr().out.strip())
    assert line["tool"] == "t_ok"
    assert line["result"] == "ok"
    assert "latency_ms" in line


async def test_instrument_tool_counts_error() -> None:
    with pytest.raises(ValueError, match="bad"):
        async with metrics.instrument_tool("t_err", "WRITE_SOFT"):
            raise ValueError("bad")
    val = metrics.REGISTRY.get_sample_value(
        "mcp_tool_calls_total",
        {"tool": "t_err", "tier": "WRITE_SOFT", "result": "error"},
    )
    assert (val or 0) >= 1


async def test_audit_redacts_secrets(capsys: pytest.CaptureFixture[str]) -> None:
    async with metrics.instrument_tool("t_redact", "READ", token="supersecret"):
        pass
    line = json.loads(capsys.readouterr().out.strip())
    assert line["token"] == "***"


def test_set_backend_health_updates_gauge() -> None:
    metrics.set_backend_health(
        {"ha": BackendHealth(name="ha", up=True)},
    )
    assert metrics.REGISTRY.get_sample_value("mcp_backend_up", {"backend": "ha"}) == 1.0
    metrics.set_backend_health({"ha": BackendHealth(name="ha", up=False)})
    assert metrics.REGISTRY.get_sample_value("mcp_backend_up", {"backend": "ha"}) == 0.0


def test_render_returns_prometheus_text() -> None:
    payload, content_type = metrics.render()
    assert b"mcp_tool_calls_total" in payload
    assert "text/plain" in content_type
