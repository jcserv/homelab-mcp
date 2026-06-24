"""Backend registry: a generic catalogue of integrations the server exposes.

Each integration registers a factory ``(Settings) -> Backend``. The registry
builds backends lazily, aggregates their health for ``/health`` + ``/metrics``,
and closes them on shutdown. Phase 0 framework, proven against Home Assistant.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from pydantic import BaseModel

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.config import Settings

logger = logging.getLogger(__name__)


class BackendHealth(BaseModel):
    """Health snapshot for a single backend."""

    name: str
    up: bool
    detail: str | None = None


@runtime_checkable
class Backend(Protocol):
    """A registered integration the server can health-check and close.

    Clients (e.g. ``HomeAssistantClient``) implement this so the registry can
    treat every integration uniformly.
    """

    name: str

    async def health(self) -> BackendHealth:
        """Return a current health snapshot."""
        ...

    async def aclose(self) -> None:
        """Release any held resources (HTTP pools, etc.)."""
        ...


class BackendRegistry:
    """Catalogue of backend factories, built lazily and cached by name."""

    def __init__(self) -> None:
        self._factories: dict[str, Callable[[Settings], Backend]] = {}
        self._instances: dict[str, Backend] = {}

    def register(self, factory: Callable[[Settings], Backend]) -> None:
        """Register a backend factory under the name its instance reports.

        The factory is invoked once (with settings) the first time the backend
        is requested; the resulting instance is cached.
        """
        # Build once to learn the backend's reported name, then cache the
        # instance so we don't discard it (construction is I/O-free).
        from app.config import get_settings

        instance = factory(get_settings())
        self._factories[instance.name] = factory
        self._instances[instance.name] = instance

    def get(self, name: str, settings: Settings | None = None) -> Backend:
        """Return the cached backend for ``name``, building it if needed."""
        if name not in self._instances:
            from app.config import get_settings

            factory = self._factories[name]
            self._instances[name] = factory(settings or get_settings())
        return self._instances[name]

    async def health_all(
        self, settings: Settings | None = None
    ) -> dict[str, BackendHealth]:
        """Health-check every registered backend, tolerating per-backend failure.

        A backend that raises is reported as ``up=False`` with the error in
        ``detail`` rather than failing the whole probe.
        """
        results: dict[str, BackendHealth] = {}
        for name in self._factories:
            try:
                results[name] = await self.get(name, settings).health()
            except Exception as exc:
                logger.warning("health check failed for %s: %s", name, exc)
                results[name] = BackendHealth(name=name, up=False, detail=str(exc))
        return results

    async def aclose_all(self) -> None:
        """Close every built backend, tolerating per-backend failure."""
        for name, instance in self._instances.items():
            try:
                await instance.aclose()
            except Exception as exc:
                logger.warning("aclose failed for %s: %s", name, exc)
        self._instances.clear()


registry = BackendRegistry()
