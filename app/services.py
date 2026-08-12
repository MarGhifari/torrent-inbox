from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from app.config import Settings
from app.database import Database
from app.integrations.jellyfin import JellyfinClient, JellyfinError
from app.integrations.qbittorrent import QBittorrentClient, QBittorrentError, TorrentStatus
from app.torrent_metadata import MagnetMetadata, TorrentMetadata


logger = logging.getLogger(__name__)


class SubmissionService:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        qbittorrent: QBittorrentClient,
    ) -> None:
        self.settings = settings
        self.database = database
        self.qbittorrent = qbittorrent

    async def submit_magnet(self, magnet_uri: str, metadata: MagnetMetadata) -> tuple[dict[str, Any], bool]:
        submission, created = self.database.create_submission(
            info_hash=metadata.info_hash,
            display_name=metadata.display_name,
            submission_type="magnet",
        )
        if not created:
            return submission, False
        try:
            await self.qbittorrent.add_magnet(magnet_uri)
        except QBittorrentError as exc:
            if await self._torrent_already_exists(metadata.info_hash):
                self.database.mark_accepted(submission["id"], metadata.info_hash)
                logger.info(
                    "Recovered existing qBittorrent item for submission %s",
                    submission["id"],
                )
                return self.database.get_submission(submission["id"]), True
            self.database.mark_failed(submission["id"], str(exc))
            logger.warning("Magnet submission %s failed: %s", submission["id"], exc)
            raise
        self.database.mark_accepted(submission["id"], metadata.info_hash)
        return self.database.get_submission(submission["id"]), True

    async def submit_torrent(
        self,
        filename: str,
        payload: bytes,
        metadata: TorrentMetadata,
    ) -> tuple[dict[str, Any], bool]:
        submission, created = self.database.create_submission(
            info_hash=metadata.info_hash,
            display_name=metadata.display_name,
            submission_type="torrent_file",
        )
        if not created:
            return submission, False
        try:
            await self.qbittorrent.add_torrent(filename, payload)
        except QBittorrentError as exc:
            if await self._torrent_already_exists(metadata.info_hash):
                self.database.mark_accepted(submission["id"], metadata.info_hash)
                logger.info(
                    "Recovered existing qBittorrent item for submission %s",
                    submission["id"],
                )
                return self.database.get_submission(submission["id"]), True
            self.database.mark_failed(submission["id"], str(exc))
            logger.warning("Torrent-file submission %s failed: %s", submission["id"], exc)
            raise
        self.database.mark_accepted(submission["id"], metadata.info_hash)
        return self.database.get_submission(submission["id"]), True

    async def _torrent_already_exists(self, info_hash: str) -> bool:
        try:
            statuses = await self.qbittorrent.statuses([info_hash])
        except QBittorrentError:
            return False
        return info_hash.lower() in statuses


COMPLETE_STATES = {
    "uploading",
    "stalledUP",
    "checkingUP",
    "forcedUP",
    "queuedUP",
    "pausedUP",
    "stoppedUP",
}


def normalize_qbittorrent_state(status: TorrentStatus) -> tuple[str, bool]:
    complete = status.progress >= 1.0 and (
        status.completion_on > 0 or status.state in COMPLETE_STATES
    )
    if complete:
        return "completed", True
    state = status.state.lower()
    if "error" in state or state == "missingfiles":
        return "failed", False
    if "paused" in state or "stopped" in state:
        return "paused", False
    if "check" in state:
        return "checking", False
    if "queued" in state:
        return "queued", False
    if "downloading" in state or state in {"metadl", "forceddl", "stalleddl", "allocating"}:
        return "downloading", False
    return "queued", False


def path_is_within(path_value: str, root: Path) -> bool:
    try:
        candidate = Path(path_value).resolve(strict=False)
        resolved_root = root.resolve(strict=False)
        candidate.relative_to(resolved_root)
        return True
    except (OSError, ValueError):
        return False


class DownloadMonitor:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        qbittorrent: QBittorrentClient,
        jellyfin: JellyfinClient,
    ) -> None:
        self.settings = settings
        self.database = database
        self.qbittorrent = qbittorrent
        self.jellyfin = jellyfin
        self._stopping = asyncio.Event()

    async def run(self) -> None:
        logger.info("Download monitor started")
        while not self._stopping.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unexpected monitor failure")
            try:
                await asyncio.wait_for(
                    self._stopping.wait(), timeout=self.settings.poll_interval_seconds
                )
            except TimeoutError:
                pass
        logger.info("Download monitor stopped")

    def stop(self) -> None:
        self._stopping.set()

    async def run_once(self) -> None:
        submissions = self.database.list_monitorable()
        if not submissions or not self.settings.qbittorrent_configured:
            return
        hashes = [item["qbt_hash"] for item in submissions if item.get("qbt_hash")]
        try:
            statuses = await self.qbittorrent.statuses(hashes)
        except QBittorrentError as exc:
            logger.warning("Status poll skipped: %s", exc)
            return

        for submission in submissions:
            status = statuses.get(submission["qbt_hash"].lower())
            if not status:
                continue
            await self._update_submission(submission, status)

    async def _update_submission(self, submission: dict[str, Any], status: TorrentStatus) -> None:
        normalized_state, complete = normalize_qbittorrent_state(status)
        final_path = status.content_path or status.save_path
        validated_path = final_path if final_path and path_is_within(final_path, self.settings.final_media_root) else None

        if complete and not validated_path:
            self.database.mark_failed(
                submission["id"],
                "Completed data is outside the configured Jellyfin media root.",
            )
            logger.error("Rejected out-of-root completion for submission %s", submission["id"])
            return

        self.database.update_progress(
            submission["id"],
            state=normalized_state,
            progress=status.progress,
            download_speed=status.download_speed,
            amount_left=status.amount_left,
            eta=status.eta,
            final_path=validated_path,
            completed=complete,
        )

        if complete and submission["jellyfin_state"] in {"pending", "retry"}:
            await self._refresh_jellyfin(submission)

    async def _refresh_jellyfin(self, submission: dict[str, Any]) -> None:
        if not self.settings.jellyfin_configured:
            self.database.update_jellyfin(submission["id"], "skipped")
            return
        try:
            await self.jellyfin.refresh_library()
        except JellyfinError as exc:
            self.database.update_jellyfin(submission["id"], "retry", increment_retry=True)
            logger.warning("Jellyfin refresh will retry for %s: %s", submission["id"], exc)
            return
        self.database.update_jellyfin(submission["id"], "refreshed")
