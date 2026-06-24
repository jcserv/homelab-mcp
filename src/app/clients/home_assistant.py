"""Typed async client for Home Assistant's REST API.

Per §2.3 HA is a rarely-used service API → per-call client (no lifespan pool).
Built via ``transport.build_async_client`` and guarded by a ``CircuitBreaker``
so an unreachable HA fails fast instead of hanging the agent. Implements the
``Backend`` protocol so the registry can health-check and close it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self

from pydantic import BaseModel, Field

from app import transport
from app.registry import BackendHealth

if TYPE_CHECKING:
    from types import TracebackType

    import httpx

    from app.config import Settings


class EntityState(BaseModel):
    """State snapshot for a single Home Assistant entity."""

    entity_id: str
    state: str
    friendly_name: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def domain(self) -> str:
        """The entity domain, derived from the id prefix (e.g. ``light``)."""
        return self.entity_id.split(".", 1)[0]

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> Self:
        """Build from a raw ``/api/states`` entry."""
        attributes = payload.get("attributes") or {}
        return cls(
            entity_id=payload["entity_id"],
            state=payload["state"],
            friendly_name=attributes.get("friendly_name"),
            attributes=attributes,
        )


# One persistent breaker shared by every per-call client (and the registry's
# cached instance). The breaker is pure state (counters + a timestamp), so
# sharing it costs nothing yet lets failures accumulate across calls — without
# it, the per-call clients built in the tool path would each get a fresh breaker
# that can never trip. Unifying it also means a failing /health probe fast-fails
# subsequent tool calls.
_SHARED_BREAKER = transport.CircuitBreaker()


def reset_breaker() -> None:
    """Reset the shared HA breaker (used by tests for isolation)."""
    _SHARED_BREAKER.reset()


class HomeAssistantClient:
    """Async client for the Home Assistant REST API (Backend protocol)."""

    name = "home_assistant"

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        client: httpx.AsyncClient | None = None,
        breaker: transport.CircuitBreaker | None = None,
    ) -> None:
        self._client = client or transport.build_async_client(base_url, token=token)
        self._breaker = breaker or transport.CircuitBreaker()

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        """Build a client from application settings.

        Wires in the module-level shared breaker so per-call clients (the tool
        path) accumulate failure state across calls instead of resetting it.
        """
        return cls(
            settings.home_assistant_base_url,
            token=settings.home_assistant_token,
            breaker=_SHARED_BREAKER,
        )

    async def _request(
        self, method: str, url: str, *, json: Any | None = None
    ) -> httpx.Response:
        """Route a request through the breaker, raising on 4xx/5xx.

        ``raise_for_status`` runs *inside* the guard so an error status counts
        as a breaker failure (otherwise httpx treats a 503 as a success).
        """

        async def do() -> httpx.Response:
            response = await self._client.request(method, url, json=json)
            response.raise_for_status()
            return response

        return await transport.call_guarded(self._breaker, do)

    async def health(self) -> BackendHealth:
        """Probe ``GET /api/`` (HA's liveness endpoint)."""
        try:
            await self._request("GET", "/api/")
        except Exception as exc:
            return BackendHealth(name=self.name, up=False, detail=str(exc))
        return BackendHealth(name=self.name, up=True)

    async def get_state(self, entity_id: str) -> EntityState:
        """Fetch the current state of one entity."""
        response = await self._request("GET", f"/api/states/{entity_id}")
        return EntityState.from_api(response.json())

    async def list_states(self, domain: str | None = None) -> list[EntityState]:
        """List all entity states, optionally filtered to one domain."""
        response = await self._request("GET", "/api/states")
        states = [EntityState.from_api(row) for row in response.json()]
        if domain is not None:
            prefix = f"{domain}."
            states = [s for s in states if s.entity_id.startswith(prefix)]
        return states

    async def call_service(
        self,
        domain: str,
        service: str,
        entity_id: str,
        data: dict[str, Any] | None = None,
    ) -> EntityState:
        """Call ``{domain}.{service}`` on an entity, then re-read its state."""
        body: dict[str, Any] = {"entity_id": entity_id, **(data or {})}
        await self._request("POST", f"/api/services/{domain}/{service}", json=body)
        return await self.get_state(entity_id)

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
