"""A small async client for the ScopeMaker JSON API.

The MCP server holds no business logic: every tool is one or two calls here,
so tenancy, token scopes, rate limits and the audit trail stay in ScopeMaker.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx

DEFAULT_URL = "http://localhost:8000"
DEFAULT_TIMEOUT = 60.0


class ConfigError(RuntimeError):
    """The server was started without what it needs to reach ScopeMaker."""


class ScopeMakerAPIError(RuntimeError):
    """ScopeMaker answered with its error envelope."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}

    def __str__(self) -> str:
        text = f"ScopeMaker error {self.status} ({self.code}): {self.message}"
        if self.details:
            text += f" Details: {self.details}"
        return text


@dataclass(frozen=True)
class Settings:
    url: str
    token: str
    timeout: float = DEFAULT_TIMEOUT

    @classmethod
    def from_env(cls) -> Settings:
        token = os.environ.get("SCOPEMAKER_TOKEN", "").strip()
        if not token:
            raise ConfigError(
                "SCOPEMAKER_TOKEN is not set. Create an API token in ScopeMaker "
                "under Admin -> API tokens and pass it in the server's env."
            )
        url = os.environ.get("SCOPEMAKER_URL", DEFAULT_URL).strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ConfigError("SCOPEMAKER_URL must start with http:// or https://.")
        try:
            timeout = float(os.environ.get("SCOPEMAKER_TIMEOUT", DEFAULT_TIMEOUT))
        except ValueError as exc:
            raise ConfigError("SCOPEMAKER_TIMEOUT must be a number of seconds.") from exc
        return cls(url=url, token=token, timeout=timeout)


class ScopeMakerClient:
    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._http = httpx.AsyncClient(
            base_url=f"{settings.url}/api/v1",
            headers={
                "Authorization": f"Bearer {settings.token}",
                "Accept": "application/json",
                "User-Agent": "scopemaker-mcp",
            },
            timeout=settings.timeout,
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        version: int | None = None,
    ) -> Any:
        headers = {"If-Match": f'"{version}"'} if version is not None else None
        clean_params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        try:
            response = await self._http.request(
                method, path, json=json, params=clean_params or None, headers=headers
            )
        except httpx.HTTPError as exc:
            raise ScopeMakerAPIError(
                0, "unreachable", f"Could not reach ScopeMaker at {self._settings.url}: {exc}"
            ) from exc
        return self._decode(response)

    async def text(self, path: str) -> str:
        try:
            response = await self._http.get(path, headers={"Accept": "*/*"})
        except httpx.HTTPError as exc:
            raise ScopeMakerAPIError(
                0, "unreachable", f"Could not reach ScopeMaker at {self._settings.url}: {exc}"
            ) from exc
        if response.status_code >= 400:
            self._decode(response)
        return response.text

    @staticmethod
    def _decode(response: httpx.Response) -> Any:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if response.status_code >= 400:
            error = (payload or {}).get("error") if isinstance(payload, dict) else None
            if isinstance(error, dict):
                raise ScopeMakerAPIError(
                    response.status_code,
                    str(error.get("code", "error")),
                    str(error.get("message", "Request failed.")),
                    error.get("details") if isinstance(error.get("details"), dict) else None,
                )
            raise ScopeMakerAPIError(
                response.status_code, "http_error", f"HTTP {response.status_code}"
            )
        if payload is None:
            raise ScopeMakerAPIError(
                response.status_code, "bad_response", "ScopeMaker did not return JSON."
            )
        return payload
