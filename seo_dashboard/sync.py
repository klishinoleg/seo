"""Daily performance sync: properties list and clicks/impressions by day, country, page, query."""
from __future__ import annotations

import logging
import sqlite3
import threading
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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SyncProgress:
    """Live state of one sync run, read by the dashboard while the run goes on (thread-safe)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict = {"running": False, "stage": "idle", "started_at": None, "finished_at": None,
                            "error": None, "properties": None, "projects": []}
        self._index: dict[int, dict] = {}

    def snapshot(self) -> dict:
        with self._lock:
            data = dict(self._data)
            data["projects"] = [dict(p) for p in self._data["projects"]]
            return data

    def _set(self, **fields) -> None:
        with self._lock:
            self._data.update(fields)

    def start(self) -> None:
        with self._lock:
            self._data = {"running": True, "stage": "properties", "started_at": _now(), "finished_at": None,
                          "error": None, "properties": None, "projects": []}
            self._index = {}

    def plan(self, properties: int, projects: list[tuple[int, str]]) -> None:
        with self._lock:
            self._data["properties"] = properties
            self._data["stage"] = "projects"
            self._data["projects"] = [{"id": pid, "domain": domain, "status": "pending", "detail": "",
                                       "done": 0, "total": 0, "started_at": None, "finished_at": None,
                                       "error": None} for pid, domain in projects]
            self._index = {p["id"]: p for p in self._data["projects"]}

    def project(self, project_id: int, **fields) -> None:
        with self._lock:
            row = self._index.get(project_id)
            if row is None:
                return
            if fields.get("status") == "running" and not row["started_at"]:
                row["started_at"] = _now()
            if fields.get("status") in ("done", "error", "skipped"):
                row["finished_at"] = _now()
            row.update(fields)

    def step(self, project_id: int, detail: str, add_total: int = 0) -> None:
        """One API request is about to run (add_total grows the planned request count)."""
        with self._lock:
            row = self._index.get(project_id)
            if row is None:
                return
            row["total"] += add_total
            row["detail"] = detail

    def tick(self, project_id: int) -> None:
        with self._lock:
            row = self._index.get(project_id)
            if row is not None:
                row["done"] = min(row["done"] + 1, max(row["total"], row["done"] + 1))

    def finish(self, error: str | None = None) -> None:
        self._set(running=False, stage="error" if error else "done", finished_at=_now(), error=error)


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


def api_sources(conn: sqlite3.Connection, project_id: int) -> tuple[str, list[sqlite3.Row]]:
    mode, sources = project_sources(conn, project_id)
    return mode, [p for p in sources if p["in_api"]]


def sync_project(conn: sqlite3.Connection, client: Client, settings: Settings, project_id: int,
                 today: date | None = None, progress: SyncProgress | None = None) -> None:
    today = today or datetime.now(settings.timezone).date()
    mode, sources = api_sources(conn, project_id)
    progress = progress or SyncProgress()
    progress.step(project_id, "", add_total=4 * len(sources))

    def ask(detail: str, *args, **kwargs):
        progress.step(project_id, detail)
        rows = list(client.query(*args, **kwargs))
        progress.tick(project_id)
        return rows

    for prop in sources:
        site = prop["site_url"]
        start, detail_start, end = _range(settings, prop["last_perf_sync"], today)
        s, ds, e = start.isoformat(), detail_start.isoformat(), end.isoformat()
        whole = "" if mode == "domain" else prop["segment"]
        log.info("sync %s %s..%s", site, s, e)

        label = site.removeprefix("sc-domain:")
        totals = _collect(ask(f"{label}: клики по дням", site, s, e, ["date"]), keyed=False)
        countries = _collect(ask(f"{label}: страны", site, s, e, ["date", "country"]), keyed=True)
        queries = _collect(ask(f"{label}: запросы", site, ds, e, ["date", "query"]), keyed=True)
        pages = _collect(ask(f"{label}: страницы", site, ds, e, ["date", "page"]), keyed=True)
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
            progress.step(project_id, "поддомены", add_total=3 * len(hosts))
            for host in hosts:
                needle = f"://{host}/"
                h_totals = _collect(ask(f"{host}: клики по дням", site, s, e, ["date"], page_contains=needle), keyed=False)
                h_countries = _collect(ask(f"{host}: страны", site, s, e, ["date", "country"], page_contains=needle), keyed=True)
                h_queries = _collect(ask(f"{host}: запросы", site, ds, e, ["date", "query"], page_contains=needle), keyed=True)
                with conn:
                    _write(conn, project_id, host, "total", s, e, h_totals)
                    _write(conn, project_id, host, "country", s, e, h_countries)
                    _write(conn, project_id, host, "query", ds, e, h_queries)
                    _write(conn, project_id, host, "page", ds, e, by_host.get(host, {}))

        with conn:
            conn.execute("UPDATE properties SET last_perf_sync=? WHERE site_url=?",
                         (datetime.now(timezone.utc).isoformat(timespec="seconds"), site))


def sync_all(conn: sqlite3.Connection, client: Client, settings: Settings,
             progress: SyncProgress | None = None) -> dict:
    progress = progress or SyncProgress()
    if not progress.snapshot()["running"]:
        progress.start()
    cur = conn.execute("INSERT INTO sync_log(kind, started_at) VALUES ('performance', ?)", (_now(),))
    log_id = cur.lastrowid
    conn.commit()
    errors: list[str] = []
    properties = sync_properties(conn, client)
    rows = conn.execute("SELECT id, domain FROM projects ORDER BY domain").fetchall()
    projects = [r[0] for r in rows]
    progress.plan(properties, [(r[0], r[1]) for r in rows])
    for project_id in projects:
        if not api_sources(conn, project_id)[1]:
            progress.project(project_id, status="skipped", detail="нет ресурсов в API")
            continue
        progress.project(project_id, status="running")
        try:
            sync_project(conn, client, settings, project_id, progress=progress)
            progress.project(project_id, status="done", detail="")
        except Exception as error:  # one broken property must not stop the others
            log.exception("project %s failed", project_id)
            errors.append(f"{project_id}: {error}")
            progress.project(project_id, status="error", error=str(error)[:300])
    message = f"properties={properties} projects={len(projects)} errors={len(errors)}"
    if errors:
        message += "\n" + "\n".join(errors[:20])
    with conn:
        conn.execute("UPDATE sync_log SET finished_at=?, ok=?, message=? WHERE id=?",
                     (_now(), int(not errors), message, log_id))
    progress.finish()
    return {"properties": properties, "projects": len(projects), "errors": errors}
