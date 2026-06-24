"""Shared HTTP resilience: client construction + circuit breaker.

The one place ``httpx.AsyncClient`` is built (connect retries, timeout, bearer)
and the one place requests are guarded by a circuit breaker so an unreachable
backend fails fast (``BackendUnavailableError``) instead of hanging the agent.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Literal

import httpx

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

BreakerState = Literal["closed", "open", "half-open"]


class BackendUnavailableError(Exception):
    """Raised when a request is refused because the circuit is open."""


def build_async_client(
    base_url: str,
    *,
    token: str | None = None,
    timeout: float = 10.0,
) -> httpx.AsyncClient:
    """Build an ``httpx.AsyncClient`` with standard resilience knobs.

    Stamps every client with connect retries, a uniform timeout, and a bearer
    header when a token is supplied. The single client-construction site.
    """
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        headers=headers,
        timeout=httpx.Timeout(timeout),
        transport=httpx.AsyncHTTPTransport(retries=2),
    )


class CircuitBreaker:
    """Async-safe circuit breaker.

    Opens after ``fail_max`` consecutive failures; refuses requests while open;
    after ``reset_seconds`` allows a single half-open probe whose outcome either
    closes the circuit (success) or re-opens it (failure).
    """

    def __init__(self, *, fail_max: int = 5, reset_seconds: float = 30.0) -> None:
        self._fail_max = fail_max
        self._reset_seconds = reset_seconds
        self._failures = 0
        self._opened_at: float | None = None
        self._state: BreakerState = "closed"
        self._lock = asyncio.Lock()

    @property
    def state(self) -> BreakerState:
        """Current breaker state (does not advance time)."""
        return self._state

    async def allow(self) -> bool:
        """Return whether a request may proceed, advancing half-open timing."""
        async with self._lock:
            if self._state == "open":
                assert self._opened_at is not None
                if time.monotonic() - self._opened_at >= self._reset_seconds:
                    self._state = "half-open"
                    return True
                return False
            return True

    async def record_success(self) -> None:
        """Record a success: close the circuit and reset counters."""
        async with self._lock:
            self._failures = 0
            self._opened_at = None
            self._state = "closed"

    def reset(self) -> None:
        """Force the breaker back to a clean closed state.

        Synchronous (no await) so it can run from non-async setup/teardown such
        as test fixtures. Safe because it only assigns plain fields.
        """
        self._failures = 0
        self._opened_at = None
        self._state = "closed"

    async def record_failure(self) -> None:
        """Record a failure: count toward (or trip) the open threshold."""
        async with self._lock:
            if self._state == "half-open":
                self._open()
                return
            self._failures += 1
            if self._failures >= self._fail_max:
                self._open()

    def _open(self) -> None:
        self._state = "open"
        self._opened_at = time.monotonic()


async def call_guarded[T](
    breaker: CircuitBreaker,
    coro_factory: Callable[[], Awaitable[T]],
) -> T:
    """Run a request through the breaker: refuse if open, record the outcome.

    Args:
        breaker: The circuit breaker guarding the backend.
        coro_factory: Zero-arg callable returning the request coroutine. A
            factory (not a coroutine) so we never create a coroutine we then
            refuse to await.

    Raises:
        BackendUnavailableError: When the circuit is open.
    """
    if not await breaker.allow():
        raise BackendUnavailableError("circuit open: backend unavailable")
    try:
        result = await coro_factory()
    except Exception:
        await breaker.record_failure()
        raise
    await breaker.record_success()
    return result
