from __future__ import annotations

from pathlib import Path

import httpx
from pydantic import SecretStr

from app.config import Settings
from app.integrations.jellyfin import JellyfinClient
from app.integrations.qbittorrent import QBittorrentClient


def settings_for(tmp_path: Path, **overrides) -> Settings:
    values = {
        "environment": "test",
        "data_dir": tmp_path / "data",
        "session_secret": SecretStr("x" * 64),
        "secure_cookies": False,
        "monitor_enabled": False,
        "final_media_root": tmp_path / "media",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


class MockQBittorrent(QBittorrentClient):
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport):
        super().__init__(settings)
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        api_key = self.settings.qbittorrent_api_key.get_secret_value()
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        return httpx.AsyncClient(
            base_url=self.settings.qbittorrent_url,
            transport=self.transport,
            headers=headers,
        )


class MockJellyfin(JellyfinClient):
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport):
        super().__init__(settings)
        self.transport = transport

    async def refresh_library(self) -> None:
        async with httpx.AsyncClient(
            base_url=self.settings.jellyfin_url,
            transport=self.transport,
        ) as client:
            response = await client.post("/Library/Refresh", headers=self._headers())
            response.raise_for_status()


async def test_qbittorrent_cookie_login_and_add(tmp_path: Path) -> None:
    seen: list[tuple[str, str | None, bytes]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get("cookie"), await request.aread()))
        if request.url.path == "/api/v2/auth/login":
            return httpx.Response(200, text="Ok.", headers={"Set-Cookie": "SID=test-session; Path=/"})
        if request.url.path == "/api/v2/torrents/add":
            return httpx.Response(200, text="Ok.")
        return httpx.Response(404)

    settings = settings_for(
        tmp_path,
        qbittorrent_password=SecretStr("password"),
        qbittorrent_username="admin",
    )
    client = MockQBittorrent(settings, httpx.MockTransport(handler))
    magnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"
    await client.add_magnet(magnet)

    assert seen[0][0] == "/api/v2/auth/login"
    assert seen[1][0] == "/api/v2/torrents/add"
    assert seen[1][1] == "SID=test-session"
    assert b"category=jellyfin-movies" in seen[1][2]


async def test_qbittorrent_api_key_supports_204_response(tmp_path: Path) -> None:
    authorizations: list[str | None] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        authorizations.append(request.headers.get("authorization"))
        assert request.url.path == "/api/v2/torrents/add"
        return httpx.Response(204)

    settings = settings_for(
        tmp_path,
        qbittorrent_api_key=SecretStr("qbt_1234567890123456789012345678"),
    )
    client = MockQBittorrent(settings, httpx.MockTransport(handler))
    await client.add_torrent("movie.torrent", b"torrent-data")
    assert authorizations == ["Bearer qbt_1234567890123456789012345678"]


async def test_qbittorrent_accepts_modern_json_add_response(tmp_path: Path) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/torrents/add"
        return httpx.Response(
            200,
            json={
                "success_count": 1,
                "pending_count": 0,
                "failure_count": 0,
                "added_torrent_ids": ["0123456789abcdef0123456789abcdef01234567"],
            },
        )

    settings = settings_for(
        tmp_path,
        qbittorrent_api_key=SecretStr("qbt_1234567890123456789012345678"),
    )
    client = MockQBittorrent(settings, httpx.MockTransport(handler))
    await client.add_torrent("movie.torrent", b"torrent-data")


async def test_qbittorrent_accepts_pending_json_add_response(tmp_path: Path) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            202,
            json={"success_count": 0, "pending_count": 1, "failure_count": 0},
        )

    settings = settings_for(
        tmp_path,
        qbittorrent_api_key=SecretStr("qbt_1234567890123456789012345678"),
    )
    client = MockQBittorrent(settings, httpx.MockTransport(handler))
    await client.add_magnet(
        "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"
    )


async def test_jellyfin_refresh_uses_api_key(tmp_path: Path) -> None:
    seen: list[tuple[str, str | None]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get("x-emby-token")))
        return httpx.Response(204)

    settings = settings_for(
        tmp_path,
        jellyfin_api_key=SecretStr("jellyfin-secret"),
    )
    client = MockJellyfin(settings, httpx.MockTransport(handler))
    await client.refresh_library()
    assert seen == [("/Library/Refresh", "jellyfin-secret")]
