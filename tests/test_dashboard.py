import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from webscrapper.dashboard import __main__ as dashboard_main
from webscrapper.dashboard.app import create_app, open_readonly
from webscrapper.db import connect, migrate

NOW = "2026-12-08T10:00:00Z"


def seed(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        INSERT INTO sources (id, name, topic, recipe_path, schedule) VALUES
            (1, 'books-toscrape', 'books', 'recipes/books-toscrape.yaml', '0 6 * * *'),
            (2, 'news-site', 'news', 'recipes/news-site.yaml', '0 7 * * *');
        INSERT INTO jobs (id, source_id, run_after, status, attempts, last_error) VALUES
            (1, 1, '2026-12-08T09:00:00Z', 'done', 1, NULL),
            (2, 1, '2026-12-08T09:10:00Z', 'done', 1, NULL),
            (3, 2, '2026-12-08T09:20:00Z', 'failed', 1,
                'https://news.example/ answered HTTP 503 after 3 retries'),
            (4, 1, '2026-12-08T09:59:00Z', 'running', 1, NULL),
            (5, 2, '2026-12-08T10:30:00Z', 'queued', 0, NULL);
        INSERT INTO runs (id, job_id, started_at, finished_at, pages_fetched, records_saved,
                          fill_rate, status) VALUES
            (1, 1, '2026-12-08T09:00:00Z', '2026-12-08T09:00:15Z', 5, 100, 1.0, 'ok'),
            (2, 2, '2026-12-08T09:10:00Z', '2026-12-08T09:12:05Z', 5, 0, 0.75, 'degraded'),
            (3, 3, '2026-12-08T09:20:00Z', '2026-12-08T09:20:40Z', 0, 0, NULL, 'failed'),
            (4, 4, '2026-12-08T09:59:30Z', NULL, 0, 0, NULL, NULL);
        INSERT INTO logs (run_id, ts, level, message) VALUES
            (NULL, '2026-12-08T08:59:00Z', 'info', 'worker started (pid 4242)'),
            (1, '2026-12-08T09:00:15Z', 'info', 'run ok: 100 records from 5 pages, 100 new'),
            (2, '2026-12-08T09:12:05Z', 'warning',
                'run degraded: 100 of 100 records dropped for missing a required field'
                || ' (price: 100). 100 records from 5 pages, 0 new'),
            (NULL, '2026-12-08T09:30:00Z', 'warning', 'odd page: <script>alert(1)</script>'),
            (4, '2026-12-08T09:59:30Z', 'info', 'job 4 for books-toscrape: attempt 1 of 3');
        INSERT INTO worker (id, pid, started_at, heartbeat_at)
            VALUES (1, 4242, '2026-12-08T08:59:00Z', '2026-12-08T09:59:55Z');
        """
    )


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    conn = connect(tmp_path / "scraper.db")
    migrate(conn)
    seed(conn)
    conn.close()
    return tmp_path


def client(data_dir: Path, now: str = NOW) -> TestClient:
    return TestClient(create_app(data_dir, now=lambda: now))


def rows_order(html: str, *needles: str) -> list[int]:
    return [html.index(n) for n in needles]


# --- Jobs and logs ---


def test_jobs_page_lists_runs_with_failed_and_degraded_first(data_dir: Path) -> None:
    r = client(data_dir).get("/")
    assert r.status_code == 200
    html = r.text
    failed, degraded, running, ok = rows_order(
        html, 'id="run-3"', 'id="run-2"', 'id="run-4"', 'id="run-1"'
    )
    assert failed < degraded < running < ok


def test_jobs_page_shows_status_duration_records_fill_and_reason(data_dir: Path) -> None:
    html = client(data_dir).get("/").text
    run2 = html[html.index('id="run-2"') :]
    run2 = run2[: run2.index("</tr>")]
    assert "degraded" in run2
    assert "2 min 5 s" in run2
    assert "75%" in run2
    assert "dropped for missing a required field" in run2
    run1 = html[html.index('id="run-1"') :]
    run1 = run1[: run1.index("</tr>")]
    assert "15 s" in run1 and ">100<" in run1 and "100%" in run1
    run3 = html[html.index('id="run-3"') :]
    run3 = run3[: run3.index("</tr>")]
    assert "HTTP 503 after 3 retries" in run3  # no log lines for this run: the job's error
    run4 = html[html.index('id="run-4"') :]
    run4 = run4[: run4.index("</tr>")]
    assert "running" in run4 and "30 s so far" in run4


def test_jobs_page_has_a_log_tail_newest_first_and_escapes_messages(data_dir: Path) -> None:
    html = client(data_dir).get("/").text
    tail = html[html.index('id="log-tail"') :]
    attempt, started = rows_order(tail, "job 4 for books-toscrape", "worker started (pid 4242)")
    assert attempt < started
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_htmx_refresh_returns_only_the_page_body(data_dir: Path) -> None:
    c = client(data_dir)
    full = c.get("/").text
    part = c.get("/", headers={"HX-Request": "true"}).text
    assert "<html" in full and "<nav" in full
    assert "<html" not in part and "<nav" not in part
    assert 'id="run-2"' in part and 'id="log-tail"' in part


# --- System status ---


def test_status_page_shows_heartbeat_queue_database_and_disk(data_dir: Path) -> None:
    r = client(data_dir).get("/status")
    assert r.status_code == 200
    html = r.text
    assert "pid 4242" in html
    assert "5 s ago" in html  # heartbeat 09:59:55, now 10:00:00
    assert re.search(r'id="queue-queued">\s*1\s*<', html)
    assert re.search(r'id="queue-retry">\s*1\s*<', html)
    assert re.search(r'id="queue-running">\s*1\s*<', html)
    assert re.search(r'id="queue-dead">\s*0\s*<', html)
    assert re.search(r'id="db-size">\s*[\d.]+ (KB|MB)\s*<', html)
    assert re.search(r'id="disk-free">\s*[\d.]+ (MB|GB|TB)\s*<', html)


def test_stale_heartbeat_with_no_running_job_says_the_worker_is_probably_stopped(
    data_dir: Path,
) -> None:
    conn = connect(data_dir / "scraper.db")
    conn.execute("UPDATE jobs SET status = 'done' WHERE id = 4")
    conn.close()
    html = client(data_dir, now="2026-12-08T10:05:00Z").get("/status").text
    assert "probably stopped" in html
    assert "5 min 5 s ago" in html


def test_stale_heartbeat_during_a_job_says_the_worker_is_busy(data_dir: Path) -> None:
    html = client(data_dir, now="2026-12-08T10:05:00Z").get("/status").text
    assert "running job 4 (books-toscrape)" in html
    assert "probably stopped" not in html


def test_status_without_a_worker_row_says_the_worker_has_never_run(data_dir: Path) -> None:
    conn = connect(data_dir / "scraper.db")
    conn.execute("DELETE FROM worker")
    conn.close()
    assert "has never run" in client(data_dir).get("/status").text


# --- Missing database, read-only access, local assets ---


@pytest.mark.parametrize("path", ["/", "/status"])
def test_missing_database_gives_a_readable_page_and_creates_nothing(
    tmp_path: Path, path: str
) -> None:
    r = client(tmp_path).get(path)
    assert r.status_code == 503
    assert "No database yet" in r.text
    assert not (tmp_path / "scraper.db").exists()


def test_dashboard_connection_cannot_write(data_dir: Path) -> None:
    conn = open_readonly(data_dir / "scraper.db")
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute(
            "INSERT INTO records (source_id, topic, source_url, fetched_at,"
            " content_hash, fields) VALUES (1, 'b', 'u', 't', 'h', '{}')"
        )
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM runs")
    conn.close()


def test_dashboard_writes_only_through_the_request_route(data_dir: Path) -> None:
    # M8: the one route that writes adds a run-now/pause/resume request row (T-023).
    app = create_app(data_dir)
    writers = []
    for route in app.routes:
        methods = set(getattr(route, "methods", None) or set())
        if methods - {"GET", "HEAD"}:
            writers.append((getattr(route, "path", ""), methods))
    assert writers == [("/schedules/{name}/{action}", {"POST"})]
    assert client(data_dir).post("/").status_code == 405


def test_pages_load_htmx_from_the_app_not_a_cdn(data_dir: Path) -> None:
    c = client(data_dir)
    for path in ["/", "/status"]:
        html = c.get(path).text
        assert '<script src="/static/htmx.min.js"' in html
        assert not re.search(r'<(script|link)[^>]+(src|href)="(https?:)?//', html)
    js = c.get("/static/htmx.min.js")
    assert js.status_code == 200 and len(js.content) > 40_000


# --- Command line: always 127.0.0.1 (D-008) ---


def test_main_serves_on_localhost_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(dashboard_main.uvicorn, "run", lambda app, **kw: calls.append(kw))
    assert dashboard_main.main(["--data-dir", str(tmp_path)]) == 0
    assert dashboard_main.main(["--data-dir", str(tmp_path), "--port", "9000"]) == 0
    assert [(c["host"], c["port"]) for c in calls] == [("127.0.0.1", 8765), ("127.0.0.1", 9000)]
    with pytest.raises(SystemExit):
        dashboard_main.main(["--host", "0.0.0.0"])
