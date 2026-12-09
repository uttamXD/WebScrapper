import sqlite3
from pathlib import Path

import pytest

from webscrapper.db import connect, migrate, shift

# Hand-copied from the guide's 03 - Architecture/Data Model.md. Do not derive from the code.
EXPECTED_COLUMNS = {
    "sources": ["id", "name", "topic", "recipe_path", "schedule", "enabled"],
    "jobs": ["id", "source_id", "run_after", "status", "attempts", "last_error"],
    "runs": [
        "id",
        "job_id",
        "started_at",
        "finished_at",
        "pages_fetched",
        "records_saved",
        "fill_rate",
        "status",
        # Added in M8 (T-023): records kept after validation; kept - saved = duplicates.
        "records_kept",
    ],
    "records": [
        "id",
        "run_id",
        "source_id",
        "topic",
        "source_url",
        "fetched_at",
        "content_hash",
        "fields",
    ],
    "logs": ["id", "run_id", "ts", "level", "message"],
    # Added in M5 (D-016): one row, the worker's heartbeat.
    "worker": ["id", "pid", "started_at", "heartbeat_at"],
    # Added in M8 (T-023): run-now, pause and resume requests from the dashboard.
    "requests": ["id", "source_id", "action", "requested_at", "handled_at", "result"],
}


@pytest.fixture
def db(tmp_path: Path) -> sqlite3.Connection:
    conn = connect(tmp_path / "scraper.db")
    migrate(conn)
    return conn


def table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {r[0] for r in rows}


def test_fresh_database_has_exactly_the_expected_tables(db: sqlite3.Connection) -> None:
    assert table_names(db) == set(EXPECTED_COLUMNS)


@pytest.mark.parametrize("table", sorted(EXPECTED_COLUMNS))
def test_table_columns_match_data_model(db: sqlite3.Connection, table: str) -> None:
    cols = [r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()]
    assert cols == EXPECTED_COLUMNS[table]


def test_wal_mode_is_on_and_persists(tmp_path: Path) -> None:
    path = tmp_path / "scraper.db"
    conn = connect(path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    # WAL is a property of the file: a plain sqlite3 connection sees it too.
    plain = sqlite3.connect(path)
    assert plain.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    plain.close()


def test_connect_enables_foreign_keys_and_busy_timeout(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scraper.db")
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] >= 5000


def test_migrate_twice_applies_nothing_the_second_time(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scraper.db")
    assert migrate(conn) == [1, 2, 3]
    assert migrate(conn) == []
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3


def test_failed_migration_rolls_back_completely(tmp_path: Path) -> None:
    mig = tmp_path / "migrations"
    mig.mkdir()
    (mig / "0001_first.sql").write_text("CREATE TABLE a (id INTEGER PRIMARY KEY);")
    (mig / "0002_broken.sql").write_text(
        "CREATE TABLE b (id INTEGER PRIMARY KEY);\nTHIS IS NOT SQL;"
    )
    conn = connect(tmp_path / "scraper.db")
    with pytest.raises(sqlite3.Error):
        migrate(conn, mig)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    assert table_names(conn) == {"a"}


def test_migrations_apply_in_numeric_order(tmp_path: Path) -> None:
    mig = tmp_path / "migrations"
    mig.mkdir()
    (mig / "0010_later.sql").write_text("ALTER TABLE a ADD COLUMN x TEXT;")
    (mig / "0002_first.sql").write_text("CREATE TABLE a (id INTEGER PRIMARY KEY);")
    conn = connect(tmp_path / "scraper.db")
    assert migrate(conn, mig) == [2, 10]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 10


def test_duplicate_record_for_same_source_and_hash_is_rejected(db: sqlite3.Connection) -> None:
    db.execute("INSERT INTO sources (name, topic, recipe_path) VALUES ('s', 't', 'recipes/s.yaml')")
    row = ("1", "t", "https://example.org/a", "2026-12-08T00:00:00Z", "abc", "{}")
    sql = (
        "INSERT INTO records (source_id, topic, source_url, fetched_at, content_hash, fields)"
        " VALUES (?, ?, ?, ?, ?, ?)"
    )
    db.execute(sql, row)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(sql, row)


def test_job_for_unknown_source_is_rejected(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO jobs (source_id, run_after) VALUES (999, '2026-12-08T00:00:00Z')")


def test_worker_table_holds_at_most_one_row(db: sqlite3.Connection) -> None:
    sql = "INSERT INTO worker (id, pid, started_at, heartbeat_at) VALUES (?, 1, 't', 't')"
    db.execute(sql, (1,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(sql, (2,))


def test_shift_moves_a_timestamp_by_seconds() -> None:
    assert shift("2026-12-08T23:59:30Z", 45) == "2026-12-09T00:00:15Z"
    assert shift("2026-12-08T00:00:00Z", -600) == "2026-12-07T23:50:00Z"
