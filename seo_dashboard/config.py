"""Paths and settings. Everything lives in one local data folder."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from datetime import timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    timezone: tzinfo
    backfill_days: int          # history for totals and countries on the first sync
    backfill_detail_days: int   # history for pages and queries on the first sync
    resync_days: int            # recent days re-fetched every run (GSC data settles in 2-3 days)
    telegram_token: str | None
    telegram_chat_id: str | None
    # Daily automatic sync: hour in sync_timezone (default 00:00 Central European time).
    # Every run re-fetches the last resync_days days, so days GSC was still filling get completed.
    sync_hour: int = 0
    sync_timezone: tzinfo | None = None  # None: use timezone

    @property
    def db_path(self) -> Path:
        return self.data_dir / "seo.sqlite3"

    @property
    def client_secret_path(self) -> Path:
        return self.data_dir / "client_secret.json"

    @property
    def oauth_token_path(self) -> Path:
        return self.data_dir / "google_token.json"

    @property
    def ingest_token_path(self) -> Path:
        return self.data_dir / "ingest_token.txt"


def _int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value else default


def _zone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        # Windows has no system tz database; without the tzdata package fall back for Moscow.
        if name == "Europe/Moscow":
            return timezone(timedelta(hours=3), "MSK")
        if name == "Europe/Berlin":  # no DST without tzdata: winter offset
            return timezone(timedelta(hours=1), "CET")
        raise


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("SEO_DATA_DIR", Path.cwd() / "data")).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        host=os.environ.get("SEO_HOST", "127.0.0.1"),
        port=_int("SEO_PORT", 8765),
        timezone=_zone(os.environ.get("SEO_TIMEZONE", "Europe/Moscow")),
        backfill_days=_int("SEO_BACKFILL_DAYS", 480),
        backfill_detail_days=_int("SEO_BACKFILL_DETAIL_DAYS", 90),
        resync_days=_int("SEO_RESYNC_DAYS", 5),
        telegram_token=os.environ.get("SEO_TELEGRAM_TOKEN") or None,
        telegram_chat_id=os.environ.get("SEO_TELEGRAM_CHAT_ID") or None,
        sync_hour=min(23, max(0, _int("SEO_SYNC_HOUR", 0))),
        sync_timezone=_zone(os.environ.get("SEO_SYNC_TIMEZONE", "Europe/Berlin")),
    )


def ingest_token(settings: Settings, rotate: bool = False) -> str:
    """Token the extension (or Claude via MCP) sends with uploaded data."""
    path = settings.ingest_token_path
    if path.exists() and not rotate:
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = secrets.token_urlsafe(32)
    path.write_text(token, encoding="utf-8")
    return token
