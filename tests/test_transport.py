from __future__ import annotations

import httpx
import pytest

from app.transport import (
    BackendUnavailableError,
    CircuitBreaker,
    build_async_client,
    call_guarded,
)


def test_build_async_client_sets_bearer_and_retries() -> None:
    client = build_async_client("http://x.test/", token="tok", timeout=5.0)
    assert client.headers["authorization"] == "Bearer tok"
    assert str(client.base_url) == "http://x.test"


def test_build_async_client_no_token() -> None:
    client = build_async_client("http://x.test")
    assert "authorization" not in client.headers


async def test_breaker_opens_after_n_failures() -> None:
    cb = CircuitBreaker(fail_max=3, reset_seconds=999)
    for _ in range(3):
        assert await cb.allow() is True
        await cb.record_failure()
    assert cb.state == "open"
    assert await cb.allow() is False


async def test_breaker_success_resets() -> None:
    cb = CircuitBreaker(fail_max=2, reset_seconds=999)
    await cb.record_failure()
    await cb.record_success()
    await cb.record_failure()
    assert cb.state == "closed"


async def test_breaker_half_open_recovery() -> None:
    cb = CircuitBreaker(fail_max=1, reset_seconds=0)
    await cb.record_failure()
    opened: str = cb.state
    assert opened == "open"
    # reset_seconds=0 -> next allow transitions to half-open probe.
    assert await cb.allow() is True
    probing: str = cb.state
    assert probing == "half-open"
    await cb.record_success()
    recovered: str = cb.state
    assert recovered == "closed"


async def test_breaker_half_open_failure_reopens() -> None:
    cb = CircuitBreaker(fail_max=1, reset_seconds=0)
    await cb.record_failure()
    assert await cb.allow() is True  # half-open
    await cb.record_failure()
    assert cb.state == "open"


async def test_call_guarded_runs_and_records_success() -> None:
    cb = CircuitBreaker(fail_max=2)

    async def ok() -> int:
        return 42

    assert await call_guarded(cb, ok) == 42
    assert cb.state == "closed"


async def test_call_guarded_records_failure() -> None:
    cb = CircuitBreaker(fail_max=1)

    async def boom() -> int:
        raise httpx.ConnectError("down")

    with pytest.raises(httpx.ConnectError):
        await call_guarded(cb, boom)
    assert cb.state == "open"


async def test_call_guarded_refuses_when_open() -> None:
    cb = CircuitBreaker(fail_max=1, reset_seconds=999)
    await cb.record_failure()

    async def ok() -> int:
        return 1

    with pytest.raises(BackendUnavailableError):
        await call_guarded(cb, ok)
