"""Application settings, loaded from environment / `.env`."""

from __future__ import annotations

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

Transport = Literal["stdio", "streamable-http"]


class Settings(BaseSettings):
    """Runtime configuration for the MCP server.

    All values are read from the environment (prefixed ``APP_``) or a local
    ``.env`` file. See ``.env.example`` for the full set of knobs.
    """

    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    server_name: str = "python-mcp-template"

    # Transport selection.
    transport: Transport = "stdio"

    # HTTP transport (streamable-http only).
    host: str = "0.0.0.0"  # noqa: S104 - container default; bind is intentional
    port: int = 8000

    # Optional bearer token. When set, the HTTP app enforces it; when unset,
    # auth is a no-op (local dev / stdio).
    auth_token: str | None = None

    # Scalable HTTP options.
    stateless_http: bool = False
    json_response: bool = False

    # Example homelab integration.
    homelab_base_url: str = "http://localhost:9000"
    homelab_token: str | None = None

    # Home Assistant integration.
    home_assistant_base_url: str = (
        "http://home-assistant.default.svc.cluster.local:8123"
    )
    home_assistant_token: str | None = None
    ha_enable_writes: bool = False  # gate all HA write tools
    ha_enable_unlock: bool = False  # extra gate: lock.unlock specifically

    @property
    def auth_enabled(self) -> bool:
        """Whether bearer-token auth should be enforced on the HTTP app."""
        return self.auth_token is not None


def get_settings() -> Settings:
    """Build a fresh :class:`Settings` instance from the environment."""
    return Settings()
