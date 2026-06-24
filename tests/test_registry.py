from __future__ import annotations

import pytest

from app.config import Settings
from app.registry import Backend, BackendHealth, BackendRegistry


class FakeBackend:
    def __init__(self, name: str, *, up: bool = True, raises: bool = False) -> None:
        self.name = name
        self._up = up
        self._raises = raises
        self.closed = False

    async def health(self) -> BackendHealth:
        if self._raises:
            raise RuntimeError("boom")
        return BackendHealth(name=self.name, up=self._up)

    async def aclose(self) -> None:
        self.closed = True


def _factory(backend: FakeBackend):  # type: ignore[no-untyped-def]
    def make(_settings: Settings) -> Backend:
        return backend

    return make


async def test_register_and_get() -> None:
    reg = BackendRegistry()
    backend = FakeBackend("alpha")
    reg.register(_factory(backend))
    assert reg.get("alpha") is backend


async def test_health_all_aggregates() -> None:
    reg = BackendRegistry()
    reg.register(_factory(FakeBackend("up", up=True)))
    reg.register(_factory(FakeBackend("down", up=False)))
    health = await reg.health_all()
    assert health["up"].up is True
    assert health["down"].up is False


async def test_health_all_tolerates_failure() -> None:
    reg = BackendRegistry()
    reg.register(_factory(FakeBackend("bad", raises=True)))
    health = await reg.health_all()
    assert health["bad"].up is False
    assert health["bad"].detail is not None


async def test_aclose_all() -> None:
    reg = BackendRegistry()
    backend = FakeBackend("alpha")
    reg.register(_factory(backend))
    reg.get("alpha")
    await reg.aclose_all()
    assert backend.closed is True


async def test_aclose_all_tolerates_failure() -> None:
    class Boom(FakeBackend):
        async def aclose(self) -> None:
            raise RuntimeError("nope")

    reg = BackendRegistry()
    reg.register(_factory(Boom("x")))
    await reg.aclose_all()  # must not raise


def test_protocol_runtime_checkable() -> None:
    assert isinstance(FakeBackend("a"), Backend)


def test_get_missing_raises() -> None:
    reg = BackendRegistry()
    with pytest.raises(KeyError):
        reg.get("nope")
