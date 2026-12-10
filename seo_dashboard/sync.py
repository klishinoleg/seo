"""Daily performance sync: properties list and clicks/impressions by day, country, page, query."""
from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Protocol
from urllib.parse import urlsplit

from .config import Settings
from .properties import ensure_property, project_sources

log = logging.getLogger(__name__)

DETAIL_DIMS = ("country", "query")


class Client(Protocol):
    def sites(self) -> list[dict[str, str]]: ...
    def query(self, site_url: str, start: str, end: str, dimensions: list[str],
              page_contains: str | None = None) -> Iterable[dict]: ...


def sync_properties(conn: sqlite3.Connection, client: Client) -> int:
    entries = client.sites()
    with conn:
        conn.execute("UPDATE properties SET in_api = 0")
        count = 0
        for entry in entries:
            if entry.get("permissionLevel") == "siteUnverifiedUser":
                continue
            try:
                ensure_property(conn, entry["siteUrl"], entry.get("permissionLevel"), in_api=True)
            except ValueError:
                # e.g. sc-creator-profile:instagram.com/... has no web pages to report on
                log.warning("skipping unsupported Search Console property: %s", entry.get("siteUrl"))
                continue
            count += 1
    return count


def _host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _write(conn: sqlite3.Connection, project_id: int, segment: str, dim: str,
           start: str, end: str, rows: dict[tuple[str, str], list[float]]) -> None:
    conn.execute(
        "DELETE FROM perf_daily WHERE project_id=? AND segment=? AND dim=? AND day BETWEEN ? AND ?",
        (project_id, segment, dim, start, end),
    )
    conn.executemany(
        "INSERT INTO perf_daily(project_id, segment, day, dim, key, clicks, impressions, pos_sum) VALUES (?,?,?,?,?,?,?,?)",
        [(project_id, segment, day, dim, key, int(v[0]), int(v[1]), v[2]) for (day, key), v in rows.items()],
    )


def _collect(rows: Iterable[dict], keyed: bool) -> dict[tuple[str, str], list[float]]:
    out: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0, 0, 0.0])
    for row in rows:
        keys = row["keys"]
        day, key = keys[0], (keys[1] if keyed else "")
        acc = out[(day, key)]
        acc[0] += row.get("clicks", 0)
        acc[1] += row.get("impressions", 0)
        acc[2] += row.get("position", 0) * row.get("impressions", 0)
    return out


def _range(settings: Settings, last_sync: str | None, today: date) -> tuple[date, date, date]:
    end = today - timedelta(days=1)
    if last_sync:
        start = today - timedelta(days=settings.resync_days)
        return start, start, end
    return today - timedelta(days=settings.backfill_days), today - timedelta(days=settings.backfill_detail_days), end


def sync_project(conn: sqlite3.Connection, client: Client, settings: Settings, project_id: int,
                 today: date | None = None) -> None:
    today = today or datetime.now(settings.timezone).date()
    mode, sources = project_sources(conn, project_id)
    for prop in sources:
        if not prop["in_api"]:
            continue
        site = prop["site_url"]
        start, detail_start, end = _range(settings, prop["last_perf_sync"], today)
        s, ds, e = start.isoformat(), detail_start.isoformat(), end.isoformat()
        whole = "" if mode == "domain" else prop["segment"]
        log.info("sync %s %s..%s", site, s, e)

        totals = _collect(client.query(site, s, e, ["date"]), keyed=False)
        countries = _collect(client.query(site, s, e, ["date", "country"]), keyed=True)
        queries = _collect(client.query(site, ds, e, ["date", "query"]), keyed=True)
        pages = _collect(client.query(site, ds, e, ["date", "page"]), keyed=True)
        with conn:
            _write(conn, project_id, whole, "total", s, e, totals)
            _write(conn, project_id, whole, "country", s, e, countries)
            _write(conn, project_id, whole, "query", ds, e, queries)
            _write(conn, project_id, whole, "page", ds, e, pages)

        if mode == "domain":
            # Subdomain segments, cut by page URL host. Hosts come from the page rows.
            by_host: dict[str, dict] = defaultdict(dict)
            for (day, url), value in pages.items():
                by_host[_host_of(url)][(day, url)] = value
            known = {r["segment"] for r in conn.execute(
                "SELECT DISTINCT segment FROM perf_daily WHERE project_id=? AND segment != ''", (project_id,))}
            hosts = sorted((set(by_host) | known) - {""})
            for host in hosts:
                needle = f"://{host}/"
                h_totals = _collect(client.query(site, s, e, ["date"], page_contains=needle), keyed=False)
                h_countries = _collect(client.query(site, s, e, ["date", "country"], page_contains=needle), keyed=True)
                h_queries = _collect(client.query(site, ds, e, ["date", "query"], page_contains=needle), keyed=True)
                with conn:
                    _write(conn, project_id, host, "total", s, e, h_totals)
                    _write(conn, project_id, host, "country", s, e, h_countries)
                    _write(conn, project_id, host, "query", ds, e, h_queries)
                    _write(conn, project_id, host, "page", ds, e, by_host.get(host, {}))

        with conn:
            conn.execute("UPDATE properties SET last_perf_sync=? WHERE site_url=?",
                         (datetime.now(timezone.utc).isoformat(timespec="seconds"), site))


def sync_all(conn: sqlite3.Connection, client: Client, settings: Settings) -> dict:
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cur = conn.execute("INSERT INTO sync_log(kind, started_at) VALUES ('performance', ?)", (started,))
    log_id = cur.lastrowid
    conn.commit()
    errors: list[str] = []
    properties = sync_properties(conn, client)
    projects = [r[0] for r in conn.execute("SELECT id FROM projects ORDER BY domain")]
    for project_id in projects:
        try:
            sync_project(conn, client, settings, project_id)
        except Exception as error:  # one broken property must not stop the others
            log.exception("project %s failed", project_id)
            errors.append(f"{project_id}: {error}")
    message = f"properties={properties} projects={len(projects)} errors={len(errors)}"
    if errors:
        message += "\n" + "\n".join(errors[:20])
    with conn:
        conn.execute("UPDATE sync_log SET finished_at=?, ok=?, message=? WHERE id=?",
                     (datetime.now(timezone.utc).isoformat(timespec="seconds"), int(not errors), message, log_id))
    return {"properties": properties, "projects": len(projects), "errors": errors}
