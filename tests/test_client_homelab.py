from __future__ import annotations

import httpx
import pytest
import respx

from app.clients.homelab import HomelabClient


@pytest.fixture
def client() -> HomelabClient:
    return HomelabClient("http://homelab.test", token="test-token")


async def test_get_status(
    client: HomelabClient, mock_homelab: respx.MockRouter
) -> None:
    mock_homelab.get("/status").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "demo",
                "healthy": True,
                "version": "1.2.3",
                "uptime_seconds": 42,
            },
        )
    )
    status = await client.get_status()
    assert status.name == "demo"
    assert status.healthy is True
    assert status.uptime_seconds == 42
    await client.aclose()


async def test_list_items_enabled_only(
    client: HomelabClient, mock_homelab: respx.MockRouter
) -> None:
    route = mock_homelab.get("/items", params={"enabled": "true"}).mock(
        return_value=httpx.Response(
            200, json=[{"id": "a", "title": "Alpha", "enabled": True}]
        )
    )
    items = await client.list_items(enabled_only=True)
    assert route.called
    assert [i.id for i in items] == ["a"]
    await client.aclose()


async def test_sends_bearer_token(
    client: HomelabClient, mock_homelab: respx.MockRouter
) -> None:
    route = mock_homelab.get("/status").mock(
        return_value=httpx.Response(
            200,
            json={"name": "x", "healthy": True, "version": "0", "uptime_seconds": 0},
        )
    )
    await client.get_status()
    assert route.calls.last.request.headers["authorization"] == "Bearer test-token"
    await client.aclose()


async def test_raises_on_error(
    client: HomelabClient, mock_homelab: respx.MockRouter
) -> None:
    mock_homelab.get("/status").mock(return_value=httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        await client.get_status()
    await client.aclose()
