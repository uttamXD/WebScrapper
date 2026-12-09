"""The job queue: the `jobs` table, claimed atomically by the worker (M5).

Statuses: queued -> running -> done; a failed attempt becomes `failed` with a later
run_after and is claimed again when due; after MAX_ATTEMPTS, or on a block, it is `dead`.
"""

import sqlite3
from dataclasses import dataclass

from webscrapper.db import shift, transaction

MAX_ATTEMPTS = 3
RETRY_DELAYS = (300, 900)  # seconds before attempt 2 and attempt 3 (T-015)
STUCK_AFTER_SECONDS = 600  # a running job whose run started longer ago is presumed orphaned

PENDING = ("queued", "failed", "running")


@dataclass(frozen=True)
class Job:
    id: int
    source_id: int
    source_name: str
    attempts: int  # including the attempt now starting


def enqueue(conn: sqlite3.Connection, source_id: int, now: str) -> int | None:
    """Queue a run of the source, due now. None if the source is paused or already pending."""
    with transaction(conn, "IMMEDIATE"):
        row = conn.execute("SELECT enabled FROM sources WHERE id = ?", (source_id,)).fetchone()
        if row is None or not row[0]:
            return None
        pending = conn.execute(
            f"SELECT 1 FROM jobs WHERE source_id = ? AND status IN {PENDING} LIMIT 1",
            (source_id,),
        ).fetchone()
        if pending:
            return None
        job_id = conn.execute(
            "INSERT INTO jobs (source_id, run_after, status) VALUES (?, ?, 'queued')",
            (source_id, now),
        ).lastrowid
    return job_id


def claim(conn: sqlite3.Connection, now: str) -> Job | None:
    """Take the oldest due job of an enabled source and mark it running, atomically."""
    with transaction(conn, "IMMEDIATE"):
        row = conn.execute(
            "SELECT j.id, j.source_id, s.name, j.attempts FROM jobs j"
            " JOIN sources s ON s.id = j.source_id"
            " WHERE j.status IN ('queued', 'failed') AND j.run_after <= ? AND s.enabled = 1"
            " ORDER BY j.run_after, j.id LIMIT 1",
            (now,),
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE jobs SET status = 'running', attempts = attempts + 1 WHERE id = ?", (row[0],)
        )
    return Job(id=row[0], source_id=row[1], source_name=row[2], attempts=row[3] + 1)


def retry_or_bury(conn: sqlite3.Connection, job: Job, error: str, now: str) -> str:
    """After a failed attempt: schedule a retry, or mark the job dead at the cap. Returns status."""
    if job.attempts >= MAX_ATTEMPTS:
        conn.execute(
            "UPDATE jobs SET status = 'dead', last_error = ? WHERE id = ?", (error, job.id)
        )
        return "dead"
    run_after = shift(now, RETRY_DELAYS[job.attempts - 1])
    conn.execute(
        "UPDATE jobs SET status = 'failed', run_after = ?, last_error = ? WHERE id = ?",
        (run_after, error, job.id),
    )
    return "failed"


def bury_blocked(conn: sqlite3.Connection, job: Job, reason: str) -> None:
    """A site blocked us: the job is dead and its source paused until the user re-enables it."""
    with transaction(conn):
        conn.execute(
            "UPDATE jobs SET status = 'dead', last_error = ? WHERE id = ?", (reason, job.id)
        )
        conn.execute("UPDATE sources SET enabled = 0 WHERE id = ?", (job.source_id,))


def set_enabled(conn: sqlite3.Connection, name: str, enabled: bool) -> bool:
    """Pause or resume a source by name. False if there is no such source."""
    cursor = conn.execute(
        "UPDATE sources SET enabled = ? WHERE name = ?", (1 if enabled else 0, name)
    )
    return cursor.rowcount > 0


_ACTION_NAMES = {"run_now": "run now", "pause": "pause", "resume": "resume"}


def handle_requests(conn: sqlite3.Connection, now: str) -> list[str]:
    """Carry out the dashboard's pending run-now, pause and resume requests, oldest first.

    Each request is marked handled with its result. Returns one log message per request.
    """
    rows = conn.execute(
        "SELECT q.id, q.action, q.source_id, s.name FROM requests q"
        " JOIN sources s ON s.id = q.source_id WHERE q.handled_at IS NULL ORDER BY q.id"
    ).fetchall()
    messages = []
    for request_id, action, source_id, name in rows:
        if action == "run_now":
            (enabled,) = conn.execute(
                "SELECT enabled FROM sources WHERE id = ?", (source_id,)
            ).fetchone()
            job_id = enqueue(conn, source_id, now) if enabled else None
            if job_id is not None:
                result = f"queued as job {job_id}"
            elif not enabled:
                result = "not queued, the source is paused"
            else:
                result = "not queued, a run is already pending"
        else:
            set_enabled(conn, name, action == "resume")
            result = "paused" if action == "pause" else "resumed"
        conn.execute(
            "UPDATE requests SET handled_at = ?, result = ? WHERE id = ?",
            (now, result, request_id),
        )
        messages.append(f"dashboard request: {_ACTION_NAMES[action]} {name}: {result}")
    return messages


def requeue_stuck(
    conn: sqlite3.Connection, now: str, stuck_after: float = STUCK_AFTER_SECONDS
) -> list[int]:
    """Requeue running jobs whose latest run started more than stuck_after seconds ago.

    Their unfinished runs are marked failed. A job already at the attempt cap is dead.
    Returns the ids of the jobs handled.
    """
    cutoff = shift(now, -stuck_after)
    with transaction(conn, "IMMEDIATE"):
        rows = conn.execute(
            "SELECT j.id, j.attempts FROM jobs j WHERE j.status = 'running' AND"
            " COALESCE((SELECT max(started_at) FROM runs WHERE job_id = j.id), j.run_after) < ?",
            (cutoff,),
        ).fetchall()
        for job_id, attempts in rows:
            conn.execute(
                "UPDATE runs SET status = 'failed', finished_at = ?"
                " WHERE job_id = ? AND finished_at IS NULL",
                (now, job_id),
            )
            if attempts >= MAX_ATTEMPTS:
                conn.execute(
                    "UPDATE jobs SET status = 'dead', last_error = ? WHERE id = ?",
                    ("worker stopped during the last allowed attempt", job_id),
                )
            else:
                conn.execute(
                    "UPDATE jobs SET status = 'queued', run_after = ?, last_error = ? WHERE id = ?",
                    (now, "worker stopped during the run; requeued", job_id),
                )
    return [job_id for job_id, _ in rows]


def write_heartbeat(conn: sqlite3.Connection, pid: int, started_at: str, now: str) -> None:
    conn.execute(
        "INSERT INTO worker (id, pid, started_at, heartbeat_at) VALUES (1, ?, ?, ?)"
        " ON CONFLICT (id) DO UPDATE SET"
        " pid = excluded.pid, started_at = excluded.started_at,"
        " heartbeat_at = excluded.heartbeat_at",
        (pid, started_at, now),
    )
