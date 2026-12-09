"""Persist what a run produced: records in SQLite, raw page snapshots, JSONL and CSV exports.

Layout under the data directory (guide: 03 - Architecture/Storage Layout):
    scraper.db
    raw/<source>/<date>/<sha256 of html>.html   plus a .json sidecar (url, fetched_at, run, seq)
    exports/<topic>/<source>-<date>.jsonl and .csv
"""

import csv
import hashlib
import json
import sqlite3
from pathlib import Path

from webscrapper.db import transaction
from webscrapper.extract import Page, Record, Value
from webscrapper.recipe import Recipe

METADATA_COLUMNS = ["id", "run_id", "source", "topic", "source_url", "fetched_at", "content_hash"]

# How a list value (a field with `all: true`) is written in one CSV cell (T-027).
CSV_LIST_SEPARATOR = " | "


def csv_cell(value: Value) -> str:
    if value is None:
        return ""
    return CSV_LIST_SEPARATOR.join(value) if isinstance(value, list) else value


def content_hash(fields: dict[str, Value]) -> str:
    """SHA-256 of the fields as canonical JSON (sorted keys, no spaces, UTF-8) (T-008)."""
    canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def ensure_source(conn: sqlite3.Connection, recipe: Recipe, recipe_path: Path) -> int:
    """Insert the recipe's source row, or update it in place; return its id."""
    row = conn.execute(
        "INSERT INTO sources (name, topic, recipe_path, schedule) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (name) DO UPDATE SET"
        " topic = excluded.topic, recipe_path = excluded.recipe_path,"
        " schedule = excluded.schedule"
        " RETURNING id",
        (recipe.name, recipe.topic, recipe_path.as_posix(), recipe.schedule),
    ).fetchone()
    source_id: int = row[0]
    return source_id


def start_run(conn: sqlite3.Connection, source_id: int, now: str, job_id: int | None = None) -> int:
    """Record a run for a job the worker claimed; return the run id.

    Without a job_id (a run started by hand), a job row is created for it first,
    already running with one attempt (T-011).
    """
    with transaction(conn):
        if job_id is None:
            job_id = conn.execute(
                "INSERT INTO jobs (source_id, run_after, status, attempts)"
                " VALUES (?, ?, 'running', 1)",
                (source_id, now),
            ).lastrowid
        run_id = conn.execute(
            "INSERT INTO runs (job_id, started_at) VALUES (?, ?)", (job_id, now)
        ).lastrowid
    assert run_id is not None
    return run_id


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    status: str,
    pages_fetched: int,
    records_saved: int,
    now: str,
    error: str | None = None,
    fill_rate: float | None = None,
    records_kept: int | None = None,
) -> None:
    """Close a run as ok, degraded or failed; a degraded run's job is still done (not retried).

    records_kept is how many records passed validation; those not saved were duplicates.
    """
    with transaction(conn):
        conn.execute(
            "UPDATE runs SET finished_at = ?, pages_fetched = ?, records_saved = ?, status = ?,"
            " fill_rate = ?, records_kept = ? WHERE id = ?",
            (now, pages_fetched, records_saved, status, fill_rate, records_kept, run_id),
        )
        conn.execute(
            "UPDATE jobs SET status = ?, last_error = ?"
            " WHERE id = (SELECT job_id FROM runs WHERE id = ?)",
            ("failed" if status == "failed" else "done", error, run_id),
        )


def add_log(
    conn: sqlite3.Connection, run_id: int | None, level: str, message: str, now: str
) -> None:
    """Append a line to the logs table; run_id is None for worker-level messages."""
    conn.execute(
        "INSERT INTO logs (run_id, ts, level, message) VALUES (?, ?, ?, ?)",
        (run_id, now, level, message),
    )


def save_records(
    conn: sqlite3.Connection, run_id: int, source_id: int, topic: str, records: list[Record]
) -> int:
    """Insert records, skipping any whose content hash this source already has. Return new rows."""
    saved = 0
    with transaction(conn):
        for r in records:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO records"
                " (run_id, source_id, topic, source_url, fetched_at, content_hash, fields)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    source_id,
                    topic,
                    r.page_url,
                    r.fetched_at,
                    content_hash(r.fields),
                    json.dumps(r.fields, ensure_ascii=False),
                ),
            )
            saved += cursor.rowcount
    return saved


def save_snapshot(data_dir: Path, source: str, page: Page, run_id: int, seq: int) -> Path:
    """Write the page's HTML byte for byte, plus a JSON sidecar saying where it came from.

    The sidecar (T-009) records url, fetched_at, run and seq, so pages can be re-extracted
    in their original order with relative links resolved correctly, and kind (list or
    detail, T-026), so a detail recipe re-extracts only from detail pages.
    """
    data = page.html.encode("utf-8")
    directory = data_dir / "raw" / source / page.fetched_at[:10]
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{hashlib.sha256(data).hexdigest()}.html"
    path.write_bytes(data)
    meta = {
        "url": page.url,
        "fetched_at": page.fetched_at,
        "source": source,
        "run_id": run_id,
        "seq": seq,
        "kind": page.kind,
    }
    path.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return path


def read_snapshots(directory: Path) -> list[Page]:
    """Read snapshots back as pages, in the order they were fetched.

    A sidecar from before M9b has no kind; its page is a list page, as all pages were then.
    """
    sidecars = sorted(directory.glob("*.json")) if directory.is_dir() else []
    if not sidecars:
        raise FileNotFoundError(f"no snapshots in {directory}")
    found = []
    for sidecar in sidecars:
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        html = sidecar.with_suffix(".html").read_bytes().decode("utf-8")
        key = (meta["fetched_at"], meta["run_id"], meta["seq"])
        page = Page(meta["url"], html, meta["fetched_at"])
        if meta.get("kind") == "detail":
            page.kind = "detail"
        found.append((key, page))
    found.sort(key=lambda item: item[0])
    return [page for _, page in found]


def write_exports(
    conn: sqlite3.Connection, data_dir: Path, source_id: int, date: str
) -> tuple[Path, Path]:
    """(Re)write the JSONL and CSV export of the records this source first saw on date (UTC)."""
    name, topic = conn.execute(
        "SELECT name, topic FROM sources WHERE id = ?", (source_id,)
    ).fetchone()
    rows = conn.execute(
        "SELECT r.id, r.run_id, s.name, r.topic, r.source_url, r.fetched_at, r.content_hash,"
        " r.fields FROM records r JOIN sources s ON s.id = r.source_id"
        " WHERE r.source_id = ? AND substr(r.fetched_at, 1, 10) = ? ORDER BY r.id",
        (source_id, date),
    ).fetchall()
    directory = data_dir / "exports" / topic
    directory.mkdir(parents=True, exist_ok=True)
    jsonl_path = directory / f"{name}-{date}.jsonl"
    csv_path = directory / f"{name}-{date}.csv"

    records = [
        (dict(zip(METADATA_COLUMNS, row[:7], strict=True)), json.loads(row[7])) for row in rows
    ]
    field_names: list[str] = []
    for _, fields in records:
        field_names.extend(k for k in fields if k not in field_names)

    with jsonl_path.open("w", encoding="utf-8", newline="\n") as f:
        for meta, fields in records:
            f.write(json.dumps({**meta, "fields": fields}, ensure_ascii=False) + "\n")
    # utf-8-sig adds a BOM so Excel shows characters such as £ correctly (T-010).
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(METADATA_COLUMNS + field_names)
        for meta, fields in records:
            writer.writerow(list(meta.values()) + [csv_cell(fields.get(k)) for k in field_names])
    return jsonl_path, csv_path
