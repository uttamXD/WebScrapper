"""Read-only queries and display formatting for the dashboard pages."""

import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

RECENT_RUNS = 50
LOG_TAIL = 50
# The worker writes its heartbeat every 5 s while idle, but not during a job (T-020).
STALE_AFTER_SECONDS = 60

_TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def seconds_between(earlier: str, later: str) -> float:
    delta = datetime.strptime(later, _TS_FORMAT) - datetime.strptime(earlier, _TS_FORMAT)
    return delta.total_seconds()


def human_duration(seconds: float) -> str:
    s = max(0, round(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60} s"
    return f"{s // 3600} h {s % 3600 // 60} min"


def human_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def show_time(ts: str | None) -> str:
    """2026-12-08T09:30:00Z -> 2026-12-08 09:30:00 (pages say the times are UTC)."""
    return ts.replace("T", " ").removesuffix("Z") if ts else ""


@dataclass
class RunRow:
    id: int
    source: str
    status: str  # ok, degraded, failed or running
    started: str
    duration: str
    pages: int
    saved: int
    fill: str
    note: str


# Failed and degraded runs first, then running, then ok; newest first within each.
_RUNS_SQL = """
SELECT r.id, s.name, r.status, r.started_at, r.finished_at, r.pages_fetched,
       r.records_saved, r.fill_rate, j.last_error,
       (SELECT l.message FROM logs l WHERE l.run_id = r.id ORDER BY l.id DESC LIMIT 1)
FROM (SELECT * FROM runs ORDER BY id DESC LIMIT ?) r
JOIN jobs j ON j.id = r.job_id
JOIN sources s ON s.id = j.source_id
ORDER BY CASE
    WHEN r.status = 'failed' THEN 0
    WHEN r.status = 'degraded' THEN 1
    WHEN r.status IS NULL THEN 2
    ELSE 3 END,
  r.id DESC
"""


def recent_runs(conn: sqlite3.Connection, now: str, limit: int = RECENT_RUNS) -> list[RunRow]:
    rows = []
    for (
        run_id,
        source,
        status,
        started,
        finished,
        pages,
        saved,
        fill,
        error,
        last_log,
    ) in conn.execute(_RUNS_SQL, (limit,)):
        if finished:
            duration = human_duration(seconds_between(started, finished))
        else:
            duration = f"{human_duration(seconds_between(started, now))} so far"
        rows.append(
            RunRow(
                id=run_id,
                source=source,
                status=status or "running",
                started=show_time(started),
                duration=duration,
                pages=pages,
                saved=saved,
                fill="" if fill is None else f"{fill:.0%}",
                # A hand-started run that failed has no log lines; its reason is on the job.
                note=last_log or (error if status == "failed" else None) or "",
            )
        )
    return rows


@dataclass
class LogRow:
    run_id: int | None
    ts: str
    level: str
    message: str


def log_tail(conn: sqlite3.Connection, limit: int = LOG_TAIL) -> list[LogRow]:
    return [
        LogRow(run_id, show_time(ts), level, message)
        for run_id, ts, level, message in conn.execute(
            "SELECT run_id, ts, level, message FROM logs ORDER BY id DESC LIMIT ?", (limit,)
        )
    ]


@dataclass
class WorkerStatus:
    state: str  # never, alive, busy, stopped
    summary: str
    pid: int | None = None
    started: str = ""
    heartbeat: str = ""
    heartbeat_age: str = ""


def worker_status(conn: sqlite3.Connection, now: str) -> WorkerStatus:
    row = conn.execute("SELECT pid, started_at, heartbeat_at FROM worker WHERE id = 1").fetchone()
    if row is None:
        return WorkerStatus("never", "The worker has never run against this database.")
    pid, started, heartbeat = row
    age_seconds = seconds_between(heartbeat, now)
    age = f"{human_duration(age_seconds)} ago"
    running = conn.execute(
        "SELECT j.id, s.name FROM jobs j JOIN sources s ON s.id = j.source_id"
        " WHERE j.status = 'running' ORDER BY j.id LIMIT 1"
    ).fetchone()
    if age_seconds <= STALE_AFTER_SECONDS:
        state, summary = "alive", "Worker is running."
        if running:
            summary = f"Worker is running job {running[0]} ({running[1]})."
    elif running:
        state = "busy"
        summary = (
            f"Worker is probably running job {running[0]} ({running[1]}); the heartbeat"
            " pauses during a job. If this lasts more than 10 minutes, the worker may have died."
        )
    else:
        state, summary = "stopped", "No recent heartbeat: the worker is probably stopped."
    return WorkerStatus(state, summary, pid, show_time(started), show_time(heartbeat), age)


def queue_depth(conn: sqlite3.Connection) -> dict[str, int]:
    """Jobs by status: queued, retry (failed, waiting to retry), running, dead."""
    counts = dict(conn.execute("SELECT status, count(*) FROM jobs GROUP BY status").fetchall())
    return {
        "queued": counts.get("queued", 0),
        "retry": counts.get("failed", 0),
        "running": counts.get("running", 0),
        "dead": counts.get("dead", 0),
    }


def database_size(db_path: Path) -> int:
    """The database file plus its WAL and shared-memory files, in bytes."""
    total = 0
    for suffix in ("", "-wal", "-shm"):
        path = db_path.with_name(db_path.name + suffix)
        if path.is_file():
            total += path.stat().st_size
    return total


def disk_free(directory: Path) -> int:
    return shutil.disk_usage(directory).free
