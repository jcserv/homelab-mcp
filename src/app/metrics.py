"""Prometheus instrumentation + structured audit, in one place.

``instrument_tool`` times each tool call, increments Prometheus counters, and
emits a single JSON audit line to stdout (Loki picks it up). This folds the
§3.3 audit signal into instrumentation rather than carrying a separate module.
"""

from __future__ import annotations

import json
import sys
import time
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from app.registry import BackendHealth

# Dedicated registry so tests stay isolated from the global default.
REGISTRY = CollectorRegistry()

TOOL_CALLS = Counter(
    "mcp_tool_calls_total",
    "MCP tool invocations.",
    ["tool", "tier", "result"],
    registry=REGISTRY,
)
TOOL_LATENCY = Histogram(
    "mcp_tool_latency_seconds",
    "MCP tool call latency.",
    ["tool"],
    registry=REGISTRY,
)
BACKEND_UP = Gauge(
    "mcp_backend_up",
    "Backend health (1=up, 0=down).",
    ["backend"],
    registry=REGISTRY,
)
BACKEND_ERRORS = Counter(
    "mcp_backend_errors_total",
    "Backend errors observed.",
    ["backend"],
    registry=REGISTRY,
)

# Substrings that mark a key as secret-shaped; redacted in audit lines.
_SECRET_HINTS = ("token", "secret", "password", "authorization", "api_key", "apikey")


def _redact(key: str, value: object) -> object:
    lowered = key.lower()
    if any(hint in lowered for hint in _SECRET_HINTS):
        return "***"
    return value


@asynccontextmanager
async def instrument_tool(
    tool: str,
    tier: str,
    **audit: object,
) -> AsyncIterator[None]:
    """Time a tool call, count it, and emit one JSON audit line.

    Args:
        tool: Tool name.
        tier: Risk tier (READ / WRITE_SOFT / WRITE_HARD).
        **audit: Extra fields for the audit line (secret-shaped keys redacted).
    """
    start = time.perf_counter()
    result = "ok"
    try:
        yield
    except Exception:
        result = "error"
        raise
    finally:
        latency = time.perf_counter() - start
        TOOL_CALLS.labels(tool=tool, tier=tier, result=result).inc()
        TOOL_LATENCY.labels(tool=tool).observe(latency)
        line = {
            "tool": tool,
            "tier": tier,
            "result": result,
            "latency_ms": round(latency * 1000, 2),
            **{k: _redact(k, v) for k, v in audit.items()},
        }
        print(json.dumps(line), file=sys.stdout, flush=True)


def set_backend_health(health: dict[str, BackendHealth]) -> None:
    """Update the backend-up gauge from a health snapshot."""
    for name, status in health.items():
        BACKEND_UP.labels(backend=name).set(1 if status.up else 0)


def record_backend_error(backend: str) -> None:
    """Increment the error counter for a backend."""
    BACKEND_ERRORS.labels(backend=backend).inc()


def render() -> tuple[bytes, str]:
    """Render the Prometheus exposition payload + content type."""
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
