from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings


class QBittorrentError(RuntimeError):
    pass


@dataclass(frozen=True)
class TorrentStatus:
    hash: str
    name: str
    state: str
    progress: float
    download_speed: int
    amount_left: int
    eta: int
    save_path: str | None
    content_path: str | None
    completion_on: int

    @classmethod
    def from_api(cls, item: dict[str, Any]) -> "TorrentStatus":
        return cls(
            hash=str(item.get("hash", "")).lower(),
            name=str(item.get("name", "Unnamed torrent"))[:240],
            state=str(item.get("state", "unknown")),
            progress=float(item.get("progress", 0) or 0),
            download_speed=int(item.get("dlspeed", 0) or 0),
            amount_left=int(item.get("amount_left", 0) or 0),
            eta=int(item.get("eta", 0) or 0),
            save_path=str(item["save_path"]) if item.get("save_path") else None,
            content_path=str(item["content_path"]) if item.get("content_path") else None,
            completion_on=int(item.get("completion_on", 0) or 0),
        )


class QBittorrentClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _client(self) -> httpx.AsyncClient:
        api_key = self.settings.qbittorrent_api_key.get_secret_value()
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        return httpx.AsyncClient(
            base_url=self.settings.qbittorrent_url.rstrip("/"),
            timeout=httpx.Timeout(15.0),
            verify=self.settings.qbittorrent_verify_tls,
            follow_redirects=False,
            headers=headers,
        )

    async def _login(self, client: httpx.AsyncClient) -> None:
        if self.settings.qbittorrent_api_key.get_secret_value():
            return
        if not self.settings.qbittorrent_configured:
            raise QBittorrentError("qBittorrent credentials are not configured.")
        try:
            response = await client.post(
                "/api/v2/auth/login",
                data={
                    "username": self.settings.qbittorrent_username,
                    "password": self.settings.qbittorrent_password.get_secret_value(),
                },
            )
        except httpx.HTTPError as exc:
            raise QBittorrentError("Unable to connect to qBittorrent.") from exc
        if response.status_code != 200 or response.text.strip() != "Ok.":
            raise QBittorrentError("qBittorrent authentication failed.")

    async def version(self) -> str:
        async with self._client() as client:
            await self._login(client)
            try:
                response = await client.get("/api/v2/app/version")
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise QBittorrentError("qBittorrent did not return its version.") from exc
            return response.text.strip()

    async def add_magnet(self, magnet_uri: str) -> None:
        async with self._client() as client:
            await self._login(client)
            try:
                response = await client.post(
                    "/api/v2/torrents/add",
                    data={
                        "urls": magnet_uri,
                        "category": self.settings.qbittorrent_category,
                        "savepath": str(self.settings.final_media_root),
                    },
                )
            except httpx.HTTPError as exc:
                raise QBittorrentError("qBittorrent could not accept the magnet URI.") from exc
            self._ensure_add_succeeded(response)

    async def add_torrent(self, filename: str, payload: bytes) -> None:
        async with self._client() as client:
            await self._login(client)
            try:
                response = await client.post(
                    "/api/v2/torrents/add",
                    data={
                        "category": self.settings.qbittorrent_category,
                        "savepath": str(self.settings.final_media_root),
                    },
                    files={"torrents": (filename, payload, "application/x-bittorrent")},
                )
            except httpx.HTTPError as exc:
                raise QBittorrentError("qBittorrent could not accept the torrent file.") from exc
            self._ensure_add_succeeded(response)

    @staticmethod
    def _ensure_add_succeeded(response: httpx.Response) -> None:
        if response.status_code not in {200, 202, 204}:
            raise QBittorrentError(
                f"qBittorrent rejected the submission (HTTP {response.status_code})."
            )
        if response.status_code == 204:
            return

        legacy_body = response.text.strip()
        if legacy_body in {"", "Ok."}:
            return

        # Web API 2.14+ returns JSON counters instead of the legacy `Ok.` body.
        try:
            result = response.json()
        except ValueError as exc:
            raise QBittorrentError(
                "qBittorrent returned an unrecognized success response."
            ) from exc
        if not isinstance(result, dict):
            raise QBittorrentError("qBittorrent returned an unexpected add response.")

        success_count = int(result.get("success_count", 0) or 0)
        pending_count = int(result.get("pending_count", 0) or 0)
        if success_count > 0 or pending_count > 0:
            return
        raise QBittorrentError(
            f"qBittorrent did not add the torrent "
            f"(success={success_count}, pending={pending_count}, "
            f"failed={int(result.get('failure_count', 0) or 0)})."
        )

    async def statuses(self, hashes: list[str]) -> dict[str, TorrentStatus]:
        if not hashes:
            return {}
        async with self._client() as client:
            await self._login(client)
            try:
                response = await client.get(
                    "/api/v2/torrents/info", params={"hashes": "|".join(hashes)}
                )
                response.raise_for_status()
                data = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise QBittorrentError("Unable to read qBittorrent download status.") from exc
        if not isinstance(data, list):
            raise QBittorrentError("qBittorrent returned an unexpected status response.")
        statuses = (TorrentStatus.from_api(item) for item in data if isinstance(item, dict))
        return {item.hash: item for item in statuses if item.hash}
