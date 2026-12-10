"""Data uploaded by the browser extension (or Claude via MCP): links and page indexing counts.

The Search Console API has neither report, so the extension reads them from the console pages.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from .config import Settings
from .properties import ensure_property

DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9-]+$", re.I)


class IngestError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _capture_day(settings: Settings, captured_at: str | None) -> tuple[str, str]:
    if captured_at:
        try:
            moment = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
        except ValueError as error:
            raise IngestError("captured_at must be ISO-8601") from error
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
    else:
        moment = datetime.now(timezone.utc)
    return moment.astimezone(settings.timezone).date().isoformat(), moment.isoformat(timespec="seconds")


def _count(value: Any, name: str, optional: bool = False) -> int | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise IngestError(f"{name} must be a non-negative integer")
    return value


@dataclass
class LinkResult:
    site_url: str
    day: str
    domains: int
    previous_day: str | None
    update: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


def ingest_links(conn: sqlite3.Connection, settings: Settings, payload: dict[str, Any]) -> LinkResult:
    site_url = payload.get("resource_id") or payload.get("site_url")
    if not isinstance(site_url, str) or not site_url:
        raise IngestError("resource_id is required")
    rows = payload.get("domains")
    if not isinstance(rows, list):
        raise IngestError("domains must be a list")
    total_links = _count(payload.get("total_links"), "total_links", optional=True)
    complete = bool(payload.get("complete", True))
    day, captured_at = _capture_day(settings, payload.get("captured_at"))

    domains: dict[str, tuple[int, int]] = {}
    for row in rows:
        domain = str(row.get("domain", "")).strip().lower().rstrip(".")
        if not DOMAIN_RE.match(domain):
            raise IngestError(f"bad domain: {domain!r}")
        links = _count(row.get("links"), "links")
        target_pages = _count(row.get("target_pages", 0), "target_pages")
        domains[domain] = (links, target_pages)

    try:
        with conn:
            ensure_property(conn, site_url)
            conn.execute("DELETE FROM link_snapshots WHERE site_url=? AND day=?", (site_url, day))
            snapshot_id = conn.execute(
                """INSERT INTO link_snapshots(site_url, day, captured_at, total_links, domain_count, domain_links, complete, source)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (site_url, day, captured_at, total_links, len(domains), sum(v[0] for v in domains.values()),
                 int(complete), str(payload.get("source") or "extension")[:40]),
            ).lastrowid
            conn.executemany(
                "INSERT INTO link_domains(snapshot_id, domain, links, target_pages) VALUES (?,?,?,?)",
                [(snapshot_id, d, v[0], v[1]) for d, v in domains.items()],
            )
            result = LinkResult(site_url, day, len(domains), None)
            if complete:
                _diff(conn, site_url, day, snapshot_id, total_links, domains, result)
    except ValueError as error:
        raise IngestError(str(error)) from error
    return result


def _diff(conn: sqlite3.Connection, site_url: str, day: str, snapshot_id: int, total_links: int | None,
          domains: dict[str, tuple[int, int]], result: LinkResult) -> None:
    conn.execute("DELETE FROM link_updates WHERE site_url=? AND day=?", (site_url, day))
    previous = conn.execute(
        """SELECT id, day, total_links FROM link_snapshots
           WHERE site_url=? AND day<? AND complete=1 ORDER BY day DESC LIMIT 1""",
        (site_url, day),
    ).fetchone()
    if not previous:
        return  # first snapshot is the baseline
    result.previous_day = previous["day"]
    before = {r["domain"]: r["links"] for r in conn.execute(
        "SELECT domain, links FROM link_domains WHERE snapshot_id=?", (previous["id"],))}
    events: list[dict[str, Any]] = []
    for domain, (links, _) in domains.items():
        if domain not in before:
            events.append({"domain": domain, "kind": "new", "links_before": None, "links_after": links})
        elif before[domain] != links:
            events.append({"domain": domain, "kind": "changed", "links_before": before[domain], "links_after": links})
    for domain, links in before.items():
        if domain not in domains:
            events.append({"domain": domain, "kind": "lost", "links_before": links, "links_after": None})
    delta_total = (total_links - previous["total_links"]
                   if total_links is not None and previous["total_links"] is not None else None)
    if not events and not delta_total:
        return
    delta_links = sum(links for links, _ in domains.values()) - sum(before.values())
    counts = {k: sum(1 for e in events if e["kind"] == k) for k in ("new", "lost", "changed")}
    update_id = conn.execute(
        """INSERT INTO link_updates(site_url, day, previous_day, new_domains, lost_domains, changed_domains, delta_links, delta_total)
           VALUES (?,?,?,?,?,?,?,?)""",
        (site_url, day, previous["day"], counts["new"], counts["lost"], counts["changed"], delta_links, delta_total),
    ).lastrowid
    conn.executemany(
        "INSERT INTO link_events(update_id, domain, kind, links_before, links_after) VALUES (?,?,?,?,?)",
        [(update_id, e["domain"], e["kind"], e["links_before"], e["links_after"]) for e in events],
    )
    result.update = {"id": update_id, "site_url": site_url, "day": day, "previous_day": previous["day"],
                     "new_domains": counts["new"], "lost_domains": counts["lost"],
                     "changed_domains": counts["changed"], "delta_links": delta_links, "delta_total": delta_total}
    result.events = events


_RU_DATE = re.compile(r"^(\d{1,2})[./](\d{1,2})[./](\d{4})$")


def _report_day(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    match = _RU_DATE.match(text)
    if match:
        d, m, y = map(int, match.groups())
        return date(y, m, d).isoformat()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError as error:
        raise IngestError("report_date must be YYYY-MM-DD or DD.MM.YYYY") from error


def ingest_index(conn: sqlite3.Connection, settings: Settings, payload: dict[str, Any]) -> dict[str, Any]:
    site_url = payload.get("resource_id") or payload.get("site_url")
    if not isinstance(site_url, str) or not site_url:
        raise IngestError("resource_id is required")
    capture_day, captured_at = _capture_day(settings, payload.get("captured_at"))
    day = _report_day(payload.get("report_date")) or capture_day
    indexed = _count(payload.get("indexed"), "indexed", optional=True)
    not_indexed = _count(payload.get("not_indexed"), "not_indexed", optional=True)
    reasons = payload.get("reasons") or []
    if not isinstance(reasons, list):
        raise IngestError("reasons must be a list")
    clean: dict[str, tuple[str | None, int]] = {}
    for item in reasons:
        reason = str(item.get("reason", "")).strip()[:300]
        if not reason:
            raise IngestError("reason is required")
        pages = _count(item.get("pages"), "pages")
        source = (str(item["source"]).strip()[:100] if item.get("source") else None)
        prev = clean.get(reason)
        clean[reason] = (source, pages + (prev[1] if prev else 0))
    if not_indexed is None and clean:
        not_indexed = sum(p for _, p in clean.values())
    try:
        with conn:
            ensure_property(conn, site_url)
            conn.execute("DELETE FROM index_daily WHERE site_url=? AND day=?", (site_url, day))
            conn.execute("INSERT INTO index_daily(site_url, day, captured_at, indexed, not_indexed) VALUES (?,?,?,?,?)",
                         (site_url, day, captured_at, indexed, not_indexed))
            conn.executemany("INSERT INTO index_reasons(site_url, day, reason, source, pages) VALUES (?,?,?,?,?)",
                             [(site_url, day, r, s, p) for r, (s, p) in clean.items()])
    except ValueError as error:
        raise IngestError(str(error)) from error
    return {"site_url": site_url, "day": day, "indexed": indexed, "not_indexed": not_indexed, "reasons": len(clean)}
