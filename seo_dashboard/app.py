"""Local web server: dashboard, read API and the ingest API used by the browser extension."""
from __future__ import annotations

import hmac
import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import queries
from .config import Settings, ingest_token, load_settings
from .db import connect
from .ingest import IngestError, ingest_index, ingest_link_history, ingest_links
from .notify import notify_link_update

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


class State:
    def __init__(self, settings: Settings):
        self.settings = settings
        connect(settings.db_path).close()  # create the schema once
        self.token = ingest_token(settings)
        self.sync_running = False
        self.sync_error: str | None = None
        from .sync import SyncProgress
        self.progress = SyncProgress()


def run_performance_sync(state: State) -> dict[str, Any]:
    from .gsc_api import GscClient
    from .sync import sync_all

    if state.sync_running:
        return {"started": False, "reason": "already running"}
    state.sync_running = True
    state.sync_error = None
    state.progress.start()
    try:
        client = GscClient(state.settings)
        conn = connect(state.settings.db_path)  # own connection: the sync is long
        try:
            return sync_all(conn, client, state.settings, progress=state.progress)
        finally:
            conn.close()
    except Exception as error:
        state.sync_error = str(error)
        state.progress.finish(str(error))
        log.exception("performance sync failed")
        return {"started": True, "error": str(error)}
    finally:
        state.sync_running = False


def scheduled_run_due(settings: Settings, now: datetime, last_finished_start: str | None) -> bool:
    """True once a day: from settings.sync_hour (in the sync time zone) until a run started after it finishes."""
    zone = settings.sync_timezone or settings.timezone
    now = now.astimezone(zone)
    target = now.replace(hour=settings.sync_hour, minute=0, second=0, microsecond=0)
    if now < target:
        return False
    if not last_finished_start:
        return True
    return datetime.fromisoformat(last_finished_start).astimezone(zone) < target


def _scheduler(state: State, stop: threading.Event) -> None:
    """Runs the performance sync once per local day at settings.sync_hour while the server is up."""
    while not stop.wait(60):
        now = datetime.now(state.settings.sync_timezone or state.settings.timezone)
        if state.sync_running or not state.settings.oauth_token_path.exists():
            continue
        c = connect(state.settings.db_path, init=False)
        try:
            last = c.execute("SELECT MAX(started_at) FROM sync_log WHERE kind='performance' AND finished_at IS NOT NULL").fetchone()[0]
        finally:
            c.close()
        if not scheduled_run_due(state.settings, now, last):
            continue
        log.info("scheduled performance sync")
        run_performance_sync(state)
        time.sleep(1800)  # whatever happened, don't hammer the API


def create_app(settings: Settings | None = None, scheduler: bool = True) -> FastAPI:
    state = State(settings or load_settings())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()
        if scheduler:
            threading.Thread(target=_scheduler, args=(state, stop), daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="SEO dashboard", lifespan=lifespan)
    app.state.seo = state
    # The extension calls from its service worker (host permission), the dashboard is same-origin.
    app.add_middleware(CORSMiddleware, allow_origin_regex=r"^chrome-extension://[a-z]{32}$",
                       allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])

    def require_token(authorization: str = Header(default="")) -> None:
        supplied = authorization.removeprefix("Bearer ").strip()
        if not supplied or not hmac.compare_digest(supplied, state.token):
            raise HTTPException(401, "Неверный токен API")

    def conn():
        c = connect(state.settings.db_path, init=False)  # one short connection per request
        try:
            yield c
        finally:
            c.close()

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/status")
    def status(c=Depends(conn)):
        last = c.execute("SELECT * FROM sync_log ORDER BY id DESC LIMIT 1").fetchone()
        return {
            "google_connected": state.settings.oauth_token_path.exists(),
            "client_secret": state.settings.client_secret_path.exists(),
            "sync_running": state.sync_running, "sync_error": state.sync_error,
            "last_sync": dict(last) if last else None,
            "last_links_check": queries.last_links_check(c),
            "data_dir": str(state.settings.data_dir),
            "telegram": bool(state.settings.telegram_token and state.settings.telegram_chat_id),
            "sync_hour": state.settings.sync_hour,
            "sync_timezone": str(state.settings.sync_timezone or state.settings.timezone),
        }

    @app.post("/api/sync")
    def start_sync():
        if state.sync_running:
            return {"started": False, "reason": "already running"}
        state.progress.start()  # visible to the very next progress poll
        threading.Thread(target=run_performance_sync, args=(state,), daemon=True).start()
        return {"started": True}

    @app.get("/api/sync/progress")
    def sync_progress():
        return state.progress.snapshot()

    @app.get("/api/projects")
    def projects(days: int = Query(28, ge=1, le=500), c=Depends(conn)):
        return queries.projects_overview(c, days)

    @app.get("/api/projects/{project_id}/breakdown")
    def breakdown(project_id: int, dim: str = Query(..., pattern="^(country|page|query)$"),
                  days: int = Query(28, ge=1, le=500), segment: str = "", key: str = "",
                  top: int = Query(6, ge=1, le=12), c=Depends(conn)):
        return queries.breakdown(c, project_id, dim, days, segment or None, key or None, top)

    @app.get("/api/projects/{project_id}/performance")
    def performance(project_id: int, days: int = Query(28, ge=1, le=500), segment: str = "", c=Depends(conn)):
        return queries.performance(c, project_id, days, segment or None)

    @app.get("/api/projects/{project_id}/links")
    def project_links(project_id: int, days: int = Query(180, ge=1, le=2000), segment: str = "", c=Depends(conn)):
        return queries.links(c, project_id, segment or None, days)

    @app.get("/api/projects/{project_id}/index")
    def project_index(project_id: int, days: int = Query(180, ge=1, le=2000), segment: str = "", c=Depends(conn)):
        return queries.indexing(c, project_id, segment or None, days)

    @app.get("/api/link-updates")
    def link_updates(limit: int = Query(100, ge=1, le=1000), c=Depends(conn)):
        return queries.link_feed(c, limit)

    @app.get("/api/link-updates/days")
    def link_update_days(limit: int = Query(50, ge=1, le=365), c=Depends(conn)):
        return {"last_check": queries.last_links_check(c), "days": queries.link_update_days(c, limit)}

    @app.post("/api/link-updates/seen")
    def link_updates_seen(c=Depends(conn)):
        with c:
            c.execute("UPDATE link_updates SET seen=1 WHERE seen=0")
        return {"ok": True}

    # ---- ingest API (token required) ----
    @app.get("/api/ingest/properties", dependencies=[Depends(require_token)])
    def ingest_properties(c=Depends(conn)):
        """Properties the extension should walk through when collecting links and indexing."""
        rows = c.execute(
            """SELECT p.site_url, p.kind, p.segment, p.in_api, pr.domain project FROM properties p
               JOIN projects pr ON pr.id=p.project_id ORDER BY pr.domain, p.kind, p.site_url""").fetchall()
        return {"properties": [dict(r) for r in rows]}

    @app.post("/api/ingest/links", dependencies=[Depends(require_token)])
    def post_links(payload: dict[str, Any] = Body(...), c=Depends(conn)):
        try:
            result = ingest_links(c, state.settings, payload)
            if result.update:
                notify_link_update(c, state.settings, result.update)
        except IngestError as error:
            raise HTTPException(422, str(error))
        return {"ok": True, "site_url": result.site_url, "day": result.day, "domains": result.domains,
                "previous_day": result.previous_day, "update": result.update}

    @app.post("/api/ingest/links/history", dependencies=[Depends(require_token)])
    def post_link_history(payload: dict[str, Any] = Body(...), c=Depends(conn)):
        try:
            return {"ok": True, **ingest_link_history(c, state.settings, payload)}
        except IngestError as error:
            raise HTTPException(422, str(error))

    @app.post("/api/ingest/index", dependencies=[Depends(require_token)])
    def post_index(payload: dict[str, Any] = Body(...), c=Depends(conn)):
        try:
            result = ingest_index(c, state.settings, payload)
        except IngestError as error:
            raise HTTPException(422, str(error))
        return {"ok": True, **result}

    @app.get("/api/ingest/ping", dependencies=[Depends(require_token)])
    def ping():
        return {"ok": True, "service": "seo-dashboard"}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
