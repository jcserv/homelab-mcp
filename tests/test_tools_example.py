from __future__ import annotations

import httpx
import respx
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import (
    create_connected_server_and_client_session as client_session,
)
from pydantic import AnyUrl

_STATUS = {"name": "demo", "healthy": True, "version": "1.2.3", "uptime_seconds": 7}


async def test_list_tools(server: FastMCP) -> None:
    async with client_session(server._mcp_server) as client:
        result = await client.list_tools()
    names = {t.name for t in result.tools}
    assert {"homelab_status", "homelab_items"} <= names


async def test_call_homelab_status(
    server: FastMCP, mock_homelab: respx.MockRouter
) -> None:
    mock_homelab.get("/status").mock(return_value=httpx.Response(200, json=_STATUS))
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool("homelab_status", {})
    assert result.isError is False
    assert result.structuredContent is not None
    assert result.structuredContent["name"] == "demo"
    assert result.structuredContent["healthy"] is True


async def test_call_homelab_items(
    server: FastMCP, mock_homelab: respx.MockRouter
) -> None:
    mock_homelab.get("/items").mock(
        return_value=httpx.Response(
            200, json=[{"id": "a", "title": "Alpha", "enabled": True}]
        )
    )
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool("homelab_items", {"enabled_only": False})
    assert result.isError is False
    assert result.structuredContent is not None
    assert result.structuredContent["result"][0]["id"] == "a"


async def test_read_status_resource(
    server: FastMCP, mock_homelab: respx.MockRouter
) -> None:
    mock_homelab.get("/status").mock(return_value=httpx.Response(200, json=_STATUS))
    async with client_session(server._mcp_server) as client:
        result = await client.read_resource(AnyUrl("homelab://status"))
    assert result.contents
    assert "demo" in result.contents[0].text  # type: ignore[union-attr]


async def test_get_prompt(server: FastMCP) -> None:
    async with client_session(server._mcp_server) as client:
        result = await client.get_prompt("triage_homelab", {"symptom": "disk full"})
    assert "disk full" in result.messages[0].content.text  # type: ignore[union-attr]
