from __future__ import annotations

import httpx
import pytest
import respx
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import (
    create_connected_server_and_client_session as client_session,
)

_LOCK = {
    "entity_id": "lock.front_door",
    "state": "locked",
    "attributes": {"friendly_name": "Front Door"},
}
_LAMP = {
    "entity_id": "light.lamp",
    "state": "on",
    "attributes": {"friendly_name": "Lamp"},
}


async def test_list_tools(server: FastMCP) -> None:
    async with client_session(server._mcp_server) as client:
        result = await client.list_tools()
    names = {t.name for t in result.tools}
    assert {
        "ha_list_entities",
        "ha_get_state",
        "ha_set_light",
        "ha_set_switch",
        "ha_lock",
    } <= names


async def test_ha_get_state(
    server: FastMCP, mock_home_assistant: respx.MockRouter
) -> None:
    mock_home_assistant.get("/api/states/lock.front_door").mock(
        return_value=httpx.Response(200, json=_LOCK)
    )
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool(
            "ha_get_state", {"entity_id": "lock.front_door"}
        )
    assert result.isError is False
    assert result.structuredContent is not None
    assert result.structuredContent["state"] == "locked"


async def test_ha_list_entities(
    server: FastMCP, mock_home_assistant: respx.MockRouter
) -> None:
    mock_home_assistant.get("/api/states").mock(
        return_value=httpx.Response(200, json=[_LAMP])
    )
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool("ha_list_entities", {"domain": "light"})
    assert result.isError is False
    assert result.structuredContent is not None
    assert result.structuredContent["result"][0]["entity_id"] == "light.lamp"


async def test_ha_set_light_works_when_enabled(
    server: FastMCP,
    mock_home_assistant: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_HA_ENABLE_WRITES", "true")
    mock_home_assistant.post("/api/services/light/turn_on").mock(
        return_value=httpx.Response(200, json=[])
    )
    mock_home_assistant.get("/api/states/light.lamp").mock(
        return_value=httpx.Response(200, json=_LAMP)
    )
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool(
            "ha_set_light", {"entity_id": "light.lamp", "on": True}
        )
    assert result.isError is False
    assert result.structuredContent is not None
    assert result.structuredContent["state"] == "on"


async def test_write_refused_when_disabled(server: FastMCP) -> None:
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool(
            "ha_set_light", {"entity_id": "light.lamp", "on": True}
        )
    assert result.isError is True
    assert "disabled" in result.content[0].text  # type: ignore[union-attr]


async def test_unlock_refused_without_unlock_flag(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_HA_ENABLE_WRITES", "true")
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool(
            "ha_lock", {"entity_id": "lock.front_door", "locked": False}
        )
    assert result.isError is True
    assert "Unlocking is disabled" in result.content[0].text  # type: ignore[union-attr]


async def test_lock_works_with_writes(
    server: FastMCP,
    mock_home_assistant: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_HA_ENABLE_WRITES", "true")
    mock_home_assistant.post("/api/services/lock/lock").mock(
        return_value=httpx.Response(200, json=[])
    )
    mock_home_assistant.get("/api/states/lock.front_door").mock(
        return_value=httpx.Response(200, json=_LOCK)
    )
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool(
            "ha_lock", {"entity_id": "lock.front_door", "locked": True}
        )
    assert result.isError is False


async def test_domain_mismatch_refused(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_HA_ENABLE_WRITES", "true")
    async with client_session(server._mcp_server) as client:
        result = await client.call_tool(
            "ha_set_light", {"entity_id": "switch.x", "on": True}
        )
    assert result.isError is True
    assert "domain" in result.content[0].text  # type: ignore[union-attr]
