"""Home Assistant integration: read + gated write tools over the HA client.

Read tools are always on. Write tools are gated by ``APP_HA_ENABLE_WRITES``;
``lock.unlock`` additionally requires ``APP_HA_ENABLE_UNLOCK``. Each tool is
restricted to its domain and refuses off-domain ids before any HTTP call. Every
call is instrumented + audit-logged via ``metrics.instrument_tool``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

# Imported at runtime: FastMCP resolves these type hints when building schemas.
from mcp.server.fastmcp import Context, FastMCP  # noqa: TC002

from app import metrics
from app.clients.home_assistant import EntityState, HomeAssistantClient
from app.config import get_settings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.config import Settings


def _require_writes(settings: Settings) -> None:
    """Refuse if HA writes are globally disabled."""
    if not settings.ha_enable_writes:
        raise ValueError(
            "Home Assistant writes are disabled. Set APP_HA_ENABLE_WRITES=true "
            "to enable control tools."
        )


def _require_domain(entity_id: str, expected: str) -> None:
    """Refuse if ``entity_id`` is not in the ``expected`` domain."""
    if not entity_id.startswith(f"{expected}."):
        raise ValueError(
            f"Entity '{entity_id}' is not in the '{expected}' domain; this tool "
            f"only controls '{expected}.*' entities."
        )


def _require_unlock(settings: Settings, locked: bool) -> None:
    """Refuse an unlock request unless unlock is explicitly enabled."""
    if not locked and not settings.ha_enable_unlock:
        raise ValueError(
            "Unlocking is disabled. Set APP_HA_ENABLE_UNLOCK=true to allow lock.unlock."
        )


def register(mcp: FastMCP) -> None:
    """Attach the Home Assistant tools + resource to ``mcp``."""

    @mcp.tool()
    async def ha_list_entities(
        ctx: Context,  # type: ignore[type-arg]
        domain: str | None = None,
    ) -> list[EntityState]:
        """List Home Assistant entities, optionally filtered by domain.

        Use to resolve names like "living room lamp" to an id such as
        ``light.living_room_lamp``.

        Args:
            ctx: MCP request context (logging).
            domain: Restrict to one domain, e.g. ``light``, ``switch``, ``lock``.
        """
        async with metrics.instrument_tool("ha_list_entities", "READ", domain=domain):
            settings = get_settings()
            async with HomeAssistantClient.from_settings(settings) as client:
                states = await client.list_states(domain)
            await ctx.info(f"Returned {len(states)} entity state(s)")
            return states

    @mcp.tool()
    async def ha_get_state(
        ctx: Context,  # type: ignore[type-arg]
        entity_id: str,
    ) -> EntityState:
        """Get the current state of one entity (e.g. "is the door locked?").

        Args:
            ctx: MCP request context (logging).
            entity_id: Full entity id, e.g. ``lock.front_door``.
        """
        async with metrics.instrument_tool("ha_get_state", "READ", entity_id=entity_id):
            settings = get_settings()
            async with HomeAssistantClient.from_settings(settings) as client:
                state = await client.get_state(entity_id)
            await ctx.info(f"{entity_id} = {state.state}")
            return state

    @mcp.resource("ha://entities")
    async def entities_resource() -> list[EntityState]:
        """Snapshot of all light, switch, and lock states."""
        settings = get_settings()
        async with HomeAssistantClient.from_settings(settings) as client:
            states: list[EntityState] = []
            for domain in ("light", "switch", "lock"):
                states.extend(await client.list_states(domain))
        return states

    @mcp.tool()
    async def ha_set_light(
        ctx: Context,  # type: ignore[type-arg]
        entity_id: str,
        on: bool,
        brightness_pct: int | None = None,
    ) -> EntityState:
        """Turn a light on/off (optionally set brightness). Requires writes.

        Args:
            ctx: MCP request context (logging).
            entity_id: A ``light.*`` entity id.
            on: True to turn on, False to turn off.
            brightness_pct: Optional 0-100 brightness when turning on.
        """
        async with metrics.instrument_tool(
            "ha_set_light", "WRITE_SOFT", entity_id=entity_id, on=on
        ):
            settings = get_settings()
            _require_writes(settings)
            _require_domain(entity_id, "light")
            service = "turn_on" if on else "turn_off"
            data = (
                {"brightness_pct": brightness_pct}
                if on and brightness_pct is not None
                else None
            )
            async with HomeAssistantClient.from_settings(settings) as client:
                state = await client.call_service("light", service, entity_id, data)
            await ctx.info(f"{entity_id} -> {state.state}")
            return state

    @mcp.tool()
    async def ha_set_switch(
        ctx: Context,  # type: ignore[type-arg]
        entity_id: str,
        on: bool,
    ) -> EntityState:
        """Turn a switch on/off. Requires writes.

        Args:
            ctx: MCP request context (logging).
            entity_id: A ``switch.*`` entity id.
            on: True to turn on, False to turn off.
        """
        async with metrics.instrument_tool(
            "ha_set_switch", "WRITE_SOFT", entity_id=entity_id, on=on
        ):
            settings = get_settings()
            _require_writes(settings)
            _require_domain(entity_id, "switch")
            service = "turn_on" if on else "turn_off"
            async with HomeAssistantClient.from_settings(settings) as client:
                state = await client.call_service("switch", service, entity_id)
            await ctx.info(f"{entity_id} -> {state.state}")
            return state

    @mcp.tool()
    async def ha_lock(
        ctx: Context,  # type: ignore[type-arg]
        entity_id: str,
        locked: bool,
    ) -> EntityState:
        """Lock or unlock a lock. Requires writes; unlock needs its own opt-in.

        Args:
            ctx: MCP request context (logging).
            entity_id: A ``lock.*`` entity id.
            locked: True to lock, False to unlock (needs APP_HA_ENABLE_UNLOCK).
        """
        async with metrics.instrument_tool(
            "ha_lock", "WRITE_HARD", entity_id=entity_id, locked=locked
        ):
            settings = get_settings()
            _require_writes(settings)
            _require_domain(entity_id, "lock")
            _require_unlock(settings, locked)
            service = "lock" if locked else "unlock"
            async with HomeAssistantClient.from_settings(settings) as client:
                state = await client.call_service("lock", service, entity_id)
            await ctx.info(f"{entity_id} -> {state.state}")
            return state


__all__: Sequence[str] = ["register"]
