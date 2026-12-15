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
        "gsc": _perf_resource(conn, project_id, segment),
        "totals": _totals(conn, project_id, where, params, start, end),
        "previous": _totals(conn, project_id, where, params, prev_start, prev_end),
        "series": series,
        "countries": top_of("country"),
        "pages": top_of("page"),
        "queries": top_of("query"),
    }


def _perf_resource(conn: sqlite3.Connection, project_id: int, segment: str | None) -> str | None:
    """The Search Console property whose Performance report matches the selection."""
    mode, sources = project_sources(conn, project_id)
    if segment and mode == "prefix":
        match = [r["site_url"] for r in sources if r["segment"] == segment]
        if match:
            return match[0]
    return sources[0]["site_url"] if sources else None


def breakdown(conn: sqlite3.Connection, project_id: int, dim: str, days: int = 28, segment: str | None = None,
              key: str | None = None, top: int = 6) -> dict[str, Any]:
    """Daily clicks/impressions per country, page or query.

    With key: that one key, day by day. Without: the top keys of the period by clicks, each day by
    day, plus the project total so the chart can show the rest as "other".
    """
    if dim not in ("country", "page", "query"):
        raise ValueError(dim)
    start, end, _, _ = _period(conn, project_id, days)
    where, params = _segment_sql(conn, project_id, segment)
    first = date.fromisoformat(start)
    days_list = [(first + timedelta(days=i)).isoformat() for i in range((date.fromisoformat(end) - first).days + 1)]
    if key is not None:
        keys = [key]
    else:
        keys = [r[0] for r in conn.execute(
            f"""SELECT key FROM perf_daily WHERE project_id=? AND dim=? AND {where} AND day BETWEEN ? AND ?
                GROUP BY key ORDER BY SUM(clicks) DESC, SUM(impressions) DESC LIMIT ?""",
            [project_id, dim, *params, start, end, top])]
    series = []
    for k in keys:
        by_day = {r[0]: (r[1], r[2], r[3]) for r in conn.execute(
            f"""SELECT day, SUM(clicks), SUM(impressions), SUM(pos_sum) FROM perf_daily
                WHERE project_id=? AND dim=? AND {where} AND key=? AND day BETWEEN ? AND ? GROUP BY day""",
            [project_id, dim, *params, k, start, end])}
        series.append({
            "key": k,
            "clicks": [by_day.get(d, (0, 0, 0))[0] for d in days_list],
            "impressions": [by_day.get(d, (0, 0, 0))[1] for d in days_list],
            "position": [(by_day[d][2] / by_day[d][1]) if d in by_day and by_day[d][1] else None for d in days_list],
        })
    # Detail dims (page, query) are kept for fewer days than totals: days without any detail rows
    # are null, not zero.
    covered = {r[0] for r in conn.execute(
        f"SELECT DISTINCT day FROM perf_daily WHERE project_id=? AND dim=? AND {where} AND day BETWEEN ? AND ?",
        [project_id, dim, *params, start, end])}
    totals = {r[0]: r[1] for r in conn.execute(
        f"""SELECT day, SUM(clicks) FROM perf_daily WHERE project_id=? AND dim='total' AND {where}
            AND day BETWEEN ? AND ? GROUP BY day""", [project_id, *params, start, end])}
    for s in series:
        s["clicks"] = [v if d in covered else None for v, d in zip(s["clicks"], days_list)]
        s["impressions"] = [v if d in covered else None for v, d in zip(s["impressions"], days_list)]
    return {"dim": dim, "days": days_list, "series": series,
            "total": [totals.get(d) if d in covered else None for d in days_list]}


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
        "SELECT site_url FROM properties WHERE project_id=? AND kind='domain' ORDER BY rowid", (project_id,))]
    if domain_rows:
        return domain_rows[:1], not segment
    return [r[0] for r in conn.execute("SELECT site_url FROM properties WHERE project_id=?", (project_id,))], not segment


def links(conn: sqlite3.Connection, project_id: int, segment: str | None = None, days: int = 180,
          with_domains: bool = True) -> dict[str, Any]:
    sites, exact = _report_properties(conn, project_id, segment)
    if not sites:
        return {"sites": [], "exact": exact, "gsc": None, "series": [], "updates": [], "domains": []}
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
    domains = _domain_table(conn, sites, since) if with_domains else None
    return {"sites": sites, "exact": exact, "gsc": sites[0], "series": series, "updates": updates,
            **(domains or {"domains": []})}


def _snapshot_links(conn: sqlite3.Connection, ids: list[int]) -> dict[str, tuple[int, int]]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {r[0]: (r[1], r[2]) for r in conn.execute(
        f"SELECT domain, SUM(links), SUM(target_pages) FROM link_domains WHERE snapshot_id IN ({marks}) GROUP BY domain", ids)}


def _domain_table(conn: sqlite3.Connection, sites: list[str], since: str) -> dict[str, Any]:
    """Every referring domain of the latest snapshot, plus domains lost since the previous one.

    Per domain: links now, change since the previous complete snapshot, change since the first
    snapshot of the period, target pages, the day it was first seen and its age in days.
    """
    marks = ",".join("?" * len(sites))
    latest_day = conn.execute(f"SELECT MAX(day) FROM link_snapshots WHERE site_url IN ({marks})", sites).fetchone()[0]
    if not latest_day:
        return {"domains": [], "latest_day": None, "previous_day": None, "base_day": None, "max_age": 0}

    def ids_on(day: str | None) -> list[int]:
        if not day:
            return []
        return [r[0] for r in conn.execute(
            f"SELECT id FROM link_snapshots WHERE site_url IN ({marks}) AND day=?", [*sites, day])]

    previous_day = conn.execute(
        f"SELECT MAX(day) FROM link_snapshots WHERE site_url IN ({marks}) AND day < ? AND complete=1",
        [*sites, latest_day]).fetchone()[0]
    base_day = conn.execute(
        f"SELECT MIN(day) FROM link_snapshots WHERE site_url IN ({marks}) AND day >= ? AND day < ? AND complete=1",
        [*sites, since, latest_day]).fetchone()[0]
    now, prev, base = _snapshot_links(conn, ids_on(latest_day)), _snapshot_links(conn, ids_on(previous_day)), \
        _snapshot_links(conn, ids_on(base_day))
    first_seen = {r[0]: r[1] for r in conn.execute(
        f"""SELECT domain, MIN(day) FROM (
              SELECT d.domain, s.day FROM link_domains d JOIN link_snapshots s ON s.id=d.snapshot_id WHERE s.site_url IN ({marks})
              UNION ALL SELECT domain, day FROM link_first_seen WHERE site_url IN ({marks}))
            GROUP BY domain""", [*sites, *sites])}
    latest = date.fromisoformat(latest_day)
    # "New" = found in the latest links update: every current domain whose first-seen day is the
    # most recent first-seen day of the project. They stay "new" until the next update brings
    # newer domains. When all current domains share one first-seen day (first capture), none is new.
    seen_days = {first_seen[d] for d in now if first_seen.get(d)}
    newest_day = max(seen_days) if len(seen_days) > 1 else None
    rows = []
    for domain in sorted(set(now) | set(prev)):
        links_now, target = now.get(domain, (0, 0))
        seen = first_seen.get(domain)
        status = "lost" if domain not in now else ("new" if newest_day and seen == newest_day else "")
        rows.append({
            "domain": domain, "links": links_now, "target_pages": target, "status": status,
            "prev_links": prev[domain][0] if domain in prev else None,
            "delta": (links_now - prev.get(domain, (0, 0))[0]) if previous_day else None,
            "delta_period": (links_now - base.get(domain, (0, 0))[0]) if base_day else None,
            "first_seen": seen, "age_days": (latest - date.fromisoformat(seen)).days if seen else None,
        })
    rows.sort(key=lambda r: -r["links"])
    return {"domains": rows, "latest_day": latest_day, "previous_day": previous_day, "base_day": base_day,
            "new_day": newest_day, "max_age": max((r["age_days"] or 0 for r in rows), default=0)}


def indexing(conn: sqlite3.Connection, project_id: int, segment: str | None = None, days: int = 180) -> dict[str, Any]:
    sites, exact = _report_properties(conn, project_id, segment)
    if not sites:
        return {"sites": [], "exact": exact, "gsc": None, "series": [], "reasons": [], "latest": []}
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
    return {"sites": sites, "exact": exact, "gsc": sites[0], "series": series, "reasons": reasons, "latest": latest}


def new_domains_by_project(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    """Referring domains found in each project's latest links update, for every project at once.

    Same rule as the green "new" chip of the links table: among the domains of the latest snapshot,
    those whose first-seen day is the newest first-seen day. One query for all projects; first-seen
    days are looked up per current domain through the link_domains(domain) index.
    """
    sites: dict[int, list[str]] = {}
    has_domain: set[int] = set()
    for pid, site, kind in conn.execute("SELECT project_id, site_url, kind FROM properties ORDER BY rowid"):
        # Mirrors _report_properties(segment=None): the first domain property, else every property.
        if kind == "domain":
            if pid not in has_domain:
                has_domain.add(pid)
                sites[pid] = [site]
        elif pid not in has_domain:
            sites.setdefault(pid, []).append(site)
    pairs = [(pid, site) for pid, urls in sites.items() for site in urls]
    if not pairs:
        return {}
    values = ",".join("(?,?)" for _ in pairs)
    rows = conn.execute(
        f"""WITH sel(pid, site) AS (VALUES {values}),
            latest AS (SELECT sel.pid, MAX(s.day) day FROM sel JOIN link_snapshots s ON s.site_url=sel.site GROUP BY sel.pid),
            cur AS (SELECT DISTINCT sel.pid, d.domain FROM latest
                    JOIN sel ON sel.pid=latest.pid
                    JOIN link_snapshots s ON s.site_url=sel.site AND s.day=latest.day
                    JOIN link_domains d ON d.snapshot_id=s.id),
            seen AS (SELECT cur.pid, MIN(
                       (SELECT MIN(s.day) FROM link_domains d JOIN link_snapshots s ON s.id=d.snapshot_id
                          JOIN sel ON sel.site=s.site_url AND sel.pid=cur.pid WHERE d.domain=cur.domain),
                       COALESCE((SELECT MIN(f.day) FROM link_first_seen f JOIN sel ON sel.site=f.site_url AND sel.pid=cur.pid
                                 WHERE f.domain=cur.domain), '9999-12-31')) day
                     FROM cur)
            SELECT seen.pid, latest.day latest_day, seen.day, COUNT(*) n FROM seen JOIN latest ON latest.pid=seen.pid
            GROUP BY seen.pid, seen.day""", [v for pair in pairs for v in pair]).fetchall()
    out: dict[int, dict[str, Any]] = {}
    for pid, latest_day, day, n in rows:
        cur = out.setdefault(pid, {"latest_day": latest_day, "days": {}})
        cur["days"][day] = n
    result = {}
    for pid, info in out.items():
        days = info["days"]
        # A single first-seen day means the first capture: nothing is "new" yet.
        newest = max(days) if len(days) > 1 else None
        result[pid] = {"count": days[newest] if newest else 0, "day": newest, "latest_day": info["latest_day"]}
    return result


def projects_overview(conn: sqlite3.Connection, days: int = 28) -> list[dict[str, Any]]:
    out = []
    new_domains = new_domains_by_project(conn)
    for project in conn.execute("SELECT id, domain FROM projects ORDER BY domain").fetchall():
        pid = project["id"]
        perf = performance(conn, pid, days=days, top=0)
        link_data = links(conn, pid, days=days * 2, with_domains=False)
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
            "daily": [{"day": r["day"], "clicks": r["clicks"], "impressions": r["impressions"]} for r in perf["series"]],
            "links": last_links, "last_update": link_data["updates"][0]["day"] if link_data["updates"] else None,
            "index": last_index, "new_domains": new_domains.get(pid),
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
    return {"updates": updates, "unseen": unseen, "by_day": by_day,
            "days": link_update_days(conn), "last_check": last_links_check(conn)}


def last_links_check(conn: sqlite3.Connection) -> str | None:
    """When the extension last uploaded a links snapshot (ISO time with offset)."""
    return conn.execute("SELECT MAX(captured_at) FROM link_snapshots").fetchone()[0]


def link_update_days(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    """Link updates grouped by day: which projects changed that day, newest day first.

    A project with several properties (sc-domain: and https://) counts once a day.
    """
    rows = conn.execute(
        """SELECT u.day, pr.domain FROM link_updates u
           JOIN properties p ON p.site_url=u.site_url JOIN projects pr ON pr.id=p.project_id
           WHERE u.day IN (SELECT DISTINCT day FROM link_updates ORDER BY day DESC LIMIT ?)
           GROUP BY u.day, pr.id ORDER BY u.day DESC, pr.domain""", (limit,)).fetchall()
    days: dict[str, list[str]] = {}
    for day, domain in rows:
        days.setdefault(day, []).append(domain)
    return [{"day": day, "count": len(sites), "sites": sites} for day, sites in days.items()]
