import sqlite3
import threading
from pathlib import Path

import pytest

from webscrapper.db import connect, migrate
from webscrapper.jobs import (
    MAX_ATTEMPTS,
    RETRY_DELAYS,
    Job,
    bury_blocked,
    claim,
    enqueue,
    handle_requests,
    requeue_stuck,
    retry_or_bury,
    set_enabled,
    write_heartbeat,
)
from webscrapper.recipe import Recipe
from webscrapper.storage import ensure_source, start_run

T0 = "2026-12-08T06:00:00Z"


def make_recipe(name: str = "demo") -> Recipe:
    return Recipe.model_validate(
        {
            "name": name,
            "topic": "news",
            "start_urls": ["https://example.org/"],
            "item": {"css": "article"},
            "fields": {"title": {"css": "h2"}},
        }
    )


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "scraper.db"
    migrate(connect(path))
    return path


@pytest.fixture
def db(db_path: Path) -> sqlite3.Connection:
    return connect(db_path)


@pytest.fixture
def source(db: sqlite3.Connection) -> int:
    return ensure_source(db, make_recipe(), Path("recipes/demo.yaml"))


def job_row(db: sqlite3.Connection, job_id: int) -> tuple[str, int, str, str | None]:
    row = db.execute(
        "SELECT status, attempts, run_after, last_error FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()
    return (row[0], row[1], row[2], row[3])


# --- enqueue ------------------------------------------------------------------------------


def test_enqueue_creates_a_queued_job(db: sqlite3.Connection, source: int) -> None:
    job_id = enqueue(db, source, T0)
    assert job_id is not None
    assert job_row(db, job_id) == ("queued", 0, T0, None)


@pytest.mark.parametrize("status", ["queued", "failed", "running"])
def test_enqueue_skips_a_source_that_already_has_a_pending_job(
    db: sqlite3.Connection, source: int, status: str
) -> None:
    job_id = enqueue(db, source, T0)
    db.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))
    assert enqueue(db, source, "2026-12-08T06:01:00Z") is None


@pytest.mark.parametrize("status", ["done", "dead"])
def test_enqueue_after_a_finished_job_is_allowed(
    db: sqlite3.Connection, source: int, status: str
) -> None:
    job_id = enqueue(db, source, T0)
    db.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))
    assert enqueue(db, source, "2026-12-08T06:01:00Z") is not None


def test_enqueue_skips_a_paused_source(db: sqlite3.Connection, source: int) -> None:
    assert set_enabled(db, "demo", False)
    assert enqueue(db, source, T0) is None


def test_set_enabled_reports_unknown_source(db: sqlite3.Connection) -> None:
    assert not set_enabled(db, "nope", True)


# --- claim --------------------------------------------------------------------------------


def test_claim_takes_the_oldest_due_job_and_marks_it_running(
    db: sqlite3.Connection, source: int
) -> None:
    other = ensure_source(db, make_recipe("other"), Path("recipes/other.yaml"))
    later = enqueue(db, source, "2026-12-08T06:05:00Z")
    earlier = enqueue(db, other, T0)
    job = claim(db, "2026-12-08T06:10:00Z")
    assert job == Job(id=earlier, source_id=other, source_name="other", attempts=1)
    assert job_row(db, earlier)[:2] == ("running", 1)
    assert later is not None and job_row(db, later)[0] == "queued"


def test_claim_ignores_jobs_not_yet_due(db: sqlite3.Connection, source: int) -> None:
    enqueue(db, source, "2026-12-08T07:00:00Z")
    assert claim(db, T0) is None


def test_claim_ignores_paused_sources(db: sqlite3.Connection, source: int) -> None:
    enqueue(db, source, T0)
    set_enabled(db, "demo", False)
    assert claim(db, T0) is None


def test_claim_returns_none_when_queue_is_empty(db: sqlite3.Connection) -> None:
    assert claim(db, T0) is None


def test_two_workers_cannot_claim_the_same_job(
    db_path: Path, db: sqlite3.Connection, source: int
) -> None:
    enqueue(db, source, T0)
    barrier = threading.Barrier(4)
    results: list[Job | None] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def worker() -> None:
        conn = connect(db_path)
        barrier.wait()
        try:
            job = claim(conn, T0)
        except Exception as e:  # e.g. "database is locked" if claiming is not serialized
            with lock:
                errors.append(e)
        else:
            with lock:
                results.append(job)
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sum(job is not None for job in results) == 1
    assert db.execute("SELECT attempts FROM jobs").fetchone()[0] == 1


# --- failure handling ---------------------------------------------------------------------


def test_failed_job_is_retried_later_then_dies_at_the_cap(
    db: sqlite3.Connection, source: int
) -> None:
    job_id = enqueue(db, source, T0)
    assert job_id is not None
    now = T0
    statuses = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        job = claim(db, now)
        assert job is not None and job.attempts == attempt
        statuses.append(retry_or_bury(db, job, f"boom {attempt}", now))
        status, _, run_after, error = job_row(db, job_id)
        assert error == f"boom {attempt}"
        if status == "failed":
            assert claim(db, now) is None  # not due yet
            now = run_after
    assert statuses == ["failed"] * (MAX_ATTEMPTS - 1) + ["dead"]
    assert claim(db, "2026-12-31T00:00:00Z") is None


def test_retry_delays_grow(db: sqlite3.Connection, source: int) -> None:
    job_id = enqueue(db, source, T0)
    assert job_id is not None
    job = claim(db, T0)
    assert job is not None
    retry_or_bury(db, job, "boom", T0)
    assert job_row(db, job_id)[2] == "2026-12-08T06:05:00Z"
    assert RETRY_DELAYS[0] == 300
    job = claim(db, "2026-12-08T06:05:00Z")
    assert job is not None
    retry_or_bury(db, job, "boom", "2026-12-08T06:05:00Z")
    assert job_row(db, job_id)[2] == "2026-12-08T06:20:00Z"


def test_blocked_job_is_dead_and_its_source_paused(db: sqlite3.Connection, source: int) -> None:
    job_id = enqueue(db, source, T0)
    assert job_id is not None
    job = claim(db, T0)
    assert job is not None
    bury_blocked(db, job, "HTTP 403")
    assert job_row(db, job_id)[0] == "dead"
    assert db.execute("SELECT enabled FROM sources WHERE id = ?", (source,)).fetchone()[0] == 0
    assert enqueue(db, source, "2026-12-09T06:00:00Z") is None
    assert set_enabled(db, "demo", True)
    assert enqueue(db, source, "2026-12-09T06:00:00Z") is not None


# --- stuck jobs ---------------------------------------------------------------------------


def start_claimed(db: sqlite3.Connection, source: int, at: str) -> tuple[int, int]:
    job_id = enqueue(db, source, at)
    assert job_id is not None
    job = claim(db, at)
    assert job is not None
    run_id = start_run(db, source, at, job_id=job_id)
    return job_id, run_id


def test_job_stuck_past_the_timeout_is_requeued_and_its_run_failed(
    db: sqlite3.Connection, source: int
) -> None:
    job_id, run_id = start_claimed(db, source, T0)
    assert requeue_stuck(db, "2026-12-08T06:09:59Z", stuck_after=600) == []
    assert requeue_stuck(db, "2026-12-08T06:10:01Z", stuck_after=600) == [job_id]
    status, attempts, run_after, error = job_row(db, job_id)
    assert (status, attempts, run_after) == ("queued", 1, "2026-12-08T06:10:01Z")
    assert error is not None and "worker stopped" in error
    assert db.execute(
        "SELECT status, finished_at FROM runs WHERE id = ?", (run_id,)
    ).fetchone() == ("failed", "2026-12-08T06:10:01Z")


def test_stuck_job_at_the_attempt_cap_is_dead(db: sqlite3.Connection, source: int) -> None:
    job_id, _ = start_claimed(db, source, T0)
    db.execute("UPDATE jobs SET attempts = ? WHERE id = ?", (MAX_ATTEMPTS, job_id))
    requeue_stuck(db, "2026-12-08T07:00:00Z", stuck_after=600)
    assert job_row(db, job_id)[0] == "dead"


def test_finished_runs_are_not_touched_by_recovery(db: sqlite3.Connection, source: int) -> None:
    job_id = enqueue(db, source, T0)
    db.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job_id,))
    assert requeue_stuck(db, "2026-12-09T00:00:00Z", stuck_after=600) == []


# --- heartbeat ----------------------------------------------------------------------------


def test_heartbeat_keeps_one_row_up_to_date(db: sqlite3.Connection) -> None:
    write_heartbeat(db, pid=42, started_at=T0, now=T0)
    write_heartbeat(db, pid=42, started_at=T0, now="2026-12-08T06:00:05Z")
    assert db.execute("SELECT id, pid, started_at, heartbeat_at FROM worker").fetchall() == [
        (1, 42, T0, "2026-12-08T06:00:05Z")
    ]


# --- requests from the dashboard (M8) -----------------------------------------------------


def request(db: sqlite3.Connection, source: int, action: str) -> None:
    db.execute(
        "INSERT INTO requests (source_id, action, requested_at) VALUES (?, ?, ?)",
        (source, action, T0),
    )


def test_run_now_request_queues_a_job_and_is_marked_handled(
    db: sqlite3.Connection, source: int
) -> None:
    request(db, source, "run_now")
    assert handle_requests(db, T0) == ["dashboard request: run now demo: queued as job 1"]
    assert job_row(db, 1) == ("queued", 0, T0, None)
    assert db.execute("SELECT handled_at, result FROM requests").fetchall() == [
        (T0, "queued as job 1")
    ]
    assert handle_requests(db, T0) == []  # handled once only


def test_run_now_is_not_queued_twice_or_for_a_paused_source(
    db: sqlite3.Connection, source: int
) -> None:
    enqueue(db, source, T0)
    request(db, source, "run_now")
    request(db, source, "pause")
    request(db, source, "run_now")
    request(db, source, "resume")
    assert handle_requests(db, T0) == [
        "dashboard request: run now demo: not queued, a run is already pending",
        "dashboard request: pause demo: paused",
        "dashboard request: run now demo: not queued, the source is paused",
        "dashboard request: resume demo: resumed",
    ]
    assert db.execute("SELECT enabled FROM sources").fetchone() == (1,)
    assert db.execute("SELECT count(*) FROM jobs").fetchone() == (1,)
