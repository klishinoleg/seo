"""Fill a SEPARATE data folder with made-up numbers to preview the dashboard.

    set SEO_DATA_DIR=demo-data && python scripts/demo_data.py && python -m seo_dashboard serve --no-scheduler

Never point it at the real data folder: everything it writes is fake.
"""
from __future__ import annotations

import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from seo_dashboard.config import load_settings  # noqa: E402
from seo_dashboard.db import connect  # noqa: E402
from seo_dashboard.ingest import ingest_index, ingest_links  # noqa: E402
from seo_dashboard.properties import ensure_property  # noqa: E402

settings = load_settings()
if (settings.data_dir / "google_token.json").exists():
    sys.exit("This folder has a Google token: it looks like real data. Use another SEO_DATA_DIR.")
conn = connect(settings.db_path)
rnd = random.Random(7)
today = date.today()

SITES = {
    "sc-domain:demo-shop.com": ["www.demo-shop.com", "blog.demo-shop.com", "help.demo-shop.com"],
    "https://demo-blog.org/": ["demo-blog.org"],
}
with conn:
    for site in SITES:
        ensure_property(conn, site, "siteOwner", in_api=True)
    ensure_property(conn, "https://blog.demo-shop.com/", "siteOwner", in_api=True)

for site, hosts in SITES.items():
    pid = conn.execute("SELECT project_id FROM properties WHERE site_url=?", (site,)).fetchone()[0]
    whole = "" if site.startswith("sc-domain:") else hosts[0]
    rows = []
    for back in range(120, 2, -1):
        day = (today - timedelta(days=back)).isoformat()
        tot = [0, 0, 0.0]
        for i, host in enumerate(hosts):
            base = (400 / (i + 1)) * (1 + 0.3 * math.sin(back / 9)) * (1 + (120 - back) / 300)
            clicks = int(base * rnd.uniform(0.85, 1.15))
            impr = clicks * rnd.randint(18, 30)
            position = rnd.uniform(6, 14)
            if whole == "":
                rows.append((pid, host, day, "total", "", clicks, impr, position * impr))
            tot = [tot[0] + clicks, tot[1] + impr, tot[2] + position * impr]
            for j, country in enumerate(["rus", "kaz", "blr", "ukr", "deu"]):
                share = [0.6, 0.15, 0.1, 0.1, 0.05][j]
                c, im = int(clicks * share), int(impr * share)
                if whole == "":
                    rows.append((pid, host, day, "country", country, c, im, position * im))
            for k in range(8):
                c = max(0, int(clicks / (k + 2)))
                rows.append((pid, host if whole == "" else whole, day, "page", f"https://{host}/page-{k}/", c, c * 25, (k + 3) * c * 25))
                rows.append((pid, host if whole == "" else whole, day, "query", f"{host.split('.')[0]} запрос {k}", c, c * 25, (k + 3) * c * 25))
        rows.append((pid, whole, day, "total", "", tot[0], tot[1], tot[2]))
        for j, country in enumerate(["rus", "kaz", "blr", "ukr", "deu"]):
            share = [0.6, 0.15, 0.1, 0.1, 0.05][j]
            rows.append((pid, whole, day, "country", country, int(tot[0] * share), int(tot[1] * share), tot[2] * share))
    with conn:
        conn.executemany("INSERT OR REPLACE INTO perf_daily VALUES (?,?,?,?,?,?,?,?)", rows)
        if whole == "":  # page/query rows for the whole project
            conn.execute("""INSERT OR REPLACE INTO perf_daily
                            SELECT project_id, '', day, dim, key, SUM(clicks), SUM(impressions), SUM(pos_sum)
                            FROM perf_daily WHERE project_id=? AND segment != '' AND dim IN ('page','query')
                            GROUP BY day, dim, key""", (pid,))

    donors = [f"donor{i}.ru" for i in range(40)]
    active = set(donors[:25])
    for back in range(60, -1, -3):
        if back in (45, 21, 9):  # three link updates
            active |= set(rnd.sample(donors, 4))
            active -= set(rnd.sample(sorted(active), 2))
        moment = f"{(today - timedelta(days=back)).isoformat()}T09:00:00+03:00"
        domains = [{"domain": d, "links": 3 + donors.index(d) * 2, "target_pages": 1 + donors.index(d) % 4} for d in sorted(active)]
        ingest_links(conn, settings, {"resource_id": site, "captured_at": moment, "domains": domains,
                                      "total_links": sum(x["links"] for x in domains) * 3, "source": "demo"})
        indexed = 900 + (60 - back) * 4 + rnd.randint(-10, 10)
        ingest_index(conn, settings, {"resource_id": site, "captured_at": moment, "indexed": indexed, "reasons": [
            {"reason": "Страница просканирована, но пока не проиндексирована", "source": "Системы Google", "pages": 40 + back // 3},
            {"reason": "Обнаружена, не проиндексирована", "source": "Системы Google", "pages": 30 + back // 5},
            {"reason": "Не найдено (404)", "source": "Сайт", "pages": 20 + rnd.randint(0, 5)},
            {"reason": "Страница с переадресацией", "source": "Сайт", "pages": 37},
        ]})
print(f"Demo data written to {settings.db_path}")
