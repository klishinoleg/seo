# SEO-дашборд на данных Google Search Console

Локальный сервис: собирает данные всех ваших ресурсов Search Console в SQLite и показывает их на дашборде с графиками.

| Данные | Откуда | Как часто |
| --- | --- | --- |
| Клики, показы, CTR, позиция по дням, странам, страницам, запросам | Search Console API (`searchanalytics.query`) | раз в день сам сервер, или кнопка «Обновить из API» |
| Список ресурсов | Search Console API (`sites.list`) | при каждом обновлении |
| Ссылки: итог «Внешние ссылки» и таблица «Сайты, ссылающиеся чаще всего» | расширение [chrome-seo](https://github.com/klishinoleg/chrome-seo) (в API этого отчёта нет) | кнопка «Собрать данные → дашборд» в Search Console или автоматически раз в день |
| Индексирование: страниц в индексе, вне индекса, причины | расширение (в API этого отчёта нет) | вместе со ссылками |

Ресурсы одного домена объединяются в один проект: `sc-domain:example.com`, `https://www.example.com/`, `https://blog.example.com/` → проект **example.com**. Внутри проекта есть фильтр по поддомену.

## Установка (Windows)

Нужен Python 3.11+ (`winget install Python.Python.3.12` или python.org с галочкой «Add python.exe to PATH»). `start.bat` сам ищет установленный Python, в том числе через `py` и в Anaconda/Miniconda.

```bat
cd C:\ai\seo
start.bat
```

`start.bat` создаёт виртуальное окружение, ставит зависимости и запускает сервер. Дашборд: <http://127.0.0.1:8765/>. В консоли печатается **токен API** для расширения. Данные лежат в папке `data\` рядом (база `seo.sqlite3`); другую папку можно задать переменной `SEO_DATA_DIR`.

Вручную то же самое:

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m seo_dashboard serve
```

### 1. Подключить Google (один раз)

1. [Google Cloud Console](https://console.cloud.google.com/) → создайте проект (любой).
2. **APIs & Services → Library** → включите **Google Search Console API**.
3. **APIs & Services → OAuth consent screen**: тип External, добавьте свой Google-аккаунт в **Test users**.
4. **Credentials → Create credentials → OAuth client ID → Desktop app** → скачайте JSON.
5. Положите файл в `data\client_secret.json` и выполните:

   ```bat
   .venv\Scripts\python -m seo_dashboard auth
   ```

   Откроется браузер, войдите в аккаунт, у которого есть доступ к Search Console. Доступ только на чтение (`webmasters.readonly`); токен сохранится в `data\google_token.json`.

6. В дашборде нажмите **Обновить из API**. Первый раз загружается история: итоги и страны за 480 дней (максимум Google ~16 месяцев), страницы и запросы за 90 дней. Дальше каждый день перезагружаются последние 5 дней: Google дописывает данные с задержкой 2–3 дня.

### 2. Подключить расширение (ссылки и индексирование)

1. Обновите расширение chrome-seo до версии 0.1.18 и перезагрузите его на `chrome://extensions`.
2. Значок расширения → **SETTINGS → Дашборд SEO**: адрес `http://127.0.0.1:8765`, токен из консоли (или `python -m seo_dashboard token`) → **Сохранить** → **Проверить связь**.
3. Откройте Search Console и нажмите **Собрать данные → дашборд** (левый нижний угол). Расширение по очереди откроет все ресурсы в фоновой вкладке и отправит данные.
4. По желанию включите **Собирать автоматически раз в день** (Chrome должен быть открыт, вход в Google выполнен).

## Ссылочный апдейт

Каждый сбор сохраняет снимок ссылок ресурса за день (повторный сбор в тот же день заменяет снимок). Полный снимок сравнивается с предыдущим полным: новые домены, пропавшие, изменилось число ссылок, изменился итог «Внешние ссылки». Если что-то изменилось, записывается **ссылочный апдейт** с деталями по доменам:

- на дашборде: значок 🔗 с числом непрочитанных, лента апдейтов, отметки ▲ на графике ссылок проекта;
- если несколько проектов изменились в один день, лента помечает это как вероятный апдейт Google;
- по желанию в Telegram: задайте переменные `SEO_TELEGRAM_TOKEN` (токен бота) и `SEO_TELEGRAM_CHAT_ID`.

Списки страниц индекса не хранятся, только количества по дням и по причинам.

## API приёма данных

Все запросы с заголовком `Authorization: Bearer <токен>`; сервер слушает только `127.0.0.1`.

| Метод | Путь | Тело |
| --- | --- | --- |
| GET | `/api/ingest/ping` | проверка токена |
| GET | `/api/ingest/properties` | список ресурсов для обхода |
| POST | `/api/ingest/links` | `{"resource_id", "total_links", "domains": [{"domain", "links", "target_pages"}], "complete": true}` |
| POST | `/api/ingest/index` | `{"resource_id", "indexed", "not_indexed", "reasons": [{"reason", "source", "pages"}], "report_date": "07.12.2026"}` |

## MCP для Claude

`python -m seo_dashboard mcp` запускает MCP-сервер (stdio) с инструментами: `list_projects`, `project_performance`, `project_links`, `project_indexing`, `link_updates`, `upload_links`, `upload_indexing`. Пример для Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "seo-dashboard": {
      "command": "C:\\ai\\seo\\.venv\\Scripts\\python.exe",
      "args": ["-m", "seo_dashboard", "mcp"],
      "env": {"SEO_DATA_DIR": "C:\\ai\\seo\\data"}
    }
  }
}
```

## Команды

```text
python -m seo_dashboard serve        дашборд + API + ежедневное обновление из API в 14:00 по Москве (SEO_SYNC_HOUR)
python -m seo_dashboard auth         подключить Google
python -m seo_dashboard sync         обновить из API сейчас (--project example.com — один проект)
python -m seo_dashboard token        показать токен API (--rotate — выпустить новый)
python -m seo_dashboard mcp          MCP-сервер для Claude
```

Настройки через переменные окружения: `SEO_DATA_DIR`, `SEO_PORT` (8765), `SEO_TIMEZONE` (Europe/Moscow), `SEO_BACKFILL_DAYS` (480), `SEO_BACKFILL_DETAIL_DAYS` (90), `SEO_RESYNC_DAYS` (5).

Просмотр на выдуманных данных: `set SEO_DATA_DIR=demo-data && python scripts\demo_data.py && python -m seo_dashboard serve --no-scheduler`.

## Как считаются проекты и поддомены

- Если у домена есть доменный ресурс (`sc-domain:`), цифры проекта берутся только из него, чтобы не считать дважды. Поддомены выделяются фильтром по адресу страницы.
- Если доменного ресурса нет, каждый ресурс-префикс — отдельный поддомен, а проект — их сумма. Средняя позиция взвешивается по показам.
- Ссылки и индексирование в Search Console бывают только целиком по ресурсу. Для поддомена без отдельного ресурса показываются данные всего проекта с пометкой.

## Разработка

```bash
pip install -r requirements-dev.txt
pytest
```

## Ежедневный сбор эффективности

Сервер сам запускает обновление из API раз в день в `SEO_SYNC_HOUR` (по умолчанию 14:00 по `SEO_TIMEZONE`, Москва). Дни в Search Console считаются по тихоокеанскому времени: вчерашний день там заканчивается в 11:00 по Москве, а свежие цифры за него появляются через несколько часов. Каждый запуск заново забирает последние `SEO_RESYNC_DAYS` дней (по умолчанию 5), потому что Google уточняет данные ещё 2–3 дня.

По каждому дню хранятся итоги, страны, страницы и запросы (страницы и запросы — с глубиной `SEO_BACKFILL_DETAIL_DAYS` при первой загрузке, дальше копятся каждый день). На вкладке «Эффективность» график «по дням» показывает топ стран, страниц или запросов; клик по строке таблицы показывает график одной страны, страницы или запроса.
