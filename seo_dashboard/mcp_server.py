"""MCP server (stdio): lets Claude read the dashboard data and upload links / indexing counts."""
from __future__ import annotations

from contextlib import closing
from typing import Any

from . import queries
from .config import Settings
from .db import connect
from .ingest import ingest_index, ingest_links
from .notify import notify_link_update


def build(settings: Settings):
    try:  # mcp 2.x
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server

    mcp = Server("seo-dashboard")
    connect(settings.db_path).close()

    def db():
        return connect(settings.db_path, init=False)

    @mcp.tool()
    def list_projects(days: int = 28) -> list[dict[str, Any]]:
        """Projects (grouped by domain) with clicks, impressions, links and indexing for the last `days` days."""
        with closing(db()) as c:
            return queries.projects_overview(c, days)

    @mcp.tool()
    def project_performance(project_id: int, days: int = 28, segment: str = "", top: int = 20) -> dict[str, Any]:
        """Daily clicks/impressions and top countries, pages, queries. segment = subdomain, empty = whole project."""
        with closing(db()) as c:
            return queries.performance(c, project_id, days, segment or None, top)

    @mcp.tool()
    def project_links(project_id: int, segment: str = "") -> dict[str, Any]:
        """Link history, link updates and current linking domains of a project."""
        with closing(db()) as c:
            return queries.links(c, project_id, segment or None)

    @mcp.tool()
    def project_indexing(project_id: int, segment: str = "") -> dict[str, Any]:
        """Indexed / not indexed page counts over time and reasons."""
        with closing(db()) as c:
            return queries.indexing(c, project_id, segment or None)

    @mcp.tool()
    def link_updates(limit: int = 50) -> dict[str, Any]:
        """Recent link updates across all projects."""
        with closing(db()) as c:
            return queries.link_feed(c, limit)

    @mcp.tool()
    def upload_links(resource_id: str, domains: list[dict[str, Any]], total_links: int | None = None,
                     complete: bool = True) -> dict[str, Any]:
        """Save today's 'Top linking sites' table of a Search Console property.

        domains: [{"domain": "example.org", "links": 12, "target_pages": 3}, ...]
        complete: true only if every row of the table is included.
        """
        with closing(db()) as c:
            result = ingest_links(c, settings, {"resource_id": resource_id, "domains": domains,
                                                "total_links": total_links, "complete": complete, "source": "mcp"})
            if result.update:
                notify_link_update(c, settings, result.update)
            return {"day": result.day, "domains": result.domains, "update": result.update}

    @mcp.tool()
    def upload_indexing(resource_id: str, indexed: int, not_indexed: int | None = None,
                        reasons: list[dict[str, Any]] | None = None, report_date: str | None = None) -> dict[str, Any]:
        """Save Page indexing counts. reasons: [{"reason": "...", "source": "...", "pages": 37}]."""
        with closing(db()) as c:
            return ingest_index(c, settings, {"resource_id": resource_id, "indexed": indexed,
                                              "not_indexed": not_indexed, "reasons": reasons or [],
                                              "report_date": report_date})

    return mcp


def run(settings: Settings) -> None:
    build(settings).run()
