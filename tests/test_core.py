from __future__ import annotations

from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from seo_dashboard import queries
from seo_dashboard.app import create_app
from seo_dashboard.config import Settings
from seo_dashboard.db import connect
from seo_dashboard.ingest import IngestError, ingest_index, ingest_links
from seo_dashboard.properties import parse_site_url, project_sources
from seo_dashboard.sync import sync_all


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, host="127.0.0.1", port=0, timezone=ZoneInfo("Europe/Moscow"),
                    backfill_days=10, backfill_detail_days=5, resync_days=3,
                    telegram_token=None, telegram_chat_id=None)


@pytest.fixture
def conn(settings):
    return connect(settings.db_path)


def test_parse_and_group():
    assert parse_site_url("sc-domain:example.co.uk").root == "example.co.uk"
    p = parse_site_url("https://blog.example.com/")
    assert (p.kind, p.host, p.segment, p.root) == ("prefix", "blog.example.com", "blog.example.com", "example.com")
    assert parse_site_url("https://example.com/ru/").segment == "example.com/ru"


class FakeClient:
    def __init__(self, sites, end):
        self._sites = sites
        self.calls = []
        self.end = end

    def sites(self):
        return [{"siteUrl": s, "permissionLevel": "siteOwner"} for s in self._sites]

    def query(self, site_url, start, end, dimensions, page_contains=None):
        self.calls.append((site_url, tuple(dimensions), page_contains))
        days = []
        d = date.fromisoformat(start)
        while d <= date.fromisoformat(end):
            days.append(d.isoformat())
            d += timedelta(days=1)
        hosts = ["www.example.com", "blog.example.com"]
        if page_contains:
            hosts = [h for h in hosts if f"://{h}/" == page_contains]
        if site_url.startswith("https://"):
            hosts = [site_url.split("/")[2]]
        for day in days:
            for i, host in enumerate(hosts):
                clicks, impressions = 10 * (i + 1), 100 * (i + 1)
                if dimensions == ["date"]:
                    # Aggregate rows: a domain property reports both hosts in one row.
                    continue
                key = {"country": "rus", "query": f"q{i}", "page": f"https://{host}/p"}[dimensions[1]]
                yield {"keys": [day, key], "clicks": clicks, "impressions": impressions, "position": 3.0 + i}
            if dimensions == ["date"]:
                c = sum(10 * (i + 1) for i, _ in enumerate(hosts)) if not page_contains else \
                    10 * (["www.example.com", "blog.example.com"].index(hosts[0]) + 1)
                yield {"keys": [day], "clicks": c, "impressions": c * 10, "position": 4.0}


def test_sync_domain_property_with_subdomain_segments(conn, settings):
    client = FakeClient(["sc-domain:example.com", "https://www.example.com/", "https://other.org/",
                         "sc-creator-profile:instagram.com/someone"], None)
    result = sync_all(conn, client, settings)
    assert conn.execute("SELECT COUNT(*) FROM properties WHERE site_url LIKE 'sc-creator%'").fetchone()[0] == 0
    assert result["errors"] == []
    pid = conn.execute("SELECT id FROM projects WHERE domain='example.com'").fetchone()[0]
    mode, sources = project_sources(conn, pid)
    assert mode == "domain" and [s["site_url"] for s in sources] == ["sc-domain:example.com"]
    # The URL-prefix property of the same domain is not queried: no double counting.
    assert not any(c[0] == "https://www.example.com/" for c in client.calls)
    assert {s for s in queries.segments(conn, pid)} == {"www.example.com", "blog.example.com"}
    whole = queries.performance(conn, pid, days=5)
    blog = queries.performance(conn, pid, days=5, segment="blog.example.com")
    assert whole["totals"]["clicks"] == 30 * 5
    assert blog["totals"]["clicks"] == 20 * 5
    assert [r["key"] for r in blog["pages"]] == ["https://blog.example.com/p"]
    other = conn.execute("SELECT id FROM projects WHERE domain='other.org'").fetchone()[0]
    assert queries.performance(conn, other, days=5)["totals"]["clicks"] == 10 * 5


def test_link_update_detection(conn, settings):
    site = "sc-domain:example.com"
    first = ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-01T10:00:00Z", "total_links": 100,
                                          "domains": [{"domain": "a.com", "links": 5, "target_pages": 1},
                                                      {"domain": "b.com", "links": 3, "target_pages": 1}]})
    assert first.update is None and first.previous_day is None
    same = ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-02T10:00:00Z", "total_links": 100,
                                         "domains": [{"domain": "a.com", "links": 5, "target_pages": 1},
                                                     {"domain": "b.com", "links": 3, "target_pages": 1}]})
    assert same.update is None
    changed = ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-03T10:00:00Z", "total_links": 120,
                                            "domains": [{"domain": "A.com", "links": 7, "target_pages": 1},
                                                        {"domain": "c.com", "links": 2, "target_pages": 1}]})
    u = changed.update
    assert (u["new_domains"], u["lost_domains"], u["changed_domains"], u["delta_total"], u["delta_links"]) == (1, 1, 1, 20, 1)
    assert u["previous_day"] == "2026-12-02"
    # Re-upload on the same day replaces the snapshot and the update.
    again = ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-03T12:00:00Z", "total_links": 100,
                                          "domains": [{"domain": "a.com", "links": 5, "target_pages": 1},
                                                      {"domain": "b.com", "links": 3, "target_pages": 1}]})
    assert again.update is None
    assert conn.execute("SELECT COUNT(*) FROM link_updates").fetchone()[0] == 0
    # An incomplete snapshot is stored but never compared.
    partial = ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-04T10:00:00Z", "complete": False,
                                            "domains": [{"domain": "a.com", "links": 5, "target_pages": 1}]})
    assert partial.update is None
    with pytest.raises(IngestError):
        ingest_links(conn, settings, {"resource_id": site, "domains": [{"domain": "bad domain", "links": 1}]})


def test_index_ingest(conn, settings):
    r = ingest_index(conn, settings, {"resource_id": "https://voice-school.com/", "report_date": "07.12.2026",
                                      "indexed": 1104, "reasons": [{"reason": "Не найдено (404)", "source": "Сайт", "pages": 29},
                                                                   {"reason": "Обнаружена, не проиндексирована", "pages": 36}]})
    assert r == {"site_url": "https://voice-school.com/", "day": "2026-12-07", "indexed": 1104, "not_indexed": 65, "reasons": 2}
    pid = conn.execute("SELECT id FROM projects WHERE domain='voice-school.com'").fetchone()[0]
    data = queries.indexing(conn, pid, days=10_000)
    assert data["series"][0]["indexed"] == 1104 and data["latest"][0]["pages"] == 36


def test_api_requires_token_and_ingests(settings):
    app = create_app(settings, scheduler=False)
    token = app.state.seo.token
    client = TestClient(app)
    body = {"resource_id": "sc-domain:example.com", "domains": [{"domain": "a.com", "links": 1, "target_pages": 1}]}
    assert client.post("/api/ingest/links", json=body).status_code == 401
    assert client.post("/api/ingest/links", json=body, headers={"Authorization": "Bearer nope"}).status_code == 401
    ok = client.post("/api/ingest/links", json=body, headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and ok.json()["domains"] == 1
    bad = client.post("/api/ingest/index", json={"resource_id": "sc-domain:example.com", "indexed": -1},
                      headers={"Authorization": f"Bearer {token}"})
    assert bad.status_code == 422
    props = client.get("/api/ingest/properties", headers={"Authorization": f"Bearer {token}"}).json()
    assert props["properties"][0]["site_url"] == "sc-domain:example.com"
    projects = client.get("/api/projects").json()
    assert projects[0]["domain"] == "example.com" and projects[0]["links"]["domain_count"] == 1
    assert client.get("/").status_code == 200
    assert client.get(f"/api/projects/{projects[0]['id']}/links").json()["domains"][0]["domain"] == "a.com"


def test_sync_progress_reports_each_project(conn, settings):
    from seo_dashboard.sync import SyncProgress

    progress = SyncProgress()
    client = FakeClient(["sc-domain:example.com", "https://other.org/"], None)
    ingest_links(conn, settings, {"site_url": "https://extension-only.net/", "total_links": 1,
                                  "domains": [{"domain": "a.com", "links": 1}], "complete": True})
    sync_all(conn, client, settings, progress=progress)
    snap = progress.snapshot()
    assert snap["running"] is False and snap["stage"] == "done"
    by_domain = {p["domain"]: p for p in snap["projects"]}
    assert by_domain["example.com"]["status"] == "done"
    # 4 requests for the property + 3 per subdomain (www, blog)
    assert by_domain["example.com"]["done"] == by_domain["example.com"]["total"] == 4 + 3 * 2
    assert by_domain["other.org"]["status"] == "done"
    assert by_domain["extension-only.net"]["status"] == "skipped"


def test_link_domain_table(conn, settings):
    site = "sc-domain:example.com"
    for day, rows in [("2026-12-01", {"a.com": 5, "b.com": 3}),
                      ("2026-12-02", {"a.com": 5, "b.com": 3}),
                      ("2026-12-05", {"a.com": 7, "c.com": 2})]:
        ingest_links(conn, settings, {"resource_id": site, "captured_at": f"{day}T10:00:00Z", "total_links": sum(rows.values()),
                                      "domains": [{"domain": d, "links": n, "target_pages": 1} for d, n in rows.items()]})
    pid = conn.execute("SELECT id FROM projects WHERE domain='example.com'").fetchone()[0]
    data = queries.links(conn, pid, days=3650)
    assert data["gsc"] == site and data["previous_day"] == "2026-12-02" and data["base_day"] == "2026-12-01"
    by = {r["domain"]: r for r in data["domains"]}
    assert (by["a.com"]["links"], by["a.com"]["delta"], by["a.com"]["age_days"], by["a.com"]["status"]) == (7, 2, 4, "")
    assert (by["c.com"]["status"], by["c.com"]["delta"], by["c.com"]["first_seen"], by["c.com"]["age_days"]) == ("new", 2, "2026-12-05", 0)
    assert (by["b.com"]["status"], by["b.com"]["links"], by["b.com"]["delta"]) == ("lost", 0, -3)
    assert data["max_age"] == 4 and data["new_day"] == "2026-12-05"
    # The next day brings no new domains: c.com keeps its "new" tag until a newer domain shows up.
    ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-06T10:00:00Z", "total_links": 9,
                                  "domains": [{"domain": "a.com", "links": 7, "target_pages": 1}, {"domain": "c.com", "links": 2, "target_pages": 1}]})
    by = {r["domain"]: r for r in queries.links(conn, pid, days=3650)["domains"]}
    assert (by["c.com"]["status"], by["a.com"]["status"]) == ("new", "")
    ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-08T10:00:00Z", "total_links": 10,
                                  "domains": [{"domain": "a.com", "links": 7, "target_pages": 1}, {"domain": "c.com", "links": 2, "target_pages": 1},
                                              {"domain": "d.com", "links": 1, "target_pages": 1}]})
    by = {r["domain"]: r for r in queries.links(conn, pid, days=3650)["domains"]}
    assert (by["d.com"]["status"], by["c.com"]["status"]) == ("new", "")


def test_no_new_tag_on_first_capture(conn, settings):
    site = "sc-domain:example.com"
    ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-01T10:00:00Z", "total_links": 8,
                                  "domains": [{"domain": "a.com", "links": 5}, {"domain": "b.com", "links": 3}]})
    pid = conn.execute("SELECT id FROM projects WHERE domain='example.com'").fetchone()[0]
    data = queries.links(conn, pid, days=3650)
    assert data["new_day"] is None and all(r["status"] == "" for r in data["domains"])


def test_breakdown_by_country_per_day(conn, settings):
    client = FakeClient(["sc-domain:example.com"], None)
    sync_all(conn, client, settings)
    pid = conn.execute("SELECT id FROM projects WHERE domain='example.com'").fetchone()[0]
    data = queries.breakdown(conn, pid, "country", days=5)
    assert len(data["days"]) == 5 and [s["key"] for s in data["series"]] == ["rus"]
    assert data["series"][0]["clicks"] == [30] * 5 and data["total"] == [30] * 5
    one = queries.breakdown(conn, pid, "page", days=5, key="https://blog.example.com/p")
    assert one["series"][0]["clicks"] == [20] * 5


def test_scheduled_run_once_a_day_at_midnight_cet(settings):
    from dataclasses import replace
    from datetime import datetime
    from seo_dashboard.app import scheduled_run_due

    cet = ZoneInfo("Europe/Berlin")
    s = replace(settings, sync_hour=0, sync_timezone=cet)
    at = lambda h, m=30, d=10: datetime(2026, 12, d, h, m, tzinfo=cet)
    assert scheduled_run_due(s, at(0, 1), None)                              # first run ever
    assert not scheduled_run_due(s, at(0, 5), at(0, 1).isoformat())          # already ran after midnight
    assert scheduled_run_due(s, at(0, 5), at(23, 0, d=9).isoformat())        # last run was yesterday evening
    moscow_now = datetime(2026, 12, 10, 2, 30, tzinfo=settings.timezone)     # 00:30 CET
    assert scheduled_run_due(s, moscow_now, at(23, 0, d=9).isoformat())
    assert not scheduled_run_due(s, at(23, 59, d=10), at(0, 1).isoformat())


def test_link_history_import_rebuilds_updates(conn, settings):
    from seo_dashboard.ingest import ingest_link_history

    site = "sc-domain:example.com"
    # The dashboard's own collection today...
    ingest_links(conn, settings, {"resource_id": site, "captured_at": "2026-12-10T10:00:00Z", "total_links": 9,
                                  "domains": [{"domain": "a.com", "links": 7}, {"domain": "c.com", "links": 2}]})
    # ...then the extension's older history arrives.
    out = ingest_link_history(conn, settings, {
        "resource_id": site,
        "days": [{"captured_at": "2026-11-01T09:00:00Z", "domains": [{"domain": "a.com", "links": 5}, {"domain": "b.com", "links": 3}]},
                 {"captured_at": "2026-11-20T09:00:00Z", "domains": [{"domain": "a.com", "links": 6}, {"domain": "b.com", "links": 3}]},
                 {"captured_at": "2026-12-10T08:00:00Z", "domains": [{"domain": "zzz.com", "links": 1}]}],
        "first_seen": {"a.com": "2026-10-15T12:00:00.000Z", "c.com": "2026-11-25T12:00:00.000Z"}})
    assert (out["imported_days"], out["skipped_days"], out["updates"]) == (2, 1, 2)
    ups = {r["day"]: dict(r) for r in conn.execute("SELECT * FROM link_updates")}
    assert ups["2026-11-20"]["seen"] == 1 and ups["2026-12-10"]["seen"] == 0
    assert (ups["2026-12-10"]["new_domains"], ups["2026-12-10"]["lost_domains"], ups["2026-12-10"]["previous_day"]) == (1, 1, "2026-11-20")
    pid = conn.execute("SELECT id FROM projects WHERE domain='example.com'").fetchone()[0]
    by = {r["domain"]: r for r in queries.links(conn, pid, days=3650)["domains"]}
    assert by["a.com"]["first_seen"] == "2026-10-15" and by["c.com"]["first_seen"] == "2026-11-25"
    assert by["a.com"]["delta"] == 1 and by["b.com"]["status"] == "lost"
    # Importing again changes nothing.
    again = ingest_link_history(conn, settings, {"resource_id": site, "days": [{"captured_at": "2026-11-01T09:00:00Z", "domains": []}]})
    assert again["imported_days"] == 0 and conn.execute("SELECT COUNT(*) FROM link_updates").fetchone()[0] == 2


def test_overview_new_domains_match_links_table(conn, settings):
    """The card's "+N" counts exactly the domains the links table tags "new", for all projects in one query."""
    def snap(site, day, names):
        ingest_links(conn, settings, {"resource_id": site, "captured_at": f"{day}T10:00:00Z", "total_links": len(names),
                                      "domains": [{"domain": d, "links": 1, "target_pages": 1} for d in names]})
    snap("sc-domain:example.com", "2026-12-01", ["a.com", "b.com"])
    snap("sc-domain:example.com", "2026-12-04", ["a.com", "c.com", "d.com"])
    snap("sc-domain:example.com", "2026-12-05", ["a.com", "c.com", "d.com"])  # no newer domains: c, d stay new
    snap("https://other.org/", "2026-12-03", ["x.com", "y.com"])              # first capture only: nothing new
    snap("https://third.net/", "2026-12-01", ["x.com"])
    snap("https://third.net/", "2026-12-06", ["x.com", "z.com"])
    overview = {p["domain"]: p for p in queries.projects_overview(conn, days=7)}
    assert overview["example.com"]["new_domains"] == {"count": 2, "day": "2026-12-04", "latest_day": "2026-12-05"}
    assert overview["other.org"]["new_domains"] == {"count": 0, "day": None, "latest_day": "2026-12-03"}
    assert overview["third.net"]["new_domains"]["count"] == 1
    for p in overview.values():
        table = queries.links(conn, p["id"], days=3650)["domains"]
        assert p["new_domains"]["count"] == sum(r["status"] == "new" for r in table)


def test_link_update_days_group_projects_once(conn, settings):
    def snap(site, day, domains):
        ingest_links(conn, settings, {"resource_id": site, "captured_at": f"{day}T10:00:00Z",
                                      "domains": [{"domain": d, "links": 1, "target_pages": 1} for d in domains]})
    # One project seen through two properties, plus a second project.
    for site in ("sc-domain:voice-school.com", "https://voice-school.com/", "sc-domain:other.org"):
        snap(site, "2026-12-01", ["a.com"])
        snap(site, "2026-12-02", ["a.com", "b.com"])
    snap("sc-domain:other.org", "2026-12-03", ["a.com"])
    days = queries.link_update_days(conn)
    assert days == [{"day": "2026-12-03", "count": 1, "sites": ["other.org"]},
                    {"day": "2026-12-02", "count": 2, "sites": ["other.org", "voice-school.com"]}]
    assert queries.link_update_days(conn, limit=1) == days[:1]
    assert queries.last_links_check(conn) == "2026-12-03T10:00:00+00:00"
