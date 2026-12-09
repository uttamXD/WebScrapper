"""One run of one recipe: fetch (or read snapshots), extract, store, export."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from webscrapper.extract import Page, Record, extract_records, fetch_pages
from webscrapper.recipe import Recipe
from webscrapper.storage import (
    ensure_source,
    finish_run,
    read_snapshots,
    save_records,
    save_snapshot,
    start_run,
    write_exports,
)
from webscrapper.validate import DEFAULTS, Thresholds, Validation, thresholds_for, validate


@dataclass
class RunResult:
    run_id: int
    pages: int
    records: list[Record]  # everything extracted, including records validation dropped
    saved: int
    exports: list[Path]
    validation: Validation


def summary(result: RunResult, unit: str = "pages") -> tuple[str, str]:
    """The (level, message) log line for a finished run; a degraded run's line gives the reason."""
    v = result.validation
    counts = f"{len(result.records)} records from {result.pages} {unit}, {result.saved} new"
    if v.status == "degraded":
        return "warning", f"run degraded: {v.reason}. {counts}"
    rate = "" if v.fill_rate is None else f", fill rate {v.fill_rate:.0%}"
    return "info", f"run ok: {counts}{rate}"


def run_recipe(
    conn: sqlite3.Connection,
    recipe: Recipe,
    recipe_path: Path,
    data_dir: Path,
    fetch: Callable[[str], str],
    now: Callable[[], str],
    max_pages: int | None = None,
    thresholds: Thresholds = DEFAULTS,
    log: Callable[[str], None] = lambda message: None,
) -> RunResult:
    """Fetch the recipe's pages, snapshot them, and store and export the records.

    Any error marks the run failed, with the reason on its job, and is raised again.
    """
    source_id = ensure_source(conn, recipe, recipe_path)
    run_id = start_run(conn, source_id, now())
    return execute_run(
        conn, recipe, data_dir, source_id, run_id, fetch, now, max_pages, thresholds, log
    )


def execute_run(
    conn: sqlite3.Connection,
    recipe: Recipe,
    data_dir: Path,
    source_id: int,
    run_id: int,
    fetch: Callable[[str], str],
    now: Callable[[], str],
    max_pages: int | None = None,
    thresholds: Thresholds = DEFAULTS,
    log: Callable[[str], None] = lambda message: None,
) -> RunResult:
    """Do the work of a run that has already been started (by hand or by the worker).

    max_pages overrides the recipe's page limit; log receives notes such as skipped links.
    """
    try:
        pages = fetch_pages(recipe, fetch, max_pages=max_pages, now=now, log=log)
        for seq, page in enumerate(pages, start=1):
            save_snapshot(data_dir, recipe.name, page, run_id, seq)
        return _store(conn, recipe, data_dir, source_id, run_id, pages, len(pages), now, thresholds)
    except Exception as e:
        finish_run(conn, run_id, "failed", 0, 0, now(), error=str(e))
        raise


def reextract(
    conn: sqlite3.Connection,
    recipe: Recipe,
    recipe_path: Path,
    data_dir: Path,
    snapshot_dir: Path,
    now: Callable[[], str],
    thresholds: Thresholds = DEFAULTS,
) -> RunResult:
    """Extract from saved snapshots instead of fetching; store and export as a normal run.

    Records keep the snapshot's original fetch time. The run reports 0 pages fetched.
    """
    pages = read_snapshots(snapshot_dir)
    source_id = ensure_source(conn, recipe, recipe_path)
    run_id = start_run(conn, source_id, now())
    try:
        return _store(conn, recipe, data_dir, source_id, run_id, pages, 0, now, thresholds)
    except Exception as e:
        finish_run(conn, run_id, "failed", 0, 0, now(), error=str(e))
        raise


def _store(
    conn: sqlite3.Connection,
    recipe: Recipe,
    data_dir: Path,
    source_id: int,
    run_id: int,
    pages: list[Page],
    pages_fetched: int,
    now: Callable[[], str],
    thresholds: Thresholds,
) -> RunResult:
    records = extract_records(pages, recipe)
    v = validate(records, recipe, thresholds_for(recipe, thresholds), len(pages))
    saved = save_records(conn, run_id, source_id, recipe.topic, v.kept)
    exports: list[Path] = []
    for date in sorted({r.fetched_at[:10] for r in v.kept}):
        exports.extend(write_exports(conn, data_dir, source_id, date))
    finish_run(
        conn,
        run_id,
        v.status,
        pages_fetched,
        saved,
        now(),
        fill_rate=v.fill_rate,
        records_kept=len(v.kept),
    )
    return RunResult(run_id, len(pages), records, saved, exports, v)
