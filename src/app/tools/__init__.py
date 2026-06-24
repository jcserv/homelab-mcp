"""Single wiring point: register every tool/resource/prompt on the server."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.tools import example, home_assistant

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP


def register(mcp: FastMCP) -> None:
    """Register all integrations on the FastMCP instance.

    Add new integrations here: ``from app.tools import myservice`` then
    ``myservice.register(mcp)``.
    """
    example.register(mcp)
    home_assistant.register(mcp)
