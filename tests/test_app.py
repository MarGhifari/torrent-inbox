from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app
from tests.helpers import csrf_from_html, sample_torrent


class FakeQBittorrent:
    def __init__(self) -> None:
        self.magnets: list[str] = []
        self.files: list[tuple[str, bytes]] = []

    async def add_magnet(self, value: str) -> None:
        self.magnets.append(value)

    async def add_torrent(self, filename: str, payload: bytes) -> None:
        self.files.append((filename, payload))

    async def statuses(self, hashes: list[str]):
        return {}


def build_app(tmp_path: Path):
    media = tmp_path / "media"
    media.mkdir()
    settings = Settings(
        _env_file=None,
        environment="test",
        data_dir=tmp_path / "data",
        session_secret=SecretStr("x" * 64),
        secure_cookies=False,
        monitor_enabled=False,
        qbittorrent_password=SecretStr("configured"),
        final_media_root=media,
        jellyfin_api_key=SecretStr(""),
    )
    app = create_app(settings)
    fake = FakeQBittorrent()
    app.state.submissions.qbittorrent = fake
    return app, fake


def setup_admin(client: TestClient) -> None:
    response = client.get("/setup")
    assert response.status_code == 200
    csrf = csrf_from_html(response.text)
    response = client.post(
        "/setup",
        data={
            "password": "correct horse battery staple",
            "confirm_password": "correct horse battery staple",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_first_run_auth_and_magnet_submission(tmp_path: Path) -> None:
    app, fake = build_app(tmp_path)
    with TestClient(app) as client:
        first_run = client.get("/")
        assert first_run.history[-1].status_code == 303
        assert 'href="/jellyfin/"' in first_run.text
        setup_admin(client)
        dashboard = client.get("/")
        assert dashboard.status_code == 200
        assert "Send it home" in dashboard.text
        assert 'href="/jellyfin/"' in dashboard.text
        csrf = csrf_from_html(dashboard.text)

        magnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Test+Movie"
        response = client.post(
            "/submit/magnet",
            data={"magnet_uri": magnet, "csrf_token": csrf},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert fake.magnets == [magnet]
        downloads = client.get("/api/downloads").json()["downloads"]
        assert len(downloads) == 1
        assert downloads[0]["name"] == "Test Movie"
        assert downloads[0]["state"] == "queued"

        # The same hash is not added to qBittorrent a second time.
        csrf = csrf_from_html(client.get("/").text)
        client.post("/submit/magnet", data={"magnet_uri": magnet, "csrf_token": csrf})
        assert fake.magnets == [magnet]


def test_torrent_upload_and_csrf_protection(tmp_path: Path) -> None:
    app, fake = build_app(tmp_path)
    with TestClient(app) as client:
        setup_admin(client)
        response = client.post(
            "/api/submissions/torrent",
            files={"torrent_file": ("movie.torrent", sample_torrent(), "application/x-bittorrent")},
            headers={"X-CSRF-Token": "wrong"},
        )
        assert response.status_code == 403

        page = client.get("/")
        csrf = csrf_from_html(page.text)
        response = client.post(
            "/api/submissions/torrent",
            files={"torrent_file": ("movie.torrent", sample_torrent(), "application/x-bittorrent")},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 202
        assert response.json()["created"] is True
        assert fake.files[0][0] == "movie.torrent"


def test_api_requires_authentication(tmp_path: Path) -> None:
    app, _ = build_app(tmp_path)
    with TestClient(app) as client:
        response = client.get("/api/downloads")
        assert response.status_code == 401


def test_jellyfin_link_is_visible_on_login_page(tmp_path: Path) -> None:
    app, _ = build_app(tmp_path)
    with TestClient(app) as client:
        setup_admin(client)
        client.cookies.clear()
        response = client.get("/login")
        assert response.status_code == 200
        assert 'href="/jellyfin/"' in response.text
        assert "Open Jellyfin" in response.text


def test_security_headers_are_present(tmp_path: Path) -> None:
    app, _ = build_app(tmp_path)
    with TestClient(app) as client:
        response = client.get("/setup")
        assert response.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
