"""M8 dashboard pages: Data by topic, Trends, Schedules and quotas, and the request rows."""

import json
import os
import re
import sqlite3
from datetime import UTC
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webscrapper.dashboard import analysis
from webscrapper.dashboard.app import create_app, open_request_writer
from webscrapper.db import connect, migrate

NOW = "2026-12-08T10:00:00Z"
REPO = Path(__file__).parent.parent

RECORDS = [
    # (id, run, source, topic, fetched_at, fields)
    (1, 1, 1, "books", "2026-12-06T06:00:01Z", {"title": "The Python Book", "url": "https://x/py"}),
    (2, 1, 1, "books", "2026-12-06T06:00:01Z", {"title": "Python Tricks", "url": None}),
    (3, 1, 1, "books", "2026-12-06T06:00:02Z", {"title": "Learning SQL", "url": ""}),
    (4, 2, 1, "books", "2026-12-07T06:00:01Z", {"title": "Python and SQL", "url": "x"}),
    (5, 3, 2, "news", "2026-12-07T07:30:01Z", {"headline": "Rain in Kathmandu <b>today</b>"}),
    (6, 3, 2, "news", "2026-12-07T07:30:02Z", {"headline": "Kathmandu traffic"}),
    (7, 5, 2, "news", "2026-11-01T07:30:01Z", {"headline": "Old news from Kathmandu"}),
]


def seed(conn: sqlite3.Connection, recipe_path: str) -> None:
    conn.execute(
        "INSERT INTO sources (id, name, topic, recipe_path, schedule, enabled) VALUES"
        " (1, 'books-toscrape', 'books', ?, '0 6 * * *', 1),"
        " (2, 'news-site', 'news', 'recipes/missing.yaml', '30 7 * * 1', 0),"
        " (3, 'quiet-books', 'books', 'recipes/missing.yaml', NULL, 1)",
        (recipe_path,),
    )
    conn.executescript(
        """
        INSERT INTO jobs (id, source_id, run_after, status, attempts) VALUES
            (1, 1, '2026-12-06T06:00:00Z', 'done', 1),
            (2, 1, '2026-12-07T06:00:00Z', 'done', 1),
            (3, 2, '2026-12-07T07:30:00Z', 'done', 1),
            (4, 1, '2026-12-08T06:00:00Z', 'done', 1),
            (5, 2, '2026-11-01T07:30:00Z', 'done', 1),
            (6, 1, '2026-12-08T10:15:00Z', 'failed', 1);
        INSERT INTO runs (id, job_id, started_at, finished_at, pages_fetched, records_saved,
                          records_kept, fill_rate, status) VALUES
            (1, 1, '2026-12-06T06:00:00Z', '2026-12-06T06:00:05Z', 1, 3, 3, 1.0, 'ok'),
            (2, 2, '2026-12-07T06:00:00Z', '2026-12-07T06:00:05Z', 1, 1, 4, 1.0, 'ok'),
            (3, 3, '2026-12-07T07:30:00Z', '2026-12-07T07:30:05Z', 1, 2, 2, 1.0, 'ok'),
            (4, 4, '2026-12-08T06:00:00Z', '2026-12-08T06:00:05Z', 1, 0, NULL, 0.5, 'degraded'),
            (5, 5, '2026-11-01T07:30:00Z', '2026-11-01T07:30:05Z', 1, 1, 1, 1.0, 'ok'),
            (6, 6, '2026-12-08T09:00:00Z', '2026-12-08T09:00:05Z', 0, 0, NULL, NULL, 'failed');
        """
    )
    for rid, run, source, topic, fetched, fields in RECORDS:
        conn.execute(
            "INSERT INTO records (id, run_id, source_id, topic, source_url, fetched_at,"
            " content_hash, fields) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rid,
                run,
                source,
                topic,
                f"https://{topic}.example/",
                fetched,
                f"h{rid}",
                json.dumps(fields),
            ),
        )


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    conn = connect(tmp_path / "scraper.db")
    migrate(conn)
    seed(conn, (REPO / "tests" / "fixtures" / "books-toscrape" / "recipe.yaml").as_posix())
    conn.close()
    exports = tmp_path / "exports" / "books"
    exports.mkdir(parents=True)
    for date in ("2026-12-06", "2026-12-07"):
        (exports / f"books-toscrape-{date}.jsonl").write_bytes(b"{}\n")
        (exports / f"books-toscrape-{date}.csv").write_bytes(b"id\n")
    # A file of another source whose name starts the same must not be listed.
    (exports / "books-toscrape-extra-2026-12-08.csv").write_bytes(b"id\n")
    return tmp_path


def client(data_dir: Path, now: str = NOW) -> TestClient:
    return TestClient(create_app(data_dir, now=lambda: now, timezone=UTC))


def row(html: str, row_id: str) -> str:
    part = html[html.index(f'id="{row_id}"') :]
    return part[: part.index("</tr>")]


def readonly(data_dir: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{(data_dir / 'scraper.db').as_uri()}?mode=ro", uri=True)


# --- Data by topic ---


def test_data_page_counts_records_per_topic_and_source(data_dir: Path) -> None:
    r = client(data_dir).get("/data")
    assert r.status_code == 200
    html = r.text
    assert re.search(r'id="topic-books">.*?<td class="num">4</td>', html, re.S)
    assert re.search(r'id="topic-news">.*?<td class="num">3</td>', html, re.S)
    books = row(html, "source-books-toscrape")
    assert ">4<" in books and "2026-12-07 06:00:01" in books  # newest record
    assert "2026-12-08 09:00:00" in books and "failed" in books  # last run
    quiet = row(html, "source-quiet-books")
    assert ">0<" in quiet


def test_data_page_links_the_latest_exports_and_serves_them(data_dir: Path) -> None:
    c = client(data_dir)
    books = row(c.get("/data").text, "source-books-toscrape")
    assert 'href="/exports/books/books-toscrape-2026-12-07.jsonl"' in books
    assert 'href="/exports/books/books-toscrape-2026-12-07.csv"' in books
    assert "2 days" in books
    assert "extra" not in books
    assert c.get("/exports/books/books-toscrape-2026-12-07.csv").text == "id\n"
    assert c.get("/exports/../scraper.db").status_code == 404


def test_data_page_shows_a_sample_of_recent_records_escaped(data_dir: Path) -> None:
    html = client(data_dir).get("/data").text
    sample = html[html.index('id="recent-records"') :]
    # Newest saved first (by id), so record 7 leads although its page was fetched earliest.
    order = [sample.index(t) for t in ("Old news from", "Kathmandu traffic", "The Python Book")]
    assert order == sorted(order)
    assert "<b>today</b>" not in html and "&lt;b&gt;today&lt;/b&gt;" in html


def test_data_page_filters_by_topic(data_dir: Path) -> None:
    html = client(data_dir).get("/data?topic=news").text
    sample = html[html.index('id="recent-records"') :]
    assert "Kathmandu traffic" in sample and "Python" not in sample


def test_data_page_works_without_exports_folder(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scraper.db")
    migrate(conn)
    conn.close()
    r = client(tmp_path).get("/data")
    assert r.status_code == 200 and "No records yet" in r.text


# --- Trends ---


def test_daily_numbers_match_direct_sql(data_dir: Path) -> None:
    conn = readonly(data_dir)
    days = analysis.daily(conn, NOW)
    assert len(days) == 30 and days[0].day == "2026-11-09" and days[-1].day == "2026-12-08"
    by_day = {d.day: d for d in days}
    stored = dict(
        conn.execute(
            "SELECT substr(fetched_at, 1, 10), count(*) FROM records"
            " WHERE fetched_at >= '2026-11-09' GROUP BY 1"
        ).fetchall()
    )
    runs = {
        day: (new, dup, unknown)
        for day, new, dup, unknown in conn.execute(
            "SELECT substr(started_at, 1, 10), sum(records_saved),"
            " sum(records_kept - records_saved), sum(records_kept IS NULL) FROM runs"
            " WHERE status IN ('ok', 'degraded') AND started_at >= '2026-11-09' GROUP BY 1"
        )
    }
    assert {d.day: d.stored for d in days if d.stored} == stored
    for day, (new, dup, unknown) in runs.items():
        assert (by_day[day].new, by_day[day].duplicate, by_day[day].unknown) == (
            new,
            dup or 0,
            unknown,
        )
    # Spelled out, for the reader:
    assert (by_day["2026-12-06"].stored, by_day["2026-12-06"].new) == (3, 3)
    assert (by_day["2026-12-07"].new, by_day["2026-12-07"].duplicate) == (3, 3)
    assert by_day["2026-12-08"].unknown == 1  # the degraded run from before M8 counts
    assert sum(d.stored for d in days) == 6  # the November record is outside the window


def test_daily_numbers_for_one_topic(data_dir: Path) -> None:
    conn = readonly(data_dir)
    days = {d.day: d for d in analysis.daily(conn, NOW, topic="news")}
    assert (days["2026-12-07"].stored, days["2026-12-07"].new, days["2026-12-07"].duplicate) == (
        2,
        2,
        0,
    )
    assert days["2026-12-06"].stored == 0


def test_keyword_frequency_counts_words_in_text_fields(data_dir: Path) -> None:
    conn = readonly(data_dir)
    books = analysis.keywords(conn, NOW, "books")
    assert books[:2] == [("python", 3), ("sql", 2)]
    words = dict(books)
    assert "the" not in words and "and" not in words  # stop words
    assert "https" not in words  # URL values are skipped
    news = dict(analysis.keywords(conn, NOW, "news"))
    assert news["kathmandu"] == 2  # the November record is outside the window


def test_trends_page_shows_chart_table_and_keywords(data_dir: Path) -> None:
    r = client(data_dir).get("/trends")
    assert r.status_code == 200
    html = r.text
    assert "<svg" in html and html.count('class="bar"') == 30
    assert "<title>2026-12-06: 3 records</title>" in html
    day = row(html, "day-2026-12-07")
    assert re.search(r'<td class="num">3</td><td class="num">3</td><td class="num">3</td>', day)
    assert re.search(r'id="kw-books">.*?python.*?3', html, re.S)
    assert re.search(r'id="kw-news">.*?kathmandu.*?2', html, re.S)


def test_trends_page_filters_by_topic(data_dir: Path) -> None:
    html = client(data_dir).get("/trends?topic=news").text
    assert 'id="kw-books"' not in html and 'id="kw-news"' in html
    assert "<title>2026-12-06: 0 records</title>" in html


# --- Schedules and quotas ---


def test_schedules_page_shows_next_run_rate_limits_and_state(data_dir: Path) -> None:
    r = client(data_dir).get("/schedules")
    assert r.status_code == 200
    html = r.text
    books = row(html, "sched-books-toscrape")
    assert "0 6 * * *" in books
    assert "2026-12-09 06:00" in books  # next run, cron in UTC for this test
    assert "books.toscrape.com" in books and "0.5 req/s" in books
    assert "retry at 2026-12-08 10:15:00" in books  # the pending job
    assert "Run now" in books and "Pause" in books
    news = row(html, "sched-news-site")
    assert "paused" in news and "Resume" in news
    assert "recipe not found" in news
    quiet = row(html, "sched-quiet-books")
    assert "not scheduled" in quiet


def test_next_run_uses_the_given_timezone() -> None:
    from zoneinfo import ZoneInfo

    kathmandu = ZoneInfo("Asia/Kathmandu")  # UTC+05:45
    assert analysis.next_run("0 6 * * *", NOW, kathmandu) == "2026-12-09 00:15"
    assert analysis.next_run(None, NOW, kathmandu) == ""


def test_run_now_and_pause_write_request_rows_only(data_dir: Path) -> None:
    c = client(data_dir)
    r = c.post("/schedules/books-toscrape/run-now", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/schedules"
    c.post("/schedules/books-toscrape/run-now")  # a second click while pending adds nothing
    c.post("/schedules/books-toscrape/pause")
    c.post("/schedules/news-site/resume")
    conn = readonly(data_dir)
    assert conn.execute(
        "SELECT s.name, q.action, q.handled_at FROM requests q JOIN sources s"
        " ON s.id = q.source_id ORDER BY q.id"
    ).fetchall() == [
        ("books-toscrape", "run_now", None),
        ("books-toscrape", "pause", None),
        ("news-site", "resume", None),
    ]
    assert conn.execute("SELECT enabled FROM sources ORDER BY id").fetchall() == [(1,), (0,), (1,)]
    html = c.get("/schedules").text
    assert "waiting for the worker" in html


def test_requests_for_unknown_sources_or_actions_are_rejected(data_dir: Path) -> None:
    c = client(data_dir)
    assert c.post("/schedules/nope/run-now").status_code == 404
    assert c.post("/schedules/books-toscrape/delete").status_code == 404


def test_requests_from_another_site_are_refused(data_dir: Path) -> None:
    c = client(data_dir)
    r = c.post("/schedules/books-toscrape/run-now", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    ok = c.post("/schedules/books-toscrape/pause", headers={"Origin": "http://testserver"})
    assert ok.status_code == 200
    assert readonly(data_dir).execute("SELECT action FROM requests").fetchall() == [("pause",)]


def test_request_writer_cannot_touch_scraped_data(data_dir: Path) -> None:
    conn = open_request_writer(data_dir / "scraper.db")
    conn.execute(
        "INSERT INTO requests (source_id, action, requested_at) VALUES (1, 'pause', ?)", (NOW,)
    )
    for sql in [
        "INSERT INTO records (source_id, topic, source_url, fetched_at, content_hash, fields)"
        " VALUES (1, 'b', 'u', 't', 'h', '{}')",
        "UPDATE sources SET enabled = 0",
        "DELETE FROM runs",
        "UPDATE requests SET handled_at = 'x'",
        "DROP TABLE logs",
        "PRAGMA user_version = 99",
    ]:
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            conn.execute(sql)
    conn.close()


def test_post_without_a_database_creates_nothing(tmp_path: Path) -> None:
    r = client(tmp_path).post("/schedules/books-toscrape/run-now")
    assert r.status_code == 503
    assert not (tmp_path / "scraper.db").exists()


# --- All pages ---


@pytest.mark.parametrize("path", ["/data", "/trends", "/schedules"])
def test_new_pages_link_all_five_pages_and_use_no_cdn(data_dir: Path, path: str) -> None:
    html = client(data_dir).get(path).text
    for href in ["/", "/data", "/trends", "/schedules", "/status"]:
        assert f'<a href="{href}"' in html
    assert not re.search(r'<(script|link)[^>]+(src|href)="(https?:)?//', html)


@pytest.mark.parametrize("path", ["/data", "/trends", "/schedules"])
def test_new_pages_without_a_database(tmp_path: Path, path: str) -> None:
    r = client(tmp_path).get(path)
    assert r.status_code == 503 and "No database yet" in r.text


def test_record_counts_follow_new_records_and_a_replaced_database(data_dir: Path) -> None:
    c = client(data_dir)
    assert ">4<" in row(c.get("/data").text, "source-books-toscrape")
    conn = connect(data_dir / "scraper.db")
    conn.execute(
        "INSERT INTO records (run_id, source_id, topic, source_url, fetched_at, content_hash,"
        " fields) VALUES (2, 1, 'books', 'u', '2026-12-08T09:59:00Z', 'new', '{}')"
    )
    books = row(c.get("/data").text, "source-books-toscrape")
    assert ">5<" in books and "2026-12-08 09:59:00" in books
    conn.execute("DELETE FROM records WHERE id >= 4")  # as if an older backup were restored
    conn.close()
    assert ">3<" in row(c.get("/data").text, "source-books-toscrape")


def test_keyword_cache_is_refreshed_by_new_records(data_dir: Path) -> None:
    c = client(data_dir)
    assert "lisp" not in c.get("/trends").text
    conn = connect(data_dir / "scraper.db")
    conn.execute(
        "INSERT INTO records (run_id, source_id, topic, source_url, fetched_at, content_hash,"
        " fields) VALUES (2, 1, 'books', 'u', '2026-12-08T09:59:00Z', 'new',"
        ' \'{"title": "Lisp"}\')'
    )
    conn.close()
    assert re.search(r'id="kw-books">.*?lisp', c.get("/trends").text, re.S)


def alert_banner(html: str) -> str:
    if 'id="alerts"' not in html:
        return ""
    part = html[html.index('id="alerts"') :]
    return part[: part.index("</div>")]


@pytest.mark.parametrize("path", ["/", "/data", "/trends", "/schedules", "/status"])
@pytest.mark.parametrize("htmx", [False, True])
def test_every_page_has_a_banner_for_sources_whose_last_run_went_wrong(
    data_dir: Path, path: str, htmx: bool
) -> None:
    headers = {"HX-Request": "true"} if htmx else {}
    banner = alert_banner(client(data_dir).get(path, headers=headers).text)
    assert "books-toscrape" in banner and "failed" in banner
    assert 'href="/#run-6"' in banner and "2026-12-08 09:00:05" in banner
    assert "news-site" not in banner  # its last run (5) was ok
    assert "quiet-books" not in banner  # no runs


def test_banner_follows_the_latest_finished_run_of_each_source(data_dir: Path) -> None:
    conn = connect(data_dir / "scraper.db")
    conn.executescript(
        """
        INSERT INTO jobs (id, source_id, run_after, status, attempts) VALUES
            (7, 1, '2026-12-08T09:30:00Z', 'done', 1),
            (8, 2, '2026-12-08T09:30:00Z', 'done', 1),
            (9, 1, '2026-12-08T09:50:00Z', 'running', 1);
        INSERT INTO runs (id, job_id, started_at, finished_at, status) VALUES
            (7, 7, '2026-12-08T09:30:00Z', '2026-12-08T09:30:05Z', 'ok'),
            (8, 8, '2026-12-08T09:31:00Z', '2026-12-08T09:31:05Z', 'degraded'),
            (9, 9, '2026-12-08T09:50:00Z', NULL, NULL);
        INSERT INTO logs (run_id, ts, level, message) VALUES
            (8, '2026-12-08T09:31:05Z', 'warning', 'run degraded: fill rate 40%');
        """
    )
    conn.close()
    banner = alert_banner(client(data_dir).get("/").text)
    assert "books-toscrape" not in banner  # ok after the failure; run 9 is still running
    assert "news-site" in banner and "degraded" in banner and "fill rate 40%" in banner


def test_no_banner_when_every_last_run_is_ok(data_dir: Path) -> None:
    conn = connect(data_dir / "scraper.db")
    conn.execute("UPDATE runs SET status = 'ok'")
    conn.close()
    assert 'id="alerts"' not in client(data_dir).get("/status").text


@pytest.mark.parametrize("path", ["/", "/data", "/trends", "/schedules", "/status"])
def test_a_database_from_an_older_version_asks_for_the_worker_to_upgrade_it(
    tmp_path: Path, path: str
) -> None:
    old = tmp_path / "old-migrations"
    old.mkdir()
    for name in ("0001_init.sql", "0002_worker.sql"):
        (old / name).write_bytes((REPO / "src" / "webscrapper" / "migrations" / name).read_bytes())
    conn = connect(tmp_path / "scraper.db")
    migrate(conn, old)
    conn.close()
    c = client(tmp_path)
    r = c.get(path)
    assert r.status_code == 503 and "older version" in r.text
    assert c.post("/schedules/books-toscrape/run-now").status_code == 503
    assert readonly(tmp_path).execute("PRAGMA user_version").fetchone() == (2,)


def test_recipe_limits_are_cached_until_the_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 check 4: /schedules must not parse every recipe on every view (D-009)."""
    from webscrapper.dashboard import queries

    recipe = tmp_path / "r.yaml"
    body = (
        'name: r\ntopic: t\nstart_urls: ["https://example.org/"]\n'
        "item: { css: li }\nfields: { a: { css: a } }\n"
    )
    recipe.write_text(body + "rate_limit: { per_domain_rps: 0.5 }\n", encoding="utf-8")
    loads = 0
    real_load = queries.load_recipe

    def counting_load(path: Path) -> object:
        nonlocal loads
        loads += 1
        return real_load(path)

    monkeypatch.setattr(queries, "load_recipe", counting_load)
    first = queries._limits(str(recipe))
    assert queries._limits(str(recipe)) == first
    assert loads == 1 and "0.5 req/s" in first[0][0]

    recipe.write_text(body + "rate_limit: { per_domain_rps: 0.25 }\n", encoding="utf-8")
    os.utime(recipe, ns=(1, 1))  # a new mtime even on coarse file-system clocks
    assert "0.25 req/s" in queries._limits(str(recipe))[0][0]
    assert loads == 2
