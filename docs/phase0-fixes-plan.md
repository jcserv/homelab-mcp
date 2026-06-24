# Phase 0 — Fix Plan (PR #1 review follow-up)

Addresses findings in `.github/pr/pr_review_1.md`. Ordered by dependency; each
step lists target files, the change, and its regression test. Effort is rough
(S < 30min, M < 1h).

Guiding constraint: keep the §2.3 decision — Home Assistant uses **per-call
clients, no connection pool**. The breaker is pure state (counters + timestamp),
so it can be shared across per-call clients without holding any resource.

---

## Step 1 — Make the circuit breaker persist across tool calls  🔴 CRITICAL  (M)

**Root cause**: `tools/home_assistant.py` builds `HomeAssistantClient.from_settings()`
per call → `from_settings` → `__init__` → a fresh `CircuitBreaker()` every time
(`clients/home_assistant.py:64-65`). Verified: 10 consecutive 503s across 10
tool-style calls never trip the breaker (threshold 5).

**Fix**: one shared, persistent breaker per backend, injected into every per-call
client. Keeps per-call httpx clients (no pool) but unifies breaker state across
both the tool path and the registry's health path.

1. `src/app/transport.py` — add a `reset()` method to `CircuitBreaker` (closed,
   `_failures=0`, `_opened_at=None`) under the lock. Useful for tests + ops.
2. `src/app/clients/home_assistant.py`:
   - Add a module-level `_SHARED_BREAKER = transport.CircuitBreaker()`.
   - In `from_settings`, pass `breaker=_SHARED_BREAKER`.
   - Keep the `breaker` constructor param so unit tests can still inject an
     isolated one (they already do via the `client` fixture).
   - Expose a tiny `reset_breaker()` helper (calls `_SHARED_BREAKER.reset()`)
     for the test fixture.

   Note: this also unifies the breaker with `/health` (the registry's cached
   instance is built via `from_settings`, so it shares `_SHARED_BREAKER`). Desired:
   if health probes are failing, tool calls fast-fail too.

3. `tests/conftest.py` — add an autouse fixture that calls `reset_breaker()`
   before each test so the shared breaker can't bleed state between tests.

**Tests**:
- `tests/test_tools_home_assistant.py::test_breaker_persists_across_tool_calls`
  — mock HA to always 503; invoke `ha_get_state` repeatedly via the MCP client
  session; assert that after `fail_max` failures a later call fast-fails
  (surfaces as a tool error mentioning unavailability, not another HTTP attempt).
  This is the regression guard for the bug proven in review.

---

## Step 2 — Make the registry genuinely lazy  🟡 MODERATE  (S)

**Root cause**: `registry.register()` eagerly calls `factory(get_settings())` just
to learn the backend name (`registry.py:57-69`), contradicting the "lazy build"
docstrings and breaking any future backend that does I/O in its constructor.

**Fix**: register by explicit name; build on first `get`.

1. `src/app/registry.py`:
   - `register(self, name: str, factory: Callable[[Settings], Backend]) -> None`
     — store the factory only; no instance built.
   - `get` already builds-on-demand; keep it.
   - Drop the `from app.config import get_settings` import inside `register`.
2. `src/app/server.py:31` — update call site:
   `registry.register("home_assistant", HomeAssistantClient.from_settings)`.

**Tests**: update `tests/test_registry.py` `_factory`/`register` calls to the new
signature; add `test_register_does_not_build_until_get` (factory not invoked
until `get`/`health_all`).

(If we'd rather not touch the API: minimal fallback is doc-only — change the
"lazy build" wording to "built at registration". The lazy refactor is preferred
and small; going with it.)

---

## Step 3 — Wire `registry.aclose_all()` into shutdown  🟡 IMPORTANT  (S)

**Root cause**: `aclose_all` is defined (`registry.py:97`) but never called in
`src/`; the registry's cached HA instance (used by `/health`) holds an httpx
client that's never closed.

**Fix**:
1. `src/app/server.py` `_run_http` — after `add_observability_routes(...)`:
   `app.add_event_handler("shutdown", registry.aclose_all)`
   (Starlette runs it on uvicorn shutdown.)
2. stdio path (`mcp.run`): local-dev, single leaked client — acceptable. Optional
   `atexit.register` wrapper if we want parity; not required.

**Tests**: `tests/test_health.py::test_shutdown_closes_backends` — build the app,
drive it through Starlette's lifespan (TestClient context manager), assert the
cached backend's client is closed (spy on `aclose`).

---

## Step 4 — Stop leaking raw exception detail on `/health`  🟡 MODERATE  (S)

**Root cause**: `registry.health_all` puts `str(exc)` into `detail` (`registry.py:94`)
and `server.py:67` returns it in the auth-bypassed `/health` JSON.

**Fix**: keep `detail` for internal use + logs (already `logger.warning`), but
omit it from the public body.
1. `src/app/server.py` `_health` — return `{"name": h.name, "up": h.up}` per
   backend (drop `detail`), or gate detail behind a new `Settings.health_detail`
   (default `False`). Recommend the simple drop; add the flag only if ops want it.

**Tests**: extend `tests/test_health.py::test_health_tolerates_down_backend` to
assert `detail` is absent from the JSON response.

---

## Step 5 — Close the remaining test gaps  🟡 IMPORTANT  (M)

In `tests/test_tools_home_assistant.py`:
- `test_ha_set_switch_works_when_enabled` — covers `tools/home_assistant.py:149-159`
  (currently 0% covered); assert `turn_on` and `turn_off` map to the right service.
- Extend the light test (or add one) to send `brightness_pct` **through the tool
  layer** and assert it reaches the POST body (only client-level today).

In `tests/test_auth.py`:
- `test_metrics_bypasses_auth` — the `/metrics` branch added at `auth.py:34` is
  the one untested bypass (mirror `test_health_bypasses_auth`).

In `tests/test_client_home_assistant.py` (optional, 🟢):
- `test_from_api_handles_missing_attributes` — payload with no `attributes`
  exercises the `payload.get("attributes") or {}` branch.

---

## Step 6 — Verify

- `uv run pytest -q` — all green, coverage ≥ existing 92.6% (should rise:
  switch body + brightness + /metrics bypass now covered).
- Re-run the breaker proof (now Step 1's regression test) and confirm fast-fail
  after threshold.
- `uv run mypy` (pre-commit hook) clean after the `register` signature change.

---

## Suggested sequence & size

| # | Issue | Severity | Effort | Touches |
|---|-------|----------|--------|---------|
| 1 | Breaker persistence | 🔴 | M | transport, client, conftest, tool test |
| 2 | Registry lazy | 🟡 | S | registry, server, registry test |
| 3 | Shutdown cleanup | 🟡 | S | server, health test |
| 4 | /health detail leak | 🟡 | S | server, health test |
| 5 | Test gaps | 🟡 | M | tool/auth/client tests |
| 6 | Verify | — | S | — |

Steps 1–4 are independent except 2→1 (both touch `from_settings`/`server.py`);
do 1 then 2 to avoid churn. Steps 3 and 4 both edit `server.py`/`test_health.py`
— batch them. Step 5 last so new tests assert the fixed behavior.
