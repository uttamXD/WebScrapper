"""One run of one recipe: fetch (or read snapshots), extract, store, export."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from webscrapper.extract import MAX_PAGES, Page, Record, extract_records, fetch_pages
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


@dataclass
class RunResult:
    run_id: int
    pages: int
    records: list[Record]
    saved: int
    exports: list[Path]


def run_recipe(
    conn: sqlite3.Connection,
    recipe: Recipe,
    recipe_path: Path,
    data_dir: Path,
    fetch: Callable[[str], str],
    now: Callable[[], str],
    max_pages: int = MAX_PAGES,
) -> RunResult:
    """Fetch the recipe's pages, snapshot them, and store and export the records.

    Any error marks the run failed, with the reason on its job, and is raised again.
    """
    source_id = ensure_source(conn, recipe, recipe_path)
    run_id = start_run(conn, source_id, now())
    return execute_run(conn, recipe, data_dir, source_id, run_id, fetch, now, max_pages)


def execute_run(
    conn: sqlite3.Connection,
    recipe: Recipe,
    data_dir: Path,
    source_id: int,
    run_id: int,
    fetch: Callable[[str], str],
    now: Callable[[], str],
    max_pages: int = MAX_PAGES,
) -> RunResult:
    """Do the work of a run that has already been started (by hand or by the worker)."""
    try:
        pages = fetch_pages(recipe, fetch, max_pages=max_pages, now=now)
        for seq, page in enumerate(pages, start=1):
            save_snapshot(data_dir, recipe.name, page, run_id, seq)
        return _store(conn, recipe, data_dir, source_id, run_id, pages, len(pages), now)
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
) -> RunResult:
    """Extract from saved snapshots instead of fetching; store and export as a normal run.

    Records keep the snapshot's original fetch time. The run reports 0 pages fetched.
    """
    pages = read_snapshots(snapshot_dir)
    source_id = ensure_source(conn, recipe, recipe_path)
    run_id = start_run(conn, source_id, now())
    try:
        return _store(conn, recipe, data_dir, source_id, run_id, pages, 0, now)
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
) -> RunResult:
    records = extract_records(pages, recipe)
    saved = save_records(conn, run_id, source_id, recipe.topic, records)
    exports: list[Path] = []
    for date in sorted({r.fetched_at[:10] for r in records}):
        exports.extend(write_exports(conn, data_dir, source_id, date))
    finish_run(conn, run_id, "ok", pages_fetched, saved, now())
    return RunResult(run_id, len(pages), records, saved, exports)
