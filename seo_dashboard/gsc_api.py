"""Google Search Console API: OAuth for a desktop app, sites.list and searchanalytics.query."""
from __future__ import annotations

import time
from typing import Any, Iterator

from .config import Settings

SCOPES = ["https://www.googleapis.com/auth/webmasters.readonly"]
ROW_LIMIT = 25000


class AuthMissing(RuntimeError):
    pass


def authorize(settings: Settings, open_browser: bool = True):
    """Interactive one-time sign-in. Saves a refresh token to the data folder."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not settings.client_secret_path.exists():
        raise AuthMissing(
            f"Нет файла {settings.client_secret_path}. Скачайте OAuth-клиент типа «Desktop app» "
            "из Google Cloud Console и положите его сюда под именем client_secret.json."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(settings.client_secret_path), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=open_browser)
    settings.oauth_token_path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def credentials(settings: Settings):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if not settings.oauth_token_path.exists():
        raise AuthMissing("Google ещё не подключён: выполните `python -m seo_dashboard auth`.")
    creds = Credentials.from_authorized_user_file(str(settings.oauth_token_path), SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            settings.oauth_token_path.write_text(creds.to_json(), encoding="utf-8")
        else:
            raise AuthMissing("Токен Google недействителен: выполните `python -m seo_dashboard auth` ещё раз.")
    return creds


class GscClient:
    def __init__(self, settings: Settings):
        from googleapiclient.discovery import build

        self._service = build("searchconsole", "v1", credentials=credentials(settings), cache_discovery=False)

    def _execute(self, request) -> dict[str, Any]:
        from googleapiclient.errors import HttpError

        delay = 2.0
        for attempt in range(5):
            try:
                return request.execute()
            except HttpError as error:  # quota or transient errors: back off and retry
                status = getattr(error.resp, "status", 0)
                if status in (429, 500, 503) and attempt < 4:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise
        raise RuntimeError("unreachable")

    def sites(self) -> list[dict[str, str]]:
        return self._execute(self._service.sites().list()).get("siteEntry", [])

    def query(self, site_url: str, start: str, end: str, dimensions: list[str],
              page_contains: str | None = None, max_rows: int = 500_000) -> Iterator[dict[str, Any]]:
        body: dict[str, Any] = {
            "startDate": start,
            "endDate": end,
            "dimensions": dimensions,
            "rowLimit": ROW_LIMIT,
            "dataState": "all",  # include fresh (not yet final) days; they are re-fetched later
            "type": "web",
        }
        if page_contains:
            body["dimensionFilterGroups"] = [{"filters": [
                {"dimension": "page", "operator": "contains", "expression": page_contains}]}]
        start_row = 0
        while start_row < max_rows:
            body["startRow"] = start_row
            rows = self._execute(self._service.searchanalytics().query(siteUrl=site_url, body=body)).get("rows", [])
            yield from rows
            if len(rows) < ROW_LIMIT:
                return
            start_row += ROW_LIMIT
