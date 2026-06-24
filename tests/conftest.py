"""Shared fixtures: settings, FastMCP instance, respx-mocked HTTP."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import respx

from app.config import Settings
from app.server import build_server


@pytest.fixture
def settings() -> Settings:
    """Deterministic settings pointing at the mocked homelab service."""
    return Settings(
        transport="stdio",
        homelab_base_url="http://homelab.test",
        homelab_token="test-token",
        auth_token=None,
    )


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force env so tools' internal ``get_settings()`` matches the fixtures."""
    monkeypatch.setenv("APP_HOMELAB_BASE_URL", "http://homelab.test")
    monkeypatch.setenv("APP_HOMELAB_TOKEN", "test-token")
    monkeypatch.setenv("APP_HOME_ASSISTANT_BASE_URL", "http://ha.test")
    monkeypatch.setenv("APP_HOME_ASSISTANT_TOKEN", "test-token")
    monkeypatch.delenv("APP_HA_ENABLE_WRITES", raising=False)
    monkeypatch.delenv("APP_HA_ENABLE_UNLOCK", raising=False)
    monkeypatch.delenv("APP_AUTH_TOKEN", raising=False)


@pytest.fixture(autouse=True)
def _reset_ha_breaker() -> None:
    """Reset the shared HA breaker between tests so state can't bleed across."""
    from app.clients.home_assistant import reset_breaker

    reset_breaker()


@pytest.fixture
def server(settings: Settings):  # type: ignore[no-untyped-def]
    """A FastMCP server wired with the example integration."""
    return build_server(settings)


@pytest.fixture
def mock_homelab() -> Iterator[respx.MockRouter]:
    """respx router with the homelab service base URL pre-bound."""
    with respx.mock(base_url="http://homelab.test", assert_all_called=False) as router:
        yield router


@pytest.fixture
def mock_home_assistant() -> Iterator[respx.MockRouter]:
    """respx router with the Home Assistant base URL pre-bound."""
    with respx.mock(base_url="http://ha.test", assert_all_called=False) as router:
        yield router
