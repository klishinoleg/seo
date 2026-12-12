"""SQLite schema and connection helper."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- One project per registrable domain: example.com groups sc-domain:example.com,
-- https://www.example.com/, https://blog.example.com/ and so on.
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY,
    domain      TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Search Console properties (resources).
CREATE TABLE IF NOT EXISTS properties (
    site_url          TEXT PRIMARY KEY,           -- sc-domain:example.com or https://sub.example.com/
    project_id        INTEGER NOT NULL REFERENCES projects(id),
    kind              TEXT NOT NULL CHECK (kind IN ('domain', 'prefix')),
    host              TEXT NOT NULL,              -- example.com for domain properties, sub.example.com for prefixes
    segment           TEXT NOT NULL,              -- label used by the subdomain filter
    permission_level  TEXT,
    in_api            INTEGER NOT NULL DEFAULT 0, -- seen in sites.list on the last sync
    last_perf_sync    TEXT
);

-- Performance. segment '' = the whole project taken from a domain property;
-- any other segment = one subdomain (or one URL-prefix property).
-- pos_sum = position * impressions, so averages stay correct after summing.
CREATE TABLE IF NOT EXISTS perf_daily (
    project_id   INTEGER NOT NULL REFERENCES projects(id),
    segment      TEXT NOT NULL,
    day          TEXT NOT NULL,
    dim          TEXT NOT NULL CHECK (dim IN ('total', 'country', 'page', 'query')),
    key          TEXT NOT NULL,
    clicks       INTEGER NOT NULL,
    impressions  INTEGER NOT NULL,
    pos_sum      REAL NOT NULL,
    PRIMARY KEY (project_id, segment, dim, day, key)
);
CREATE INDEX IF NOT EXISTS perf_day ON perf_daily(project_id, dim, day);

-- Links: one snapshot per property per day (a later upload the same day replaces it).
CREATE TABLE IF NOT EXISTS link_snapshots (
    id            INTEGER PRIMARY KEY,
    site_url      TEXT NOT NULL REFERENCES properties(site_url),
    day           TEXT NOT NULL,
    captured_at   TEXT NOT NULL,
    total_links   INTEGER,            -- "External links, total" from the Links report
    domain_count  INTEGER NOT NULL,
    domain_links  INTEGER NOT NULL,   -- sum of linking pages across domains
    complete      INTEGER NOT NULL,   -- every row of the domain table was read
    source        TEXT,
    UNIQUE (site_url, day)
);
CREATE TABLE IF NOT EXISTS link_domains (
    snapshot_id   INTEGER NOT NULL REFERENCES link_snapshots(id) ON DELETE CASCADE,
    domain        TEXT NOT NULL,
    links         INTEGER NOT NULL,
    target_pages  INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, domain)
);
-- Lets "first seen" look up one domain's history instead of scanning every snapshot.
CREATE INDEX IF NOT EXISTS link_domains_domain ON link_domains(domain, snapshot_id);

-- "Link update": the day the Links report changed compared with the previous snapshot.
-- Earliest moment a referring domain was observed, including partial captures kept by the
-- extension's own history (imported once); snapshots alone only know complete days.
CREATE TABLE IF NOT EXISTS link_first_seen (
    site_url    TEXT NOT NULL REFERENCES properties(site_url),
    domain      TEXT NOT NULL,
    day         TEXT NOT NULL,
    PRIMARY KEY (site_url, domain)
);
CREATE TABLE IF NOT EXISTS link_updates (
    id              INTEGER PRIMARY KEY,
    site_url        TEXT NOT NULL REFERENCES properties(site_url),
    day             TEXT NOT NULL,
    previous_day    TEXT NOT NULL,
    new_domains     INTEGER NOT NULL,
    lost_domains    INTEGER NOT NULL,
    changed_domains INTEGER NOT NULL,
    delta_links     INTEGER NOT NULL,     -- change of the summed domain links
    delta_total     INTEGER,              -- change of "external links, total"
    notified_at     TEXT,
    seen            INTEGER NOT NULL DEFAULT 0,
    UNIQUE (site_url, day)
);
CREATE TABLE IF NOT EXISTS link_events (
    update_id     INTEGER NOT NULL REFERENCES link_updates(id) ON DELETE CASCADE,
    domain        TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('new', 'lost', 'changed')),
    links_before  INTEGER,
    links_after   INTEGER,
    PRIMARY KEY (update_id, domain)
);

-- Page indexing: counts only, no page lists.
CREATE TABLE IF NOT EXISTS index_daily (
    site_url      TEXT NOT NULL REFERENCES properties(site_url),
    day           TEXT NOT NULL,      -- "last updated" date of the report
    captured_at   TEXT NOT NULL,
    indexed       INTEGER,
    not_indexed   INTEGER,
    PRIMARY KEY (site_url, day)
);
CREATE TABLE IF NOT EXISTS index_reasons (
    site_url  TEXT NOT NULL,
    day       TEXT NOT NULL,
    reason    TEXT NOT NULL,
    source    TEXT,
    pages     INTEGER NOT NULL,
    PRIMARY KEY (site_url, day, reason),
    FOREIGN KEY (site_url, day) REFERENCES index_daily(site_url, day) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS sync_log (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    ok          INTEGER,
    message     TEXT
);
"""


def connect(path: Path | str, init: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    if init:
        conn.executescript(SCHEMA)
    else:
        conn.execute("PRAGMA foreign_keys = ON")
    return conn
