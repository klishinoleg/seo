"""Command line: python -m seo_dashboard <command>."""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .config import ingest_token, load_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m seo_dashboard", description="SEO-дашборд Search Console")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("auth", help="Подключить Google (один раз, откроется браузер)")
    sync = sub.add_parser("sync", help="Загрузить проекты и эффективность через API")
    sync.add_argument("--project", help="Только один проект (домен), например example.com")
    serve = sub.add_parser("serve", help="Запустить дашборд и API приёма данных")
    serve.add_argument("--no-scheduler", action="store_true", help="Не запускать ежедневный сбор внутри сервера")
    token = sub.add_parser("token", help="Показать токен API для расширения")
    token.add_argument("--rotate", action="store_true", help="Выпустить новый токен")
    sub.add_parser("mcp", help="MCP-сервер (stdio) для Claude")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()

    if args.command == "auth":
        from .gsc_api import authorize
        authorize(settings)
        print(f"Google подключён. Токен сохранён в {settings.oauth_token_path}")
        return 0

    if args.command == "sync":
        from .db import connect
        from .gsc_api import GscClient
        from .sync import sync_all, sync_project, sync_properties
        conn = connect(settings.db_path)
        client = GscClient(settings)
        if args.project:
            sync_properties(conn, client)
            row = conn.execute("SELECT id FROM projects WHERE domain=?", (args.project.lower(),)).fetchone()
            if not row:
                print(f"Проект {args.project} не найден", file=sys.stderr)
                return 1
            sync_project(conn, client, settings, row[0])
            print("Готово")
        else:
            print(json.dumps(sync_all(conn, client, settings), ensure_ascii=False, indent=2))
        return 0

    if args.command == "serve":
        import uvicorn
        from .app import create_app
        print(f"Дашборд: http://{settings.host}:{settings.port}/")
        print(f"Токен API для расширения: {ingest_token(settings)}")
        uvicorn.run(create_app(settings, scheduler=not args.no_scheduler), host=settings.host, port=settings.port)
        return 0

    if args.command == "token":
        print(ingest_token(settings, rotate=args.rotate))
        return 0

    if args.command == "mcp":
        from .mcp_server import run
        run(settings)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
