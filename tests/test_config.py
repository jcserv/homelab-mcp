from __future__ import annotations

import pytest

from app.config import Settings


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_AUTH_TOKEN", raising=False)
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.transport == "stdio"
    assert s.port == 8000
    assert s.auth_enabled is False


def test_auth_enabled_when_token_set() -> None:
    s = Settings(_env_file=None, auth_token="secret")  # type: ignore[call-arg]
    assert s.auth_enabled is True


def test_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("APP_PORT", "9999")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.transport == "streamable-http"
    assert s.port == 9999
