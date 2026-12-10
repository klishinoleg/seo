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


def _domains(rows: Any) -> dict[str, tuple[int, int]]:
    if not isinstance(rows, list):
        raise IngestError("domains must be a list")
    out: dict[str, tuple[int, int]] = {}
    for row in rows:
        domain = str(row.get("domain", "")).strip().lower().rstrip(".")
        if not DOMAIN_RE.match(domain):
            raise IngestError(f"bad domain: {domain!r}")
        out[domain] = (_count(row.get("links"), "links"), _count(row.get("target_pages", 0), "target_pages"))
    return out


def ingest_link_history(conn: sqlite3.Connection, settings: Settings, payload: dict[str, Any]) -> dict[str, Any]:
    """Import past daily snapshots kept by the extension, then recompute link updates in order.

    Days already on the server are kept as they are (the dashboard's own collection wins).
    Updates found only in imported history are marked as seen, so old news does not flood the feed.
    """
    site_url = payload.get("resource_id") or payload.get("site_url")
    if not isinstance(site_url, str) or not site_url:
        raise IngestError("resource_id is required")
    days = payload.get("days")
    if not isinstance(days, list) or len(days) > 5000:
        raise IngestError("days must be a list")
    first_seen = payload.get("first_seen") or {}
    if not isinstance(first_seen, dict):
        raise IngestError("first_seen must be an object")
    parsed = []
    for item in days:
        if not isinstance(item, dict):
            raise IngestError("each day must be an object")
        day, captured_at = _capture_day(settings, item.get("captured_at"))
        parsed.append((day, captured_at, bool(item.get("complete", True)),
                       _count(item.get("total_links"), "total_links", optional=True), _domains(item.get("domains"))))
    seen_days: dict[str, str] = {}
    for domain, moment in first_seen.items():
        domain = str(domain).strip().lower().rstrip(".")
        if not DOMAIN_RE.match(domain) or not isinstance(moment, str):
            raise IngestError(f"bad first_seen entry: {domain!r}")
        seen_days[domain] = _capture_day(settings, moment)[0]
    imported = skipped = 0
    try:
        with conn:
            ensure_property(conn, site_url)
            existing = {r[0] for r in conn.execute("SELECT day FROM link_snapshots WHERE site_url=?", (site_url,))}
            for day, captured_at, complete, total, domains in sorted(parsed):
                if day in existing:
                    skipped += 1
                    continue
                existing.add(day)
                snapshot_id = conn.execute(
                    """INSERT INTO link_snapshots(site_url, day, captured_at, total_links, domain_count, domain_links, complete, source)
                       VALUES (?,?,?,?,?,?,?,'history')""",
                    (site_url, day, captured_at, total if total is not None else sum(v[0] for v in domains.values()),
                     len(domains), sum(v[0] for v in domains.values()), int(complete))).lastrowid
                conn.executemany("INSERT INTO link_domains(snapshot_id, domain, links, target_pages) VALUES (?,?,?,?)",
                                 [(snapshot_id, d, v[0], v[1]) for d, v in domains.items()])
                imported += 1
            for domain, day in seen_days.items():
                conn.execute(
                    """INSERT INTO link_first_seen(site_url, domain, day) VALUES (?,?,?)
                       ON CONFLICT(site_url, domain) DO UPDATE SET day=MIN(day, excluded.day)""",
                    (site_url, domain, day))
            updates = rebuild_link_updates(conn, site_url)
    except ValueError as error:
        raise IngestError(str(error)) from error
    return {"site_url": site_url, "imported_days": imported, "skipped_days": skipped,
            "first_seen": len(seen_days), "updates": updates}


def rebuild_link_updates(conn: sqlite3.Connection, site_url: str) -> int:
    """Recompute every link update of a property from its complete snapshots, oldest first."""
    seen_before = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT day, seen, notified_at FROM link_updates WHERE site_url=?", (site_url,))}
    conn.execute("DELETE FROM link_events WHERE update_id IN (SELECT id FROM link_updates WHERE site_url=?)", (site_url,))
    conn.execute("DELETE FROM link_updates WHERE site_url=?", (site_url,))
    count = 0
    for snap in conn.execute(
            "SELECT id, day, total_links, source FROM link_snapshots WHERE site_url=? AND complete=1 ORDER BY day",
            (site_url,)).fetchall():
        domains = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT domain, links, target_pages FROM link_domains WHERE snapshot_id=?", (snap["id"],))}
        result = LinkResult(site_url, snap["day"], len(domains), None)
        _diff(conn, site_url, snap["day"], snap["id"], snap["total_links"], domains, result)
        if result.update:
            count += 1
            seen, notified = seen_before.get(snap["day"], (1 if snap["source"] == "history" else 0, None))
            conn.execute("UPDATE link_updates SET seen=?, notified_at=? WHERE id=?",
                         (seen, notified or (_now() if snap["source"] == "history" else None), result.update["id"]))
    return count
