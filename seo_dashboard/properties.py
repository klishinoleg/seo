"""Grouping Search Console properties into projects by registrable domain."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from urllib.parse import urlsplit

import tldextract

# Offline public-suffix snapshot bundled with tldextract: no network on startup.
_extract = tldextract.TLDExtract(suffix_list_urls=())


@dataclass(frozen=True)
class ParsedProperty:
    site_url: str
    kind: str      # 'domain' | 'prefix'
    host: str
    segment: str
    root: str


def root_domain(host: str) -> str:
    host = host.lower().strip(".")
    parts = _extract(host)
    root = getattr(parts, "top_domain_under_public_suffix", None) or parts.registered_domain
    return root or host


def parse_site_url(site_url: str) -> ParsedProperty:
    if site_url.startswith("sc-domain:"):
        host = site_url[len("sc-domain:"):].lower()
        return ParsedProperty(site_url, "domain", host, host, root_domain(host))
    parts = urlsplit(site_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"Unknown Search Console property: {site_url}")
    host = parts.hostname.lower()
    path = parts.path.rstrip("/")
    segment = host + path  # a sub-folder property is its own segment
    return ParsedProperty(site_url, "prefix", host, segment, root_domain(host))


def ensure_property(conn: sqlite3.Connection, site_url: str, permission_level: str | None = None,
                    in_api: bool | None = None) -> sqlite3.Row:
    parsed = parse_site_url(site_url)
    conn.execute("INSERT OR IGNORE INTO projects(domain) VALUES (?)", (parsed.root,))
    project_id = conn.execute("SELECT id FROM projects WHERE domain = ?", (parsed.root,)).fetchone()[0]
    conn.execute(
        """INSERT INTO properties(site_url, project_id, kind, host, segment, permission_level, in_api)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(site_url) DO UPDATE SET
             permission_level = COALESCE(excluded.permission_level, properties.permission_level),
             in_api = CASE WHEN ? IS NULL THEN properties.in_api ELSE excluded.in_api END""",
        (site_url, project_id, parsed.kind, parsed.host, parsed.segment, permission_level,
         int(bool(in_api)), in_api),
    )
    return conn.execute("SELECT * FROM properties WHERE site_url = ?", (site_url,)).fetchone()


def project_sources(conn: sqlite3.Connection, project_id: int) -> tuple[str, list[sqlite3.Row]]:
    """Which properties feed a project's numbers.

    'domain' mode: the project has a domain property covering every subdomain; it is the only
    source, and subdomain segments are cut from it by page URL. URL-prefix properties are then
    ignored so nothing is counted twice.
    'prefix' mode: no domain property, so each URL-prefix property is one segment and the project
    total is their sum.
    """
    rows = conn.execute(
        "SELECT * FROM properties WHERE project_id = ? ORDER BY kind, site_url", (project_id,)
    ).fetchall()
    domain_rows = [r for r in rows if r["kind"] == "domain"]
    if domain_rows:
        root = conn.execute("SELECT domain FROM projects WHERE id = ?", (project_id,)).fetchone()[0]
        best = next((r for r in domain_rows if r["host"] == root), domain_rows[0])
        return "domain", [best]
    return "prefix", rows
