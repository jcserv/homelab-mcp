# Adding an integration

Each integration = a **typed client** + **tools/resources/prompts** + **tests**.
The `homelab` example is the copy-me pattern. Four steps.

## 1. Client — `src/app/clients/<svc>.py`

Wrap `httpx`, return Pydantic models (never raw dicts → structured output + mypy
coverage). Build from `Settings`. Use as an async context manager.

```python
class MyClient:
    def __init__(self, base_url: str, *, token: str | None = None,
                 client: httpx.AsyncClient | None = None) -> None:
        ...

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        return cls(settings.myservice_base_url, token=settings.myservice_token)

    async def get_thing(self) -> Thing:
        resp = await self._client.get("/thing")
        resp.raise_for_status()
        return Thing.model_validate(resp.json())
```

Add its config to `src/app/config.py` (`myservice_base_url`, `myservice_token`)
and document the env vars in `.env.example`.

## 2. Tools — `src/app/tools/<svc>.py`

Expose a `register(mcp)` that defines `@mcp.tool()` / `@mcp.resource()` /
`@mcp.prompt()`. Take `ctx: Context` for logging/progress. Return Pydantic
models for structured output.

```python
def register(mcp: FastMCP) -> None:
    @mcp.tool()
    async def get_thing(ctx: Context) -> Thing:
        async with MyClient.from_settings(get_settings()) as client:
            return await client.get_thing()
```

## 3. Wire it — `src/app/tools/__init__.py`

```python
from app.tools import myservice
def register(mcp: FastMCP) -> None:
    example.register(mcp)
    myservice.register(mcp)   # <-- add
```

## 4. Tests — `tests/`

- `respx`-mock the client (`tests/test_client_homelab.py`).
- Drive tools via the in-memory client session
  (`tests/test_tools_example.py`).

Run `make check`. Coverage must stay above the `--cov-fail-under` threshold in
`pyproject.toml`.
