from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr

from app.config import Settings
from app.database import Database
from app.integrations.qbittorrent import QBittorrentError, TorrentStatus
from app.services import DownloadMonitor, SubmissionService, path_is_within
from app.torrent_metadata import TorrentMetadata


INFO_HASH = "0123456789abcdef0123456789abcdef01234567"


class FakeStatusClient:
    def __init__(self, path: Path) -> None:
        self.path = path

    async def statuses(self, hashes: list[str]):
        return {
            INFO_HASH: TorrentStatus(
                hash=INFO_HASH,
                name="Movie.mkv",
                state="uploading",
                progress=1.0,
                download_speed=0,
                amount_left=0,
                eta=0,
                save_path=str(self.path.parent),
                content_path=str(self.path),
                completion_on=1,
            )
        }


class FakeJellyfin:
    def __init__(self) -> None:
        self.refreshes = 0

    async def refresh_library(self) -> None:
        self.refreshes += 1


def monitor_settings(tmp_path: Path, media: Path) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        data_dir=tmp_path / "data",
        session_secret=SecretStr("x" * 64),
        secure_cookies=False,
        monitor_enabled=False,
        qbittorrent_password=SecretStr("configured"),
        jellyfin_api_key=SecretStr("configured"),
        final_media_root=media,
    )


def seed_submission(database: Database) -> str:
    item, created = database.create_submission(
        info_hash=INFO_HASH,
        display_name="Movie.mkv",
        submission_type="magnet",
    )
    assert created
    database.mark_accepted(item["id"], INFO_HASH)
    return item["id"]


async def test_completion_refreshes_jellyfin_once(tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()
    movie = media / "Movie.mkv"
    database = Database(tmp_path / "db.sqlite3")
    database.initialize()
    submission_id = seed_submission(database)
    jellyfin = FakeJellyfin()
    monitor = DownloadMonitor(
        monitor_settings(tmp_path, media),
        database,
        FakeStatusClient(movie),
        jellyfin,
    )

    await monitor.run_once()
    await monitor.run_once()

    item = database.get_submission(submission_id)
    assert item["state"] == "completed"
    assert item["jellyfin_state"] == "refreshed"
    assert item["final_path"] == str(movie)
    assert jellyfin.refreshes == 1


async def test_out_of_root_completion_is_rejected(tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()
    outside = tmp_path / "outside" / "Movie.mkv"
    database = Database(tmp_path / "db.sqlite3")
    database.initialize()
    submission_id = seed_submission(database)
    jellyfin = FakeJellyfin()
    monitor = DownloadMonitor(
        monitor_settings(tmp_path, media),
        database,
        FakeStatusClient(outside),
        jellyfin,
    )

    await monitor.run_once()

    item = database.get_submission(submission_id)
    assert item["state"] == "failed"
    assert "outside" in item["error_message"].lower()
    assert jellyfin.refreshes == 0


def test_path_boundary_check(tmp_path: Path) -> None:
    root = tmp_path / "media"
    assert path_is_within(str(root / "Movie.mkv"), root)
    assert not path_is_within(str(tmp_path / "media-elsewhere" / "Movie.mkv"), root)


class ExistingTorrentClient:
    async def add_torrent(self, filename: str, payload: bytes) -> None:
        raise QBittorrentError("qBittorrent rejected the submission (HTTP 409).")

    async def statuses(self, hashes: list[str]):
        return {
            INFO_HASH: TorrentStatus(
                hash=INFO_HASH,
                name="Movie.mkv",
                state="downloading",
                progress=0.25,
                download_speed=1024,
                amount_left=4096,
                eta=4,
                save_path=None,
                content_path=None,
                completion_on=0,
            )
        }


async def test_submission_recovers_when_qbittorrent_already_has_torrent(tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()
    settings = monitor_settings(tmp_path, media)
    database = Database(tmp_path / "db.sqlite3")
    database.initialize()
    service = SubmissionService(settings, database, ExistingTorrentClient())

    item, created = await service.submit_torrent(
        "Movie.torrent",
        b"metadata",
        TorrentMetadata(info_hash=INFO_HASH, display_name="Movie.mkv"),
    )

    assert created is True
    assert item["state"] == "queued"
    assert item["qbt_hash"] == INFO_HASH
    assert item["error_message"] is None
