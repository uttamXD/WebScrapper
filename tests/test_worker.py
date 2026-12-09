import shutil
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from webscrapper import worker as worker_module
from webscrapper.db import connect, migrate, shift
from webscrapper.extract import Record
from webscrapper.fetch import Fetcher, Render
from webscrapper.jobs import MAX_ATTEMPTS, claim, enqueue
from webscrapper.storage import save_records, start_run
from webscrapper.worker import Worker, build_scheduler

REPO = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures" / "books-toscrape"
PAGES = {
    "/index.html": (FIXTURES / "index.html").read_text(encoding="utf-8"),
    "/catalogue/page-2.html": (FIXTURES / "page-2.html").read_text(encoding="utf-8"),
}
T0 = "2026-12-08T06:00:00Z"

Handler = Callable[[httpx.Request], httpx.Response]


def books_site(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/robots.txt":
        return httpx.Response(404)
    return httpx.Response(200, text=PAGES.get(request.url.path, "<html></html>"))


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def now(self) -> str:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t = shift(self.t, seconds)


@pytest.fixture
def recipes(tmp_path: Path) -> Path:
    directory = tmp_path / "recipes"
    directory.mkdir()
    shutil.copy(FIXTURES / "recipe.yaml", directory / "books-toscrape.yaml")
    return directory


@pytest.fixture
def db(tmp_path: Path) -> sqlite3.Connection:
    conn = connect(tmp_path / "scraper.db")
    migrate(conn)
    return conn


def make_worker(
    db: sqlite3.Connection,
    recipes: Path,
    tmp_path: Path,
    clock: Clock,
    handler: Handler = books_site,
    said: list[str] | None = None,
    notified: list[tuple[str, str]] | None = None,
) -> Worker:
    def factory(
        contact: str, per_domain_rps: float, log: Callable[[str], None], render: Render | None
    ) -> Fetcher:
        return Fetcher(
            contact,
            per_domain_rps,
            transport=httpx.MockTransport(handler),
            sleep=lambda _: None,
            log=log,
            render=render,
        )

    w = Worker(
        db,
        recipes,
        tmp_path / "data",
        "mailto:me@example.org",
        now=clock.now,
        fetcher_factory=factory,
        say=(said.append if said is not None else lambda _: None),
        notify=(lambda t, x: notified.append((t, x)))
        if notified is not None
        else (lambda t, x: None),
    )
    w.sync_sources()
    return w


def source_id(db: sqlite3.Connection) -> int:
    sid: int = db.execute("SELECT id FROM sources WHERE name = 'books-toscrape'").fetchone()[0]
    return sid


def count(db: sqlite3.Connection, table: str) -> int:
    n: int = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return n


def test_sync_sources_registers_each_recipe(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    make_worker(db, recipes, tmp_path, Clock())
    assert db.execute("SELECT name, topic, schedule, enabled FROM sources").fetchall() == [
        ("books-toscrape", "books", None, 1)
    ]


def test_enqueued_job_is_run_with_runs_records_and_logs(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    clock = Clock()
    said: list[str] = []
    notified: list[tuple[str, str]] = []
    w = make_worker(db, recipes, tmp_path, clock, said=said, notified=notified)
    job_id = enqueue(db, source_id(db), T0)

    assert w.run_one() is True
    assert w.run_one() is False  # nothing left

    assert db.execute("SELECT status, attempts FROM jobs WHERE id = ?", (job_id,)).fetchone() == (
        "done",
        1,
    )
    assert db.execute(
        "SELECT job_id, pages_fetched, records_saved, status FROM runs"
    ).fetchall() == [(job_id, 3, 40, "ok")]
    assert count(db, "records") == 40
    messages = [m for (m,) in db.execute("SELECT message FROM logs WHERE run_id = 1 ORDER BY id")]
    assert messages[0] == f"job {job_id} for books-toscrape: attempt 1 of {MAX_ATTEMPTS}"
    assert "fetching https://books.toscrape.com/index.html" in messages
    assert messages[-1] == "run ok: 40 records from 3 pages, 40 new, fill rate 100%"
    assert db.execute("SELECT DISTINCT run_id FROM logs ORDER BY run_id").fetchall() == [
        (None,),  # "synced 1 sources", a worker-level message
        (1,),
    ]
    assert any("run ok" in line for line in said)
    assert notified == []  # an ok run is not announced


def test_redesigned_site_gives_a_degraded_run_with_the_reason_logged(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    redesign = (FIXTURES / "redesign.html").read_text(encoding="utf-8")

    def site(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/index.html":
            return httpx.Response(200, text=redesign)
        return books_site(request)

    said: list[str] = []
    notified: list[tuple[str, str]] = []
    w = make_worker(db, recipes, tmp_path, Clock(), handler=site, said=said, notified=notified)
    job_id = enqueue(db, source_id(db), T0)
    assert w.run_one() is True

    # Degraded is not a failure: the job is done, not retried.
    assert db.execute("SELECT status, attempts FROM jobs WHERE id = ?", (job_id,)).fetchone() == (
        "done",
        1,
    )
    (status, fill_rate, saved) = db.execute(
        "SELECT status, fill_rate, records_saved FROM runs"
    ).fetchone()
    assert (status, saved) == ("degraded", 20)  # page 2 is unchanged and still saved
    assert fill_rate == 140 / 160  # 40 records x 4 fields, 20 prices empty
    (level, message) = db.execute(
        "SELECT level, message FROM logs WHERE run_id = 1 ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert level == "warning"
    assert message == (
        "run degraded: 20 of 40 records dropped for missing a required field (price: 20)."
        " 40 records from 3 pages, 20 new"
    )
    assert any("run degraded" in line for line in said)
    assert notified == [("WebScrapper: books-toscrape degraded", message)]


def test_worker_killed_mid_run_is_recovered_and_completes_once(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    clock = Clock()
    w = make_worker(db, recipes, tmp_path, clock)
    sid = source_id(db)
    job_id = enqueue(db, sid, T0)
    # Simulate a worker that claimed the job, saved some records, then was killed.
    job = claim(db, T0)
    assert job is not None
    run_id = start_run(db, sid, T0, job_id=job_id)
    partial = [
        Record(
            "https://books.toscrape.com/index.html",
            T0,
            {
                "title": "A Light in the ...",
                "url": "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html",
                "price": "£51.77",
                "availability": "In stock",
            },
        )
    ]
    assert save_records(db, run_id, sid, "books", partial) == 1

    clock.advance(60)
    assert w.run_one() is False  # still inside the stuck timeout: left alone
    clock.advance(600)
    assert w.run_one() is True  # requeued, then run again

    assert db.execute("SELECT status, attempts FROM jobs").fetchall() == [("done", 2)]
    assert db.execute("SELECT status, records_saved FROM runs ORDER BY id").fetchall() == [
        ("failed", 0),
        ("ok", 39),
    ]
    assert count(db, "records") == 40  # no duplicates
    assert (
        db.execute(
            "SELECT count(*) FROM logs WHERE run_id IS NULL AND message LIKE '%requeued%'"
        ).fetchone()[0]
        == 1
    )


def test_job_that_keeps_failing_ends_dead(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404 if request.url.path == "/robots.txt" else 503)

    clock = Clock()
    notified: list[tuple[str, str]] = []
    w = make_worker(db, recipes, tmp_path, clock, handler=broken, notified=notified)
    job_id = enqueue(db, source_id(db), T0)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert w.run_one() is True
        # Attempts that will be retried are not announced; only giving up is.
        assert len(notified) == (1 if attempt == MAX_ATTEMPTS else 0)
        clock.advance(3600)
    assert w.run_one() is False
    status, attempts, error = db.execute(
        "SELECT status, attempts, last_error FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()
    assert (status, attempts) == ("dead", MAX_ATTEMPTS)
    assert "HTTP 503" in error
    assert db.execute("SELECT DISTINCT status FROM runs").fetchall() == [("failed",)]
    last = db.execute("SELECT level, message FROM logs ORDER BY id DESC LIMIT 1").fetchone()
    assert last[0] == "error" and "dead" in last[1]
    (title, text) = notified[0]
    assert title == "WebScrapper: books-toscrape failed"
    assert "HTTP 503" in text and f"after {MAX_ATTEMPTS} attempts" in text


def test_block_pauses_the_source(db: sqlite3.Connection, recipes: Path, tmp_path: Path) -> None:
    def forbidden(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404 if request.url.path == "/robots.txt" else 403)

    clock = Clock()
    notified: list[tuple[str, str]] = []
    w = make_worker(db, recipes, tmp_path, clock, handler=forbidden, notified=notified)
    sid = source_id(db)
    enqueue(db, sid, T0)
    assert w.run_one() is True
    assert db.execute("SELECT status FROM jobs").fetchall() == [("dead",)]
    assert db.execute("SELECT enabled FROM sources").fetchone() == (0,)
    message = db.execute("SELECT message FROM logs ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert "paused" in message and "--enable books-toscrape" in message
    assert enqueue(db, sid, shift(T0, 86400)) is None
    assert [t for t, _ in notified] == ["WebScrapper: books-toscrape blocked and paused"]


def test_a_notification_that_fails_does_not_stop_the_worker(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    w = make_worker(db, recipes, tmp_path, Clock())

    def broken(title: str, text: str) -> None:
        raise RuntimeError("no toast today")

    w.notify = broken
    (recipes / "books-toscrape.yaml").unlink()
    enqueue(db, source_id(db), T0)
    w.recipes = {}
    assert w.run_one() is True
    assert db.execute("SELECT status FROM jobs").fetchone() == ("dead",)
    last = db.execute("SELECT level, message FROM logs ORDER BY id DESC LIMIT 1").fetchone()
    assert last == ("warning", "could not show a notification: no toast today")


def test_job_whose_recipe_file_is_gone_is_dead(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    clock = Clock()
    make_worker(db, recipes, tmp_path, clock)
    enqueue(db, source_id(db), T0)
    (recipes / "books-toscrape.yaml").unlink()
    w = make_worker(db, recipes, tmp_path, clock)
    assert w.run_one() is True
    status, error = db.execute("SELECT status, last_error FROM jobs").fetchone()
    assert status == "dead" and "recipe" in error


def test_heartbeat_is_written(db: sqlite3.Connection, recipes: Path, tmp_path: Path) -> None:
    clock = Clock()
    w = make_worker(db, recipes, tmp_path, clock)
    w.heartbeat()
    clock.advance(5)
    w.heartbeat()
    (pid, started, beat) = db.execute("SELECT pid, started_at, heartbeat_at FROM worker").fetchone()
    assert pid > 0 and started == T0 and beat == "2026-12-08T06:00:05Z"


def test_scheduler_has_one_cron_job_per_scheduled_recipe(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    # Recipes carry no schedule since M10 (D-011); the scheduler stays for one that has.
    (recipes / "scheduled.yaml").write_text(
        (recipes / "books-toscrape.yaml")
        .read_text(encoding="utf-8")
        .replace("name: books-toscrape", "name: scheduled")
        + 'schedule: "0 6 * * *"\n',
        encoding="utf-8",
    )
    w = make_worker(db, recipes, tmp_path, Clock())
    tz = ZoneInfo("Asia/Kathmandu")
    enqueued: list[str] = []
    scheduler = build_scheduler(w.recipes, enqueued.append, timezone=tz)
    jobs = scheduler.get_jobs()
    assert [j.id for j in jobs] == ["scheduled"]
    next_fire = jobs[0].trigger.get_next_fire_time(None, datetime(2026, 12, 8, 5, 30, tzinfo=tz))
    assert next_fire == datetime(2026, 12, 8, 6, 0, tzinfo=tz)
    jobs[0].func(*jobs[0].args)
    assert enqueued == ["scheduled"]


def test_enable_command_unpauses_a_source(
    db: sqlite3.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db.execute("INSERT INTO sources (name, topic, recipe_path, enabled) VALUES ('x', 't', 'p', 0)")
    code = worker_module.main(["--data-dir", str(tmp_path), "--enable", "x"])
    assert code == 0
    assert db.execute("SELECT enabled FROM sources").fetchone() == (1,)
    assert worker_module.main(["--data-dir", str(tmp_path), "--enable", "nope"]) == 2
    assert "no source named 'nope'" in capsys.readouterr().err


def test_run_now_from_the_dashboard_is_run_by_the_worker(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    from fastapi.testclient import TestClient

    from webscrapper.dashboard.app import create_app

    clock = Clock()
    w = make_worker(db, recipes, tmp_path, clock)
    # The worker's database lives in tmp_path; the dashboard reads the same file.
    dashboard = TestClient(create_app(tmp_path, now=clock.now))
    assert w.run_one() is False  # nothing scheduled yet

    r = dashboard.post("/schedules/books-toscrape/run-now", follow_redirects=False)
    assert r.status_code == 303
    assert w.run_one() is True

    assert db.execute("SELECT status, records_saved FROM runs").fetchall() == [("ok", 40)]
    assert db.execute("SELECT status FROM jobs").fetchall() == [("done",)]
    assert db.execute("SELECT result FROM requests").fetchall() == [("queued as job 1",)]
    logs = [m for (m,) in db.execute("SELECT message FROM logs ORDER BY id")]
    assert "dashboard request: run now books-toscrape: queued as job 1" in logs
    assert "<td>queued as job 1</td>" in dashboard.get("/schedules").text  # listed as handled


def test_pause_from_the_dashboard_stops_scheduled_runs(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    from fastapi.testclient import TestClient

    from webscrapper.dashboard.app import create_app

    clock = Clock()
    w = make_worker(db, recipes, tmp_path, clock)
    dashboard = TestClient(create_app(tmp_path, now=clock.now))
    dashboard.post("/schedules/books-toscrape/pause")
    enqueue(db, source_id(db), T0)  # queued before the worker saw the pause
    assert w.run_one() is False  # the request is handled first, so the job waits
    assert db.execute("SELECT enabled FROM sources").fetchone() == (0,)
    dashboard.post("/schedules/books-toscrape/resume")
    assert w.run_one() is True


def test_browser_recipe_is_rendered_by_the_shared_browser(
    db: sqlite3.Connection, recipes: Path, tmp_path: Path
) -> None:
    import asyncio

    from webscrapper.browser import BrowserPool

    shutil.copy(
        REPO / "tests" / "fixtures" / "quotes-js" / "recipe.yaml", recipes / "quotes-js.yaml"
    )
    rendered = (Path(__file__).parent / "fixtures" / "quotes-js" / "rendered.html").read_text(
        encoding="utf-8"
    )
    seen: list[str] = []
    launches: list[int] = []

    class Engine:
        closed = False

        async def render(self, url: str, user_agent: str) -> httpx.Response:
            seen.append(url)
            await asyncio.sleep(0)
            return httpx.Response(200, text=rendered if url.endswith("/js/") else "<html/>")

        async def close(self) -> None:
            Engine.closed = True

    async def launch() -> Engine:
        launches.append(1)
        return Engine()

    def robots_only(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/robots.txt", "pages must go through the browser"
        return httpx.Response(404)

    clock = Clock()
    w = make_worker(db, recipes, tmp_path, clock, handler=robots_only)
    w.browser = BrowserPool(launch=launch)
    (quotes_id,) = db.execute("SELECT id FROM sources WHERE name = 'quotes-js'").fetchone()
    enqueue(db, quotes_id, T0)
    assert w.run_one() is True
    assert db.execute("SELECT status, pages_fetched, records_saved FROM runs").fetchall() == [
        ("ok", 2, 10)
    ]
    assert seen[0] == "https://quotes.toscrape.com/js/"
    enqueue(db, quotes_id, T0)  # a second job reuses the same browser
    clock.advance(1)
    assert w.run_one() is True
    assert launches == [1]
    w.close()
    assert Engine.closed
