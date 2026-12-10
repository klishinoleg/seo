"""Notifications about link updates. The dashboard always shows them; Telegram is optional."""
from __future__ import annotations

import json
import logging
import sqlite3
import urllib.request
from datetime import datetime, timezone

from .config import Settings

log = logging.getLogger(__name__)


def describe(update: dict) -> str:
    parts = []
    if update["new_domains"]:
        parts.append(f"+{update['new_domains']} новых доменов")
    if update["lost_domains"]:
        parts.append(f"−{update['lost_domains']} пропало")
    if update["changed_domains"]:
        parts.append(f"{update['changed_domains']} изменилось")
    if update.get("delta_total"):
        parts.append(f"всего ссылок {update['delta_total']:+d}")
    elif update.get("delta_links"):
        parts.append(f"ссылок {update['delta_links']:+d}")
    return ", ".join(parts) or "изменения в отчёте"


def notify_link_update(conn: sqlite3.Connection, settings: Settings, update: dict) -> bool:
    text = f"🔗 Ссылочный апдейт · {update['site_url']} · {update['day']} (к {update['previous_day']}): {describe(update)}"
    log.warning(text)
    sent = False
    if settings.telegram_token and settings.telegram_chat_id:
        try:
            body = json.dumps({"chat_id": settings.telegram_chat_id, "text": text}).encode()
            request = urllib.request.Request(
                f"https://api.telegram.org/bot{settings.telegram_token}/sendMessage",
                data=body, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(request, timeout=10).read()
            sent = True
        except Exception:  # a failed message must not lose the upload
            log.exception("Telegram notification failed")
    with conn:
        conn.execute("UPDATE link_updates SET notified_at=? WHERE id=?",
                     (datetime.now(timezone.utc).isoformat(timespec="seconds"), update["id"]))
    return sent
