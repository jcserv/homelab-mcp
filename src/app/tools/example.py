"""Example integration: tool + resource + prompt over the homelab client.

This is the copy-me unit. For a real service: clone this file, swap the client
and the domain models, then register it in ``app/tools/__init__.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

# Imported at runtime: FastMCP resolves these type hints when building schemas.
from mcp.server.fastmcp import Context, FastMCP  # noqa: TC002

from app.clients.homelab import HomelabClient, ServiceItem, ServiceStatus
from app.config import get_settings

if TYPE_CHECKING:
    from collections.abc import Sequence


def register(mcp: FastMCP) -> None:
    """Attach the example tool, resource, and prompt to ``mcp``."""

    @mcp.tool()
    async def homelab_status(ctx: Context) -> ServiceStatus:  # type: ignore[type-arg]
        """Return the health/status of the example homelab service.

        Returns a structured ``ServiceStatus`` so MCP clients receive typed
        output rather than free text.
        """
        settings = get_settings()
        await ctx.info("Querying homelab service status")
        async with HomelabClient.from_settings(settings) as client:
            status = await client.get_status()
        await ctx.info(f"Service '{status.name}' healthy={status.healthy}")
        return status

    @mcp.tool()
    async def homelab_items(
        ctx: Context,  # type: ignore[type-arg]
        enabled_only: bool = False,
    ) -> list[ServiceItem]:
        """List items from the homelab service.

        Args:
            ctx: MCP request context (logging / progress).
            enabled_only: When true, only return enabled items.
        """
        settings = get_settings()
        async with HomelabClient.from_settings(settings) as client:
            items = await client.list_items(enabled_only=enabled_only)
        await ctx.report_progress(progress=1.0, total=1.0)
        await ctx.info(f"Returned {len(items)} item(s)")
        return items

    @mcp.resource("homelab://status")
    async def status_resource() -> ServiceStatus:
        """Expose the homelab status as a readable MCP resource."""
        settings = get_settings()
        async with HomelabClient.from_settings(settings) as client:
            return await client.get_status()

    @mcp.prompt()
    def triage_homelab(symptom: str = "service is slow") -> str:
        """Generate a triage prompt for investigating a homelab issue."""
        return (
            "You are an SRE for a homelab. Use the `homelab_status` and "
            "`homelab_items` tools to investigate the following symptom, then "
            f"propose concrete next steps.\n\nSymptom: {symptom}"
        )


__all__: Sequence[str] = ["register"]
