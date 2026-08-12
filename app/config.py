from __future__ import annotations

import secrets
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="APP_",
        case_sensitive=False,
        extra="ignore",
    )

    name: str = "Torrent Inbox"
    host: str = "127.0.0.1"
    port: int = Field(default=8787, ge=1, le=65535)
    environment: str = "production"
    secure_cookies: bool = True
    session_max_age_seconds: int = Field(default=43_200, ge=300, le=604_800)
    session_secret: SecretStr | None = None
    poll_interval_seconds: int = Field(default=10, ge=5, le=300)
    upload_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    data_dir: Path = Path("data")
    log_level: str = "INFO"

    qbittorrent_url: str = "http://127.0.0.1:8080"
    qbittorrent_username: str = "admin"
    qbittorrent_password: SecretStr = SecretStr("")
    qbittorrent_api_key: SecretStr = SecretStr("")
    qbittorrent_category: str = "jellyfin-movies"
    qbittorrent_verify_tls: bool = True

    final_media_root: Path = Path("D:/Media/Movies/Inbox")

    jellyfin_url: str = "http://127.0.0.1:8096"
    jellyfin_web_url: str = "/jellyfin/"
    jellyfin_api_key: SecretStr = SecretStr("")
    jellyfin_verify_tls: bool = True

    monitor_enabled: bool = True

    @field_validator("environment")
    @classmethod
    def normalize_environment(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"production", "development", "test"}:
            raise ValueError("environment must be production, development, or test")
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        value = value.strip().upper()
        if value not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("unsupported log level")
        return value

    @property
    def database_path(self) -> Path:
        return self.data_dir / "torrent-inbox.sqlite3"

    @property
    def log_path(self) -> Path:
        return self.data_dir / "torrent-inbox.log"

    @property
    def qbittorrent_configured(self) -> bool:
        return bool(
            self.qbittorrent_api_key.get_secret_value()
            or self.qbittorrent_password.get_secret_value()
        )

    @property
    def jellyfin_configured(self) -> bool:
        return bool(self.jellyfin_url and self.jellyfin_api_key.get_secret_value())

    def prepare(self) -> str:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        configured = self.session_secret.get_secret_value() if self.session_secret else ""
        if configured:
            if self.environment == "production" and len(configured) < 32:
                raise ValueError("APP_SESSION_SECRET must contain at least 32 characters")
            return configured

        secret_path = self.data_dir / ".session-secret"
        if secret_path.exists():
            stored = secret_path.read_text(encoding="utf-8").strip()
            if len(stored) >= 32:
                return stored

        generated = secrets.token_urlsafe(48)
        secret_path.write_text(generated, encoding="utf-8")
        return generated
