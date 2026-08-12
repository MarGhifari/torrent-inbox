from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class Database:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS submissions (
                    id TEXT PRIMARY KEY,
                    info_hash TEXT NOT NULL UNIQUE,
                    qbt_hash TEXT,
                    display_name TEXT NOT NULL,
                    submission_type TEXT NOT NULL CHECK (submission_type IN ('magnet', 'torrent_file')),
                    state TEXT NOT NULL,
                    progress REAL NOT NULL DEFAULT 0,
                    download_speed INTEGER NOT NULL DEFAULT 0,
                    amount_left INTEGER NOT NULL DEFAULT 0,
                    eta INTEGER NOT NULL DEFAULT 0,
                    final_path TEXT,
                    jellyfin_state TEXT NOT NULL DEFAULT 'pending',
                    jellyfin_retries INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    accepted_at TEXT,
                    completed_at TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_submissions_state ON submissions(state);
                CREATE INDEX IF NOT EXISTS idx_submissions_created ON submissions(created_at DESC);
                """
            )

    def get_setting(self, key: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def has_admin(self) -> bool:
        return self.get_setting("admin_password_hash") is not None

    def create_submission(
        self,
        *,
        info_hash: str,
        display_name: str,
        submission_type: str,
    ) -> tuple[dict[str, Any], bool]:
        existing = self.get_submission_by_hash(info_hash)
        if existing:
            if existing["state"] == "failed" and not existing.get("qbt_hash"):
                with self._connect() as connection:
                    connection.execute(
                        """
                        UPDATE submissions
                        SET state = 'submitting', error_message = NULL, updated_at = ?
                        WHERE id = ?
                        """,
                        (utc_now(), existing["id"]),
                    )
                return self.get_submission(existing["id"]), True
            return existing, False

        submission_id = str(uuid4())
        now = utc_now()
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO submissions(
                        id, info_hash, display_name, submission_type, state, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'submitting', ?, ?)
                    """,
                    (submission_id, info_hash, display_name[:240], submission_type, now, now),
                )
        except sqlite3.IntegrityError:
            existing = self.get_submission_by_hash(info_hash)
            if existing:
                return existing, False
            raise
        return self.get_submission(submission_id), True

    def get_submission(self, submission_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone()
        return dict(row) if row else None

    def get_submission_by_hash(self, info_hash: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM submissions WHERE info_hash = ?", (info_hash,)
            ).fetchone()
        return dict(row) if row else None

    def list_submissions(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM submissions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def list_monitorable(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM submissions
                WHERE qbt_hash IS NOT NULL
                  AND (
                      state NOT IN ('failed', 'completed')
                      OR (state = 'completed' AND jellyfin_state IN ('pending', 'retry'))
                  )
                ORDER BY created_at ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_accepted(self, submission_id: str, qbt_hash: str) -> None:
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE submissions
                SET qbt_hash = ?, state = 'queued', accepted_at = ?, updated_at = ?, error_message = NULL
                WHERE id = ?
                """,
                (qbt_hash, now, now, submission_id),
            )

    def mark_failed(self, submission_id: str, message: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE submissions SET state = 'failed', error_message = ?, updated_at = ? WHERE id = ?",
                (message[:500], utc_now(), submission_id),
            )

    def update_progress(
        self,
        submission_id: str,
        *,
        state: str,
        progress: float,
        download_speed: int,
        amount_left: int,
        eta: int,
        final_path: str | None,
        completed: bool,
    ) -> None:
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE submissions
                SET state = ?, progress = ?, download_speed = ?, amount_left = ?, eta = ?,
                    final_path = COALESCE(?, final_path),
                    completed_at = CASE WHEN ? AND completed_at IS NULL THEN ? ELSE completed_at END,
                    updated_at = ?, error_message = NULL
                WHERE id = ?
                """,
                (
                    state,
                    max(0.0, min(1.0, progress)),
                    max(0, download_speed),
                    max(0, amount_left),
                    max(0, eta),
                    final_path,
                    completed,
                    now,
                    now,
                    submission_id,
                ),
            )

    def update_jellyfin(self, submission_id: str, state: str, *, increment_retry: bool = False) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE submissions
                SET jellyfin_state = ?,
                    jellyfin_retries = jellyfin_retries + ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (state, 1 if increment_retry else 0, utc_now(), submission_id),
            )
