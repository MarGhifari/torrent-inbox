from __future__ import annotations

import httpx

from app.config import Settings


class JellyfinError(RuntimeError):
    pass


class JellyfinClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _headers(self) -> dict[str, str]:
        return {"X-Emby-Token": self.settings.jellyfin_api_key.get_secret_value()}

    async def system_info(self) -> dict:
        if not self.settings.jellyfin_configured:
            raise JellyfinError("Jellyfin is not configured.")
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.jellyfin_url.rstrip("/"),
                timeout=httpx.Timeout(15.0),
                verify=self.settings.jellyfin_verify_tls,
            ) as client:
                response = await client.get("/System/Info", headers=self._headers())
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise JellyfinError("Unable to connect to Jellyfin.") from exc
        return data if isinstance(data, dict) else {}

    async def refresh_library(self) -> None:
        if not self.settings.jellyfin_configured:
            return
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.jellyfin_url.rstrip("/"),
                timeout=httpx.Timeout(20.0),
                verify=self.settings.jellyfin_verify_tls,
            ) as client:
                response = await client.post("/Library/Refresh", headers=self._headers())
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise JellyfinError("Jellyfin library refresh failed.") from exc

