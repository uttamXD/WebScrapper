"""Read-only queries and display formatting for the dashboard pages."""

import json
import re
import shutil
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, tzinfo
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlparse

from webscrapper.dashboard import analysis
from webscrapper.recipe import RecipeError, load_recipe
from webscrapper.storage import csv_cell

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
class Alert:
    source: str
    status: str  # failed or degraded
    run_id: int
    finished: str
    note: str


# Each source's latest finished run, kept only when it failed or was degraded (D-012).
_ALERTS_SQL = """
SELECT s.name, r.status, r.id, r.finished_at, j.last_error,
       (SELECT l.message FROM logs l WHERE l.run_id = r.id ORDER BY l.id DESC LIMIT 1)
FROM sources s
JOIN runs r ON r.id = (
    SELECT max(r2.id) FROM runs r2 JOIN jobs j2 ON j2.id = r2.job_id
    WHERE j2.source_id = s.id AND r2.status IS NOT NULL)
JOIN jobs j ON j.id = r.job_id
WHERE r.status IN ('failed', 'degraded')
ORDER BY r.id DESC
"""


def alerts(conn: sqlite3.Connection) -> list[Alert]:
    """Sources whose last finished run failed or was degraded; cleared by their next ok run."""
    return [
        Alert(
            source=name,
            status=status,
            run_id=run_id,
            finished=show_time(finished),
            note=last_log or error or "",
        )
        for name, status, run_id, finished, error, last_log in conn.execute(_ALERTS_SQL)
    ]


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


# --- Data by topic (M8) ---

RECENT_RECORDS = 20
_SUMMARY_CHARS = 300


def topics(conn: sqlite3.Connection) -> list[str]:
    return [t for (t,) in conn.execute("SELECT DISTINCT topic FROM sources ORDER BY topic")]


def _last_runs(conn: sqlite3.Connection) -> dict[int, tuple[str, str]]:
    """Each source's latest run: source id -> (started_at, status)."""
    return {
        source_id: (started, status or "running")
        for source_id, started, status in conn.execute(
            "SELECT j.source_id, r.started_at, r.status FROM runs r JOIN jobs j ON j.id = r.job_id"
            " WHERE r.id IN (SELECT max(r2.id) FROM runs r2 JOIN jobs j2 ON j2.id = r2.job_id"
            " GROUP BY j2.source_id)"
        )
    }


@dataclass
class SourceData:
    topic: str
    name: str
    records: int
    newest: str  # fetch time of its newest record
    last_run: str
    last_status: str
    exports: list[tuple[str, str]]  # (label, href) for the latest day's files
    export_days: int


def _export_files(data_dir: Path, topic: str, name: str) -> tuple[list[tuple[str, str]], int]:
    directory = data_dir / "exports" / topic
    if not directory.is_dir():
        return [], 0
    pattern = re.compile(rf"^{re.escape(name)}-(\d{{4}}-\d{{2}}-\d{{2}})\.(jsonl|csv)$")
    by_day: dict[str, list[str]] = {}
    for path in directory.iterdir():
        match = pattern.match(path.name)
        if match:
            by_day.setdefault(match.group(1), []).append(path.name)
    if not by_day:
        return [], 0
    latest = max(by_day)
    links = [
        (f"{latest} {f.rsplit('.', 1)[1].upper()}", f"/exports/{quote(topic)}/{quote(f)}")
        for f in sorted(by_day[latest], key=lambda f: f.endswith(".csv"))
    ]
    return links, len(by_day)


class RecordCounts:
    """Records per (topic, source id), with the newest fetch time, kept up to date cheaply.

    Counting every record on each page view is too slow for a year of data (T-024).
    Records are only ever inserted, so after one full count each call counts only the
    rows with a higher id than last time. If the highest id goes down (the database was
    replaced), it counts from scratch.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._max_id = 0
        self._counts: dict[tuple[str, int], tuple[int, str]] = {}

    def get(self, conn: sqlite3.Connection) -> dict[tuple[str, int], tuple[int, str]]:
        with self._lock:
            (top,) = conn.execute("SELECT coalesce(max(id), 0) FROM records").fetchone()
            if top < self._max_id:
                self._max_id, self._counts = 0, {}
            if top > self._max_id:
                for t, sid, n, newest in conn.execute(
                    "SELECT topic, source_id, count(*), max(fetched_at) FROM records"
                    " WHERE id > ? AND id <= ? GROUP BY topic, source_id",
                    (self._max_id, top),
                ):
                    old_n, old_newest = self._counts.get((t, sid), (0, ""))
                    self._counts[(t, sid)] = (old_n + n, max(old_newest, newest))
                self._max_id = top
            return dict(self._counts)


def source_data(
    conn: sqlite3.Connection, data_dir: Path, counts: RecordCounts, topic: str | None = None
) -> list[SourceData]:
    """Record counts per topic and source (sources with no records included), by topic."""
    sources = {
        sid: (name, t) for sid, name, t in conn.execute("SELECT id, name, topic FROM sources")
    }
    last = _last_runs(conn)
    rows: list[tuple[str, int, int, str | None]] = [
        (t, sid, n, newest) for (t, sid), (n, newest) in counts.get(conn).items()
    ]
    seen = {sid for _, sid, _, _ in rows}
    rows += [(t, sid, 0, None) for sid, (_, t) in sources.items() if sid not in seen]
    result = []
    for t, sid, n, newest in rows:
        if topic is not None and t != topic:
            continue
        name = sources[sid][0]
        started, status = last.get(sid, ("", ""))
        exports, days = _export_files(data_dir, t, name)
        result.append(
            SourceData(t, name, n, show_time(newest), show_time(started), status, exports, days)
        )
    result.sort(key=lambda s: (s.topic, s.name))
    return result


@dataclass
class RecordRow:
    id: int
    source: str
    topic: str
    url: str
    fetched: str
    summary: str


def recent_records(
    conn: sqlite3.Connection, topic: str | None = None, limit: int = RECENT_RECORDS
) -> list[RecordRow]:
    """The newest saved records (by id), with their fields as one line of text."""
    where, params = ("WHERE r.topic = ?", [topic]) if topic is not None else ("", [])
    rows = conn.execute(
        "SELECT r.id, s.name, r.topic, r.source_url, r.fetched_at, r.fields FROM records r"
        f" JOIN sources s ON s.id = r.source_id {where} ORDER BY r.id DESC LIMIT ?",
        [*params, limit],
    )
    result = []
    for rid, source, t, url, fetched, fields in rows:
        text = "; ".join(f"{k}: {csv_cell(v)}" for k, v in json.loads(fields).items() if v)
        if len(text) > _SUMMARY_CHARS:
            text = text[: _SUMMARY_CHARS - 1] + "…"
        result.append(RecordRow(rid, source, t, url, show_time(fetched), text))
    return result


# --- Schedules and quotas (M8) ---


@dataclass
class ScheduleRow:
    name: str
    topic: str
    schedule: str
    enabled: bool
    next_run: str
    pending: str  # the source's pending job, in words
    last_run: str
    last_status: str
    limits: list[str]  # "host: N req/s (one every S s)"
    recipe_problem: str
    waiting: list[str]  # dashboard requests the worker has not handled yet


def _limits(recipe_path: str) -> tuple[list[str], str]:
    path = Path(recipe_path)
    if not path.is_file():
        return [], "recipe not found"
    # Parsing YAML is most of this page's time, so keep each recipe's result until its file changes.
    stat = path.stat()
    return _limits_of_file(recipe_path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=256)
def _limits_of_file(recipe_path: str, mtime_ns: int, size: int) -> tuple[list[str], str]:
    path = Path(recipe_path)
    try:
        recipe = load_recipe(path)
    except RecipeError:
        return [], "recipe is invalid"
    rps = recipe.rate_limit.per_domain_rps
    hosts = dict.fromkeys(urlparse(u).hostname or u for u in recipe.start_urls)
    return [f"{h}: {rps:g} req/s (one every {1 / rps:g} s)" for h in hosts], ""


def _pending_text(status: str, run_after: str, now: str) -> str:
    if status == "running":
        return "running"
    if status == "failed":
        return f"retry at {show_time(run_after)}"
    return "queued, due now" if run_after <= now else f"queued for {show_time(run_after)}"


def schedule_rows(conn: sqlite3.Connection, now: str, timezone: tzinfo) -> list[ScheduleRow]:
    pending = {
        sid: _pending_text(status, run_after, now)
        for sid, status, run_after in conn.execute(
            "SELECT source_id, status, run_after FROM jobs"
            " WHERE status IN ('queued', 'failed', 'running') ORDER BY id"
        )
    }
    waiting: dict[int, list[str]] = {}
    for sid, action in conn.execute(
        "SELECT source_id, action FROM requests WHERE handled_at IS NULL ORDER BY id"
    ):
        waiting.setdefault(sid, []).append(action.replace("_", " "))
    last = _last_runs(conn)
    rows = []
    for sid, name, topic, recipe_path, schedule, enabled in conn.execute(
        "SELECT id, name, topic, recipe_path, schedule, enabled FROM sources ORDER BY name"
    ):
        limits, problem = _limits(recipe_path)
        started, status = last.get(sid, ("", ""))
        rows.append(
            ScheduleRow(
                name=name,
                topic=topic,
                schedule=schedule or "",
                enabled=bool(enabled),
                next_run=analysis.next_run(schedule, now, timezone) if enabled else "",
                pending=pending.get(sid, ""),
                last_run=show_time(started),
                last_status=status,
                limits=limits,
                recipe_problem=problem,
                waiting=waiting.get(sid, []),
            )
        )
    return rows


@dataclass
class RequestRow:
    source: str
    action: str
    requested: str
    handled: str
    result: str


def recent_requests(conn: sqlite3.Connection, limit: int = 10) -> list[RequestRow]:
    return [
        RequestRow(source, action.replace("_", " "), show_time(req), show_time(done), result or "")
        for source, action, req, done, result in conn.execute(
            "SELECT s.name, q.action, q.requested_at, q.handled_at, q.result FROM requests q"
            " JOIN sources s ON s.id = q.source_id ORDER BY q.id DESC LIMIT ?",
            (limit,),
        )
    ]
