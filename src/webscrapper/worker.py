"""The worker process (M5): syncs sources from recipes/, schedules them, and runs queued jobs.

Usage:
    uv run python -m webscrapper.worker                  run until Ctrl+C
    uv run python -m webscrapper.worker --enable NAME    resume a source paused by a block
"""

import argparse
import os
import signal
import sqlite3
import sys
import time
from collections.abc import Callable
from datetime import tzinfo
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler  # type: ignore[import-untyped]
from apscheduler.triggers.cron import CronTrigger  # type: ignore[import-untyped]

from webscrapper.browser import BrowserPool
from webscrapper.db import connect, migrate, utc_now
from webscrapper.fetch import BlockedError, Fetcher, Render
from webscrapper.jobs import (
    MAX_ATTEMPTS,
    STUCK_AFTER_SECONDS,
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
from webscrapper.notify import windows_toast
from webscrapper.pipeline import execute_run, summary
from webscrapper.recipe import Recipe, RecipeError, load_recipes
from webscrapper.run import load_dotenv
from webscrapper.storage import add_log, ensure_source, finish_run, start_run
from webscrapper.validate import DEFAULTS, Thresholds, global_thresholds

POLL_SECONDS = 5.0

# (contact, per_domain_rps, log, render): render is the shared browser for `render: browser`.
FetcherFactory = Callable[[str, float, Callable[[str], None], Render | None], Fetcher]


def _default_fetcher(
    contact: str, per_domain_rps: float, log: Callable[[str], None], render: Render | None
) -> Fetcher:
    return Fetcher(contact, per_domain_rps, log=log, render=render)


def _stderr(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


class Worker:
    """Runs one job at a time from the queue; every step is written to the logs table."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        recipes_dir: Path,
        data_dir: Path,
        contact: str,
        *,
        now: Callable[[], str] = utc_now,
        fetcher_factory: FetcherFactory = _default_fetcher,
        say: Callable[[str], None] = _stderr,
        stuck_after: float = STUCK_AFTER_SECONDS,
        thresholds: Thresholds = DEFAULTS,
        browser: BrowserPool | None = None,
        notify: Callable[[str, str], object] = lambda title, text: None,
    ) -> None:
        self.conn = conn
        # Called with (title, text) when a run is degraded or its job gives up (D-012).
        self.notify = notify
        # One browser for every `render: browser` job, started on first use (T-025).
        self.browser = browser if browser is not None else BrowserPool()
        self.thresholds = thresholds
        self.recipes_dir = recipes_dir
        self.data_dir = data_dir
        self.contact = contact
        self.now = now
        self.fetcher_factory = fetcher_factory
        self.say = say
        self.stuck_after = stuck_after
        self.pid = os.getpid()
        self.started_at = now()
        self.recipes: dict[str, tuple[Path, Recipe]] = {}
        self.current: tuple[Job, int] | None = None

    def log(self, run_id: int | None, level: str, message: str) -> None:
        ts = self.now()
        add_log(self.conn, run_id, level, message, ts)
        self.say(f"{ts} {level:<7} {message}")

    def sync_sources(self) -> None:
        """Load every recipe and make sure its source row exists and is up to date."""
        self.recipes = {r.name: (path, r) for path, r in load_recipes(self.recipes_dir)}
        for path, recipe in self.recipes.values():
            ensure_source(self.conn, recipe, path)
        names = ", ".join(self.recipes) or "none"
        self.log(
            None, "info", f"synced {len(self.recipes)} sources from {self.recipes_dir}: {names}"
        )

    def heartbeat(self) -> None:
        write_heartbeat(self.conn, self.pid, self.started_at, self.now())

    def run_one(self) -> bool:
        """Carry out dashboard requests, recover stuck jobs, then run the next due job if any.

        True if a job was run.
        """
        for message in handle_requests(self.conn, self.now()):
            self.log(None, "info", message)
        for job_id in requeue_stuck(self.conn, self.now(), self.stuck_after):
            self.log(
                None, "warning", f"job {job_id} was left running by a stopped worker; requeued"
            )
        job = claim(self.conn, self.now())
        if job is None:
            return False

        entry = self.recipes.get(job.source_name)
        run_id = start_run(self.conn, job.source_id, self.now(), job_id=job.id)
        self.current = (job, run_id)
        try:
            self._run(job, run_id, entry)
        finally:
            self.current = None
        return True

    def _run(self, job: Job, run_id: int, entry: tuple[Path, Recipe] | None) -> None:
        name = job.source_name
        self.log(
            run_id, "info", f"job {job.id} for {name}: attempt {job.attempts} of {MAX_ATTEMPTS}"
        )
        if entry is None:
            reason = f"recipe for {name} is no longer in {self.recipes_dir}"
            finish_run(self.conn, run_id, "failed", 0, 0, self.now(), error=reason)
            self.conn.execute(
                "UPDATE jobs SET status = 'dead', last_error = ? WHERE id = ?", (reason, job.id)
            )
            self.log(run_id, "error", f"job dead: {reason}")
            self.alert(name, "failed", reason)
            return
        _, recipe = entry
        render = self.browser.render if recipe.render == "browser" else None
        try:
            with self.fetcher_factory(
                self.contact,
                recipe.rate_limit.per_domain_rps,
                lambda message: self.log(run_id, "info", message),
                render,
            ) as fetcher:
                result = execute_run(
                    self.conn,
                    recipe,
                    self.data_dir,
                    job.source_id,
                    run_id,
                    fetcher.fetch,
                    self.now,
                    thresholds=self.thresholds,
                    log=lambda message: self.log(run_id, "info", message),
                )
        except BlockedError as e:
            bury_blocked(self.conn, job, str(e))
            self.log(
                run_id,
                "error",
                f"blocked: {e}. Source {name} is paused; check the site, then resume it with:"
                f" python -m webscrapper.worker --enable {name}",
            )
            self.alert(name, "blocked and paused", str(e))
        except Exception as e:
            status = retry_or_bury(self.conn, job, str(e), self.now())
            if status == "dead":
                self.log(
                    run_id, "error", f"run failed: {e}. Job dead after {job.attempts} attempts"
                )
                self.alert(name, "failed", f"{e} (gave up after {job.attempts} attempts)")
            else:
                (run_after,) = self.conn.execute(
                    "SELECT run_after FROM jobs WHERE id = ?", (job.id,)
                ).fetchone()
                self.log(run_id, "warning", f"run failed: {e}. Will retry at {run_after}")
        else:
            level, message = summary(result)
            self.log(run_id, level, message)
            if result.validation.status == "degraded":
                self.alert(name, "degraded", message)

    def alert(self, source: str, what: str, detail: str) -> None:
        """Tell the user on this computer; a notification that fails never stops the worker."""
        try:
            self.notify(f"WebScrapper: {source} {what}", detail)
        except Exception as e:
            self.log(None, "warning", f"could not show a notification: {e}")

    def close(self) -> None:
        """Stop the shared browser, if one was started, so no Chromium is left running."""
        self.browser.close()

    def abandon_current(self, reason: str) -> None:
        """On shutdown mid-job: fail the run and put the job straight back in the queue."""
        if self.current is None:
            return
        job, run_id = self.current
        finish_run(self.conn, run_id, "failed", 0, 0, self.now(), error=reason)
        self.conn.execute(
            "UPDATE jobs SET status = 'queued', run_after = ?, last_error = ? WHERE id = ?",
            (self.now(), reason, job.id),
        )
        self.log(run_id, "warning", f"job {job.id} interrupted ({reason}); requeued")


def build_scheduler(
    recipes: dict[str, tuple[Path, Recipe]],
    enqueue_source: Callable[[str], None],
    timezone: tzinfo | None = None,
) -> BackgroundScheduler:
    """One cron job per recipe with a schedule, in local time unless a timezone is given (T-016)."""
    scheduler = BackgroundScheduler(timezone=timezone) if timezone else BackgroundScheduler()
    for name, (_, recipe) in recipes.items():
        if recipe.schedule:
            scheduler.add_job(
                enqueue_source,
                CronTrigger.from_crontab(recipe.schedule, timezone=scheduler.timezone),
                args=[name],
                id=name,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=300,
            )
    return scheduler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="webscrapper.worker", description="Run the worker.")
    parser.add_argument("--recipes", type=Path, default=Path("recipes"), help="recipe folder")
    parser.add_argument(
        "--data-dir", type=Path, default=Path("data"), help="where scraper.db, raw/, exports/ live"
    )
    parser.add_argument(
        "--stuck-after",
        type=float,
        default=STUCK_AFTER_SECONDS,
        metavar="SECONDS",
        help="requeue a running job whose run started this long ago (default 600)",
    )
    parser.add_argument("--enable", metavar="NAME", help="resume a paused source, then exit")
    args = parser.parse_args(argv)

    args.data_dir.mkdir(parents=True, exist_ok=True)
    db_path = args.data_dir / "scraper.db"
    conn = connect(db_path)
    migrate(conn)

    if args.enable:
        if not set_enabled(conn, args.enable, True):
            _stderr(f"error: no source named '{args.enable}'")
            return 2
        add_log(conn, None, "info", f"source {args.enable} resumed by the user", utc_now())
        _stderr(f"source {args.enable} resumed; its next scheduled run will go ahead")
        return 0

    load_dotenv()
    contact = os.environ.get("WEBSCRAPPER_CONTACT", "").strip()
    if not contact:
        _stderr("error: set WEBSCRAPPER_CONTACT in .env (see .env.example)")
        return 2
    try:
        thresholds = global_thresholds()
    except ValueError as e:
        _stderr(f"error: {e} (see .env.example)")
        return 2

    worker = Worker(
        conn,
        args.recipes,
        args.data_dir,
        contact,
        stuck_after=args.stuck_after,
        thresholds=thresholds,
        notify=windows_toast,
    )
    try:
        worker.sync_sources()
    except RecipeError as e:
        _stderr(f"error: {e}")
        return 2

    def enqueue_source(name: str) -> None:
        # Runs on the scheduler's thread, so it needs its own connection.
        c = connect(db_path)
        try:
            (source_id,) = c.execute("SELECT id FROM sources WHERE name = ?", (name,)).fetchone()
            job_id = enqueue(c, source_id, utc_now())
            message = (
                f"scheduled run of {name} queued as job {job_id}"
                if job_id is not None
                else f"scheduled run of {name} skipped (already pending or paused)"
            )
            add_log(c, None, "info", message, utc_now())
            _stderr(f"{utc_now()} info    {message}")
        finally:
            c.close()

    # Ctrl+Break (Windows) and SIGTERM stop the worker like Ctrl+C: the current job is
    # requeued and the browser closed (T-025).
    def stop(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    for name in ("SIGBREAK", "SIGTERM"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)

    scheduler = build_scheduler(worker.recipes, enqueue_source)
    scheduler.start()
    for job in scheduler.get_jobs():
        worker.log(None, "info", f"{job.id}: next run at {job.next_run_time:%Y-%m-%d %H:%M %Z}")
    worker.log(None, "info", f"worker started (pid {worker.pid}); press Ctrl+C to stop")
    try:
        while True:
            worker.heartbeat()
            if not worker.run_one():
                time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        worker.abandon_current("worker stopped with Ctrl+C")
        worker.log(None, "info", "worker stopped")
    finally:
        scheduler.shutdown(wait=False)
        worker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
