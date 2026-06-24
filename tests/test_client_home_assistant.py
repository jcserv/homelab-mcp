from __future__ import annotations

import httpx
import pytest
import respx

from app.clients.home_assistant import HomeAssistantClient
from app.transport import CircuitBreaker


@pytest.fixture
def client() -> HomeAssistantClient:
    return HomeAssistantClient(
        "http://ha.test",
        token="test-token",
        breaker=CircuitBreaker(fail_max=2, reset_seconds=999),
    )


def _state(entity_id: str, state: str, name: str) -> dict[str, object]:
    return {
        "entity_id": entity_id,
        "state": state,
        "attributes": {"friendly_name": name},
    }


async def test_get_state(
    client: HomeAssistantClient, mock_home_assistant: respx.MockRouter
) -> None:
    mock_home_assistant.get("/api/states/lock.front_door").mock(
        return_value=httpx.Response(
            200, json=_state("lock.front_door", "locked", "Front Door")
        )
    )
    state = await client.get_state("lock.front_door")
    assert state.state == "locked"
    assert state.friendly_name == "Front Door"
    assert state.domain == "lock"
    await client.aclose()


async def test_list_states_filters_domain(
    client: HomeAssistantClient, mock_home_assistant: respx.MockRouter
) -> None:
    mock_home_assistant.get("/api/states").mock(
        return_value=httpx.Response(
            200,
            json=[
                _state("light.lamp", "on", "Lamp"),
                _state("switch.fan", "off", "Fan"),
            ],
        )
    )
    states = await client.list_states("light")
    assert [s.entity_id for s in states] == ["light.lamp"]
    await client.aclose()


async def test_call_service_posts_and_rereads(
    client: HomeAssistantClient, mock_home_assistant: respx.MockRouter
) -> None:
    post = mock_home_assistant.post("/api/services/light/turn_on").mock(
        return_value=httpx.Response(200, json=[])
    )
    mock_home_assistant.get("/api/states/light.lamp").mock(
        return_value=httpx.Response(200, json=_state("light.lamp", "on", "Lamp"))
    )
    state = await client.call_service(
        "light", "turn_on", "light.lamp", {"brightness_pct": 50}
    )
    assert post.called
    body = post.calls.last.request.content
    assert b"light.lamp" in body
    assert b"brightness_pct" in body
    assert state.state == "on"
    await client.aclose()


async def test_sends_bearer_token(
    client: HomeAssistantClient, mock_home_assistant: respx.MockRouter
) -> None:
    route = mock_home_assistant.get("/api/states/light.lamp").mock(
        return_value=httpx.Response(200, json=_state("light.lamp", "on", "Lamp"))
    )
    await client.get_state("light.lamp")
    assert route.calls.last.request.headers["authorization"] == "Bearer test-token"
    await client.aclose()


async def test_health_ok(
    client: HomeAssistantClient, mock_home_assistant: respx.MockRouter
) -> None:
    mock_home_assistant.get("/api/").mock(
        return_value=httpx.Response(200, json={"message": "API running."})
    )
    health = await client.health()
    assert health.up is True
    await client.aclose()


async def test_health_down(
    client: HomeAssistantClient, mock_home_assistant: respx.MockRouter
) -> None:
    mock_home_assistant.get("/api/").mock(return_value=httpx.Response(500))
    health = await client.health()
    assert health.up is False
    assert health.detail is not None
    await client.aclose()


async def test_raises_on_5xx(
    client: HomeAssistantClient, mock_home_assistant: respx.MockRouter
) -> None:
    mock_home_assistant.get("/api/states/light.lamp").mock(
        return_value=httpx.Response(503)
    )
    with pytest.raises(httpx.HTTPStatusError):
        await client.get_state("light.lamp")
    await client.aclose()


def test_from_api_handles_missing_attributes() -> None:
    from app.clients.home_assistant import EntityState

    state = EntityState.from_api({"entity_id": "light.x", "state": "on"})
    assert state.attributes == {}
    assert state.friendly_name is None
    assert state.domain == "light"


async def test_circuit_opens_after_repeated_5xx(
    client: HomeAssistantClient, mock_home_assistant: respx.MockRouter
) -> None:
    mock_home_assistant.get("/api/states/light.lamp").mock(
        return_value=httpx.Response(503)
    )
    for _ in range(2):
        with pytest.raises(httpx.HTTPStatusError):
            await client.get_state("light.lamp")
    # Circuit now open -> fails fast without HTTP.
    from app.transport import BackendUnavailableError

    with pytest.raises(BackendUnavailableError):
        await client.get_state("light.lamp")
    await client.aclose()
