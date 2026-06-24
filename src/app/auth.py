"""Bearer-token auth middleware for the HTTP transport.

No-op when no token is configured (local dev / stdio). When a token is set,
every request must carry ``Authorization: Bearer <token>`` or receive 401.
"""

from __future__ import annotations

import hmac
from typing import TYPE_CHECKING

from starlette.requests import Request
from starlette.responses import JSONResponse

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send


class BearerAuthMiddleware:
    """ASGI middleware enforcing a static bearer token on HTTP requests."""

    def __init__(self, app: ASGIApp, *, token: str | None) -> None:
        self.app = app
        self._token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Check the bearer token, then defer to the wrapped app."""
        if scope["type"] != "http" or self._token is None:
            await self.app(scope, receive, send)
            return

        # Health + metrics bypass auth: k8s probes / Traefik and Prometheus
        # scrape them. Both are NetworkPolicy-fenced (§5.5), never exposed.
        if scope["path"] in ("/health", "/metrics"):
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive=receive)
        if not self._authorized(request.headers.get("authorization")):
            response = JSONResponse({"error": "unauthorized"}, status_code=401)
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)

    def _authorized(self, header: str | None) -> bool:
        """Constant-time compare of the ``Bearer`` token against config."""
        if self._token is None:
            return True
        if header is None:
            return False
        scheme, _, credentials = header.partition(" ")
        if scheme.lower() != "bearer" or not credentials:
            return False
        return hmac.compare_digest(credentials, self._token)
