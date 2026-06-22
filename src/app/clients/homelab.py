"""Typed async client for a generic homelab service.

Copy-me pattern: one client module per real integration. Wrap ``httpx``,
return Pydantic models (never raw dicts) so tools get structured output and
mypy can check the call sites.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self

import httpx
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from types import TracebackType

    from app.config import Settings


class ServiceStatus(BaseModel):
    """Health/status snapshot returned by the homelab service."""

    name: str
    healthy: bool
    version: str
    uptime_seconds: int = Field(ge=0)


class ServiceItem(BaseModel):
    """A single domain object exposed by the service."""

    id: str
    title: str
    enabled: bool = True


class HomelabClient:
    """Async HTTP client for the example homelab service.

    Use as an async context manager so the underlying connection pool is
    closed deterministically::

        async with HomelabClient.from_settings(settings) as client:
            status = await client.get_status()
    """

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(10.0),
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        """Build a client from application settings."""
        return cls(settings.homelab_base_url, token=settings.homelab_token)

    async def get_status(self) -> ServiceStatus:
        """Fetch the service health/status snapshot."""
        response = await self._client.get("/status")
        response.raise_for_status()
        return ServiceStatus.model_validate(response.json())

    async def list_items(self, *, enabled_only: bool = False) -> list[ServiceItem]:
        """List domain items, optionally filtering to enabled ones."""
        params = {"enabled": "true"} if enabled_only else None
        response = await self._client.get("/items", params=params)
        response.raise_for_status()
        return [ServiceItem.model_validate(row) for row in response.json()]

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool."""
        await self._client.aclose()

    async def __aenter__(self) -> Self:
        """Enter the async context, returning ``self``."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Exit the async context, closing the connection pool."""
        await self.aclose()
