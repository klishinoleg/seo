"""Read models for the dashboard and MCP tools."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .properties import project_sources


def _rows(cursor) -> list[dict[str, Any]]:
    return [dict(r) for r in cursor]


def _period(conn: sqlite3.Connection, project_id: int, days: int) -> tuple[str, str, str, str]:
    """Current and previous periods, anchored on the last day that has data."""
    last = conn.execute("SELECT MAX(day) FROM perf_daily WHERE project_id=? AND dim='total'", (project_id,)).fetchone()[0]
    end = date.fromisoformat(last) if last else date.today() - timedelta(days=3)
    start = end - timedelta(days=days - 1)
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    return start.isoformat(), end.isoformat(), prev_start.isoformat(), prev_end.isoformat()


def _segment_sql(conn: sqlite3.Connection, project_id: int, segment: str | None) -> tuple[str, list]:
    if segment:
        return "segment = ?", [segment]
    mode, _ = project_sources(conn, project_id)
    has_whole = conn.execute("SELECT 1 FROM perf_daily WHERE project_id=? AND segment='' LIMIT 1", (project_id,)).fetchone()
    if mode == "domain" or has_whole:
        return "segment = ''", []
    return "segment != ''", []


def segments(conn: sqlite3.Connection, project_id: int) -> list[str]:
    perf = {r[0] for r in conn.execute("SELECT DISTINCT segment FROM perf_daily WHERE project_id=? AND segment != ''", (project_id,))}
    props = {r[0] for r in conn.execute("SELECT segment FROM properties WHERE project_id=? AND kind='prefix'", (project_id,))}
    return sorted(perf | props)


def _totals(conn, project_id, where, params, start, end) -> dict[str, Any]:
    row = conn.execute(
        f"""SELECT COALESCE(SUM(clicks),0) clicks, COALESCE(SUM(impressions),0) impressions, COALESCE(SUM(pos_sum),0) pos_sum
            FROM perf_daily WHERE project_id=? AND dim='total' AND {where} AND day BETWEEN ? AND ?""",
        [project_id, *params, start, end]).fetchone()
    impressions = row["impressions"]
    return {"clicks": row["clicks"], "impressions": impressions,
            "ctr": row["clicks"] / impressions if impressions else 0,
            "position": row["pos_sum"] / impressions if impressions else None}


def performance(conn: sqlite3.Connection, project_id: int, days: int = 28, segment: str | None = None,
                top: int = 50) -> dict[str, Any]:
    start, end, prev_start, prev_end = _period(conn, project_id, days)
    where, params = _segment_sql(conn, project_id, segment)
    base = [project_id, *params]
    series = _rows(conn.execute(
        f"""SELECT day, SUM(clicks) clicks, SUM(impressions) impressions,
                   CASE WHEN SUM(impressions) > 0 THEN SUM(pos_sum)/SUM(impressions) END position
            FROM perf_daily WHERE project_id=? AND dim='total' AND {where} AND day BETWEEN ? AND ?
            GROUP BY day ORDER BY day""", [*base, start, end]))

    def top_of(dim: str) -> list[dict[str, Any]]:
        current = _rows(conn.execute(
            f"""SELECT key, SUM(clicks) clicks, SUM(impressions) impressions,
                       CASE WHEN SUM(impressions) > 0 THEN SUM(pos_sum)/SUM(impressions) END position
                FROM perf_daily WHERE project_id=? AND dim=? AND {where} AND day BETWEEN ? AND ?
                GROUP BY key ORDER BY clicks DESC, impressions DESC LIMIT ?""", [project_id, dim, *params, start, end, top]))
        if current:
            keys = [r["key"] for r in current]
            marks = ",".join("?" * len(keys))
            previous = {r["key"]: r["clicks"] for r in conn.execute(
                f"""SELECT key, SUM(clicks) clicks FROM perf_daily WHERE project_id=? AND dim=? AND {where}
                    AND day BETWEEN ? AND ? AND key IN ({marks}) GROUP BY key""",
                [project_id, dim, *params, prev_start, prev_end, *keys])}
            for r in current:
                r["clicks_prev"] = previous.get(r["key"], 0)
        return current

    return {
        "period": {"start": start, "end": end, "prev_start": prev_start, "prev_end": prev_end, "days": days},
        "segment": segment or "",
        "totals": _totals(conn, project_id, where, params, start, end),
        "previous": _totals(conn, project_id, where, params, prev_start, prev_end),
        "series": series,
        "countries": top_of("country"),
        "pages": top_of("page"),
        "queries": top_of("query"),
    }


def _report_properties(conn: sqlite3.Connection, project_id: int, segment: str | None) -> tuple[list[str], bool]:
    """Properties whose Links / Page indexing reports describe the selection.

    Returns (site_urls, exact). exact=False means there is no separate report for the chosen
    subdomain, so the project-wide one is shown instead.
    """
    if segment:
        rows = [r[0] for r in conn.execute(
            "SELECT site_url FROM properties WHERE project_id=? AND kind='prefix' AND segment=?", (project_id, segment))]
        if rows:
            return rows, True
    domain_rows = [r[0] for r in conn.execute(
        "SELECT site_url FROM properties WHERE project_id=? AND kind='domain'", (project_id,))]
    if domain_rows:
        return domain_rows[:1], not segment
    return [r[0] for r in conn.execute("SELECT site_url FROM properties WHERE project_id=?", (project_id,))], not segment


def links(conn: sqlite3.Connection, project_id: int, segment: str | None = None, days: int = 180) -> dict[str, Any]:
    sites, exact = _report_properties(conn, project_id, segment)
    if not sites:
        return {"sites": [], "exact": exact, "series": [], "updates": [], "domains": []}
    marks = ",".join("?" * len(sites))
    since = (date.today() - timedelta(days=days)).isoformat()
    series = _rows(conn.execute(
        f"""SELECT day, SUM(total_links) total_links, SUM(domain_count) domain_count, SUM(domain_links) domain_links,
                   MIN(complete) complete
            FROM link_snapshots WHERE site_url IN ({marks}) AND day >= ? GROUP BY day ORDER BY day""", [*sites, since]))
    updates = _rows(conn.execute(
        f"SELECT * FROM link_updates WHERE site_url IN ({marks}) ORDER BY day DESC LIMIT 60", sites))
    for update in updates[:20]:
        update["events"] = _rows(conn.execute(
            "SELECT domain, kind, links_before, links_after FROM link_events WHERE update_id=? ORDER BY kind, domain LIMIT 200",
            (update["id"],)))
    latest = _rows(conn.execute(
        f"""SELECT d.domain, SUM(d.links) links, SUM(d.target_pages) target_pages,
                   (SELECT MIN(s2.day) FROM link_domains d2 JOIN link_snapshots s2 ON s2.id=d2.snapshot_id
                     WHERE d2.domain=d.domain AND s2.site_url IN ({marks})) first_seen
            FROM link_domains d JOIN link_snapshots s ON s.id=d.snapshot_id
            WHERE s.id IN (SELECT id FROM link_snapshots ls WHERE ls.site_url IN ({marks})
                           AND ls.day = (SELECT MAX(day) FROM link_snapshots WHERE site_url = ls.site_url))
            GROUP BY d.domain ORDER BY links DESC LIMIT 500""", [*sites, *sites]))
    return {"sites": sites, "exact": exact, "series": series, "updates": updates, "domains": latest}


def indexing(conn: sqlite3.Connection, project_id: int, segment: str | None = None, days: int = 180) -> dict[str, Any]:
    sites, exact = _report_properties(conn, project_id, segment)
    if not sites:
        return {"sites": [], "exact": exact, "series": [], "reasons": [], "latest": []}
    marks = ",".join("?" * len(sites))
    since = (date.today() - timedelta(days=days)).isoformat()
    series = _rows(conn.execute(
        f"""SELECT day, SUM("indexed") AS "indexed", SUM(not_indexed) AS not_indexed FROM index_daily
            WHERE site_url IN ({marks}) AND day >= ? GROUP BY day ORDER BY day""", [*sites, since]))
    reasons = _rows(conn.execute(
        f"""SELECT day, reason, SUM(pages) pages FROM index_reasons WHERE site_url IN ({marks}) AND day >= ?
            GROUP BY day, reason ORDER BY day""", [*sites, since]))
    last_day = series[-1]["day"] if series else None
    latest = _rows(conn.execute(
        f"""SELECT reason, MAX(source) source, SUM(pages) pages FROM index_reasons
            WHERE site_url IN ({marks}) AND day = ? GROUP BY reason ORDER BY pages DESC""", [*sites, last_day])) if last_day else []
    return {"sites": sites, "exact": exact, "series": series, "reasons": reasons, "latest": latest}


def projects_overview(conn: sqlite3.Connection, days: int = 28) -> list[dict[str, Any]]:
    out = []
    for project in conn.execute("SELECT id, domain FROM projects ORDER BY domain").fetchall():
        pid = project["id"]
        perf = performance(conn, pid, days=days, top=0)
        link_data = links(conn, pid, days=days * 2)
        index_data = indexing(conn, pid, days=days * 2)
        props = _rows(conn.execute(
            "SELECT site_url, kind, segment, permission_level, in_api, last_perf_sync FROM properties WHERE project_id=? ORDER BY kind, site_url",
            (pid,)))
        last_links = link_data["series"][-1] if link_data["series"] else None
        last_index = index_data["series"][-1] if index_data["series"] else None
        out.append({
            "id": pid, "domain": project["domain"], "properties": props, "segments": segments(conn, pid),
            "period": perf["period"], "totals": perf["totals"], "previous": perf["previous"],
            "spark": [r["clicks"] for r in perf["series"]],
            "links": last_links, "last_update": link_data["updates"][0]["day"] if link_data["updates"] else None,
            "index": last_index,
        })
    return out


def link_feed(conn: sqlite3.Connection, limit: int = 100) -> dict[str, Any]:
    updates = _rows(conn.execute(
        """SELECT u.*, p.project_id, pr.domain project FROM link_updates u
           JOIN properties p ON p.site_url=u.site_url JOIN projects pr ON pr.id=p.project_id
           ORDER BY u.day DESC, u.id DESC LIMIT ?""", (limit,)))
    unseen = conn.execute("SELECT COUNT(*) FROM link_updates WHERE seen=0").fetchone()[0]
    # Days when several projects changed at once look like a Google-wide links refresh.
    by_day = _rows(conn.execute(
        """SELECT u.day, COUNT(DISTINCT p.project_id) projects, SUM(u.new_domains) new_domains,
                  SUM(u.lost_domains) lost_domains, SUM(u.delta_links) delta_links
           FROM link_updates u JOIN properties p ON p.site_url=u.site_url
           GROUP BY u.day ORDER BY u.day DESC LIMIT 60"""))
    return {"updates": updates, "unseen": unseen, "by_day": by_day}
