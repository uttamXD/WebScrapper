import csv
import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from webscrapper.db import connect, migrate
from webscrapper.extract import Page, Record
from webscrapper.recipe import Recipe
from webscrapper.storage import (
    content_hash,
    ensure_source,
    finish_run,
    read_snapshots,
    save_records,
    save_snapshot,
    start_run,
    write_exports,
)


def make_recipe(name: str = "demo", topic: str = "news") -> Recipe:
    return Recipe.model_validate(
        {
            "name": name,
            "topic": topic,
            "start_urls": ["https://example.org/"],
            "item": {"css": "article"},
            "fields": {"title": {"css": "h2"}, "price": {"css": ".p"}},
            "schedule": "0 6 * * *",
        }
    )


@pytest.fixture
def db(tmp_path: Path) -> sqlite3.Connection:
    conn = connect(tmp_path / "scraper.db")
    migrate(conn)
    return conn


def rec(title: str, at: str = "2026-12-08T09:30:00Z", page: str = "https://example.org/") -> Record:
    return Record(page_url=page, fetched_at=at, fields={"title": title, "price": "£1.00"})


def count(conn: sqlite3.Connection, table: str) -> int:
    n: int = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return n


def test_content_hash_is_sha256_of_canonical_json() -> None:
    expected = hashlib.sha256('{"a":"1","b":"é"}'.encode()).hexdigest()
    assert content_hash({"b": "é", "a": "1"}) == expected


def test_content_hash_changes_when_a_value_changes() -> None:
    assert content_hash({"a": "1"}) != content_hash({"a": "2"})
    assert content_hash({"a": None}) != content_hash({"a": ""})


def test_ensure_source_inserts_then_updates_in_place(db: sqlite3.Connection) -> None:
    first = ensure_source(db, make_recipe(topic="news"), Path("recipes/demo.yaml"))
    second = ensure_source(db, make_recipe(topic="tech"), Path("recipes/demo.yaml"))
    assert first == second
    row = db.execute("SELECT name, topic, recipe_path, schedule, enabled FROM sources").fetchall()
    assert row == [("demo", "tech", "recipes/demo.yaml", "0 6 * * *", 1)]


def test_start_and_finish_run_record_job_and_run(db: sqlite3.Connection) -> None:
    source_id = ensure_source(db, make_recipe(), Path("recipes/demo.yaml"))
    run_id = start_run(db, source_id, now="2026-12-08T09:30:00Z")
    assert db.execute("SELECT status, attempts FROM jobs").fetchall() == [("running", 1)]
    finish_run(db, run_id, "ok", pages_fetched=3, records_saved=40, now="2026-12-08T09:30:09Z")
    assert db.execute(
        "SELECT started_at, finished_at, pages_fetched, records_saved, status FROM runs"
    ).fetchall() == [("2026-12-08T09:30:00Z", "2026-12-08T09:30:09Z", 3, 40, "ok")]
    assert db.execute("SELECT status, last_error FROM jobs").fetchall() == [("done", None)]


def test_failed_run_marks_job_failed_with_error(db: sqlite3.Connection) -> None:
    source_id = ensure_source(db, make_recipe(), Path("recipes/demo.yaml"))
    run_id = start_run(db, source_id, now="2026-12-08T09:30:00Z")
    finish_run(db, run_id, "failed", 0, 0, now="2026-12-08T09:30:01Z", error="HTTP 403")
    assert db.execute("SELECT status FROM runs").fetchall() == [("failed",)]
    assert db.execute("SELECT status, last_error FROM jobs").fetchall() == [("failed", "HTTP 403")]


def test_save_records_stores_metadata_and_skips_duplicates(db: sqlite3.Connection) -> None:
    recipe = make_recipe()
    source_id = ensure_source(db, recipe, Path("recipes/demo.yaml"))
    run_id = start_run(db, source_id, now="2026-12-08T09:30:00Z")
    records = [rec("A"), rec("B"), rec("A", page="https://example.org/p2")]  # A twice
    assert save_records(db, run_id, source_id, recipe.topic, records) == 2
    assert save_records(db, run_id, source_id, recipe.topic, records) == 0
    assert count(db, "records") == 2
    row = db.execute(
        "SELECT run_id, source_id, topic, source_url, fetched_at, content_hash, fields"
        " FROM records ORDER BY id LIMIT 1"
    ).fetchone()
    assert row == (
        run_id,
        source_id,
        "news",
        "https://example.org/",
        "2026-12-08T09:30:00Z",
        content_hash({"title": "A", "price": "£1.00"}),
        '{"title": "A", "price": "£1.00"}',
    )


def test_same_content_from_another_source_is_kept(db: sqlite3.Connection) -> None:
    a = ensure_source(db, make_recipe("a"), Path("recipes/a.yaml"))
    b = ensure_source(db, make_recipe("b"), Path("recipes/b.yaml"))
    run_a = start_run(db, a, now="2026-12-08T09:30:00Z")
    run_b = start_run(db, b, now="2026-12-08T09:30:00Z")
    assert save_records(db, run_a, a, "news", [rec("A")]) == 1
    assert save_records(db, run_b, b, "news", [rec("A")]) == 1


def test_snapshot_is_saved_byte_for_byte_and_read_back(tmp_path: Path) -> None:
    html = "<html>\n<body>£ café</body>\n</html>\n"
    path = save_snapshot(
        tmp_path,
        "demo",
        Page("https://example.org/a", html, "2026-12-08T09:30:00Z"),
        run_id=7,
        seq=1,
    )
    digest = hashlib.sha256(html.encode()).hexdigest()
    assert path == tmp_path / "raw" / "demo" / "2026-12-08" / f"{digest}.html"
    assert path.read_bytes() == html.encode()  # no CRLF translation on Windows
    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta == {
        "url": "https://example.org/a",
        "fetched_at": "2026-12-08T09:30:00Z",
        "source": "demo",
        "run_id": 7,
        "seq": 1,
        "kind": "list",
    }


def test_read_snapshots_returns_pages_in_fetch_order(tmp_path: Path) -> None:
    # Same second, URLs in reverse alphabetical order: only seq gives the true order.
    first = Page("https://example.org/z", "<p>1</p>", "2026-12-08T09:30:00Z")
    second = Page("https://example.org/a", "<p>2</p>", "2026-12-08T09:30:00Z")
    earlier_run = Page("https://example.org/m", "<p>0</p>", "2026-12-08T08:00:00Z")
    save_snapshot(tmp_path, "demo", second, run_id=2, seq=2)
    save_snapshot(tmp_path, "demo", first, run_id=2, seq=1)
    save_snapshot(tmp_path, "demo", earlier_run, run_id=1, seq=1)
    assert read_snapshots(tmp_path / "raw" / "demo" / "2026-12-08") == [
        earlier_run,
        first,
        second,
    ]


def test_read_snapshots_of_missing_or_empty_dir_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="no snapshots"):
        read_snapshots(tmp_path / "nope")
    with pytest.raises(FileNotFoundError, match="no snapshots"):
        read_snapshots(tmp_path)


def test_exports_hold_that_days_records_with_metadata(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    recipe = make_recipe()
    source_id = ensure_source(db, recipe, Path("recipes/demo.yaml"))
    other_id = ensure_source(db, make_recipe("other"), Path("recipes/other.yaml"))
    run_id = start_run(db, source_id, now="2026-12-08T09:30:00Z")
    save_records(db, run_id, source_id, "news", [rec("A"), rec("Old", at="2026-12-07T23:59:59Z")])
    save_records(db, run_id, other_id, "news", [rec("Other")])

    jsonl, csv_path = write_exports(db, tmp_path, source_id, "2026-12-08")

    assert jsonl == tmp_path / "exports" / "news" / "demo-2026-12-08.jsonl"
    assert csv_path == tmp_path / "exports" / "news" / "demo-2026-12-08.csv"
    lines = jsonl.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [
        {
            "id": 1,
            "run_id": run_id,
            "source": "demo",
            "topic": "news",
            "source_url": "https://example.org/",
            "fetched_at": "2026-12-08T09:30:00Z",
            "content_hash": content_hash({"title": "A", "price": "£1.00"}),
            "fields": {"title": "A", "price": "£1.00"},
        }
    ]
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM so Excel reads UTF-8
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert rows == [
        [
            "id",
            "run_id",
            "source",
            "topic",
            "source_url",
            "fetched_at",
            "content_hash",
            "title",
            "price",
        ],
        [
            "1",
            str(run_id),
            "demo",
            "news",
            "https://example.org/",
            "2026-12-08T09:30:00Z",
            content_hash({"title": "A", "price": "£1.00"}),
            "A",
            "£1.00",
        ],
    ]


def test_csv_writes_missing_values_as_empty(db: sqlite3.Connection, tmp_path: Path) -> None:
    recipe = make_recipe()
    source_id = ensure_source(db, recipe, Path("recipes/demo.yaml"))
    run_id = start_run(db, source_id, now="2026-12-08T09:30:00Z")
    record = Record("https://example.org/", "2026-12-08T09:30:00Z", {"title": "A", "price": None})
    save_records(db, run_id, source_id, "news", [record])
    _, csv_path = write_exports(db, tmp_path, source_id, "2026-12-08")
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["price"] == ""
