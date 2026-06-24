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
    reg.register("alpha", _factory(backend))
    assert reg.get("alpha") is backend


async def test_register_does_not_build_until_get() -> None:
    reg = BackendRegistry()
    built = False

    def make(_settings: Settings) -> Backend:
        nonlocal built
        built = True
        return FakeBackend("lazy")

    reg.register("lazy", make)
    assert built is False  # registration must not build
    reg.get("lazy")
    assert built is True  # first get builds


async def test_health_all_aggregates() -> None:
    reg = BackendRegistry()
    reg.register("up", _factory(FakeBackend("up", up=True)))
    reg.register("down", _factory(FakeBackend("down", up=False)))
    health = await reg.health_all()
    assert health["up"].up is True
    assert health["down"].up is False


async def test_health_all_tolerates_failure() -> None:
    reg = BackendRegistry()
    reg.register("bad", _factory(FakeBackend("bad", raises=True)))
    health = await reg.health_all()
    assert health["bad"].up is False
    assert health["bad"].detail is not None


async def test_aclose_all() -> None:
    reg = BackendRegistry()
    backend = FakeBackend("alpha")
    reg.register("alpha", _factory(backend))
    reg.get("alpha")
    await reg.aclose_all()
    assert backend.closed is True


async def test_aclose_all_tolerates_failure() -> None:
    class Boom(FakeBackend):
        async def aclose(self) -> None:
            raise RuntimeError("nope")

    reg = BackendRegistry()
    reg.register("x", _factory(Boom("x")))
    await reg.aclose_all()  # must not raise


def test_protocol_runtime_checkable() -> None:
    assert isinstance(FakeBackend("a"), Backend)


def test_get_missing_raises() -> None:
    reg = BackendRegistry()
    with pytest.raises(KeyError):
        reg.get("nope")
