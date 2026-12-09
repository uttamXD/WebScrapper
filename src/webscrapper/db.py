"""SQLite access: open connections in WAL mode and apply numbered SQL migrations (D-004)."""

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_NAME = re.compile(r"^(\d{4})_[\w-]+\.sql$")
_TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def utc_now() -> str:
    """Current time in the stored timestamp format (T-001), e.g. 2026-12-08T09:30:00Z."""
    return datetime.now(UTC).strftime(_TS_FORMAT)


def shift(ts: str, seconds: float) -> str:
    """A stored timestamp moved by a number of seconds (negative moves back)."""
    moved = datetime.strptime(ts, _TS_FORMAT) + timedelta(seconds=seconds)
    return moved.strftime(_TS_FORMAT)


@contextmanager
def transaction(conn: sqlite3.Connection, mode: str = "") -> Iterator[None]:
    """BEGIN [mode] ... COMMIT, or ROLLBACK if the block raises."""
    conn.execute(f"BEGIN {mode}".strip())
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def connect(path: Path | str) -> sqlite3.Connection:
    """Open the database in WAL mode with foreign keys on and a 10 s busy timeout.

    The connection is in autocommit mode (isolation_level=None): callers open
    transactions explicitly, e.g. ``BEGIN IMMEDIATE`` when claiming a job (T-002).
    """
    conn = sqlite3.connect(path, timeout=10.0, isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _pending(conn: sqlite3.Connection, migrations_dir: Path) -> list[tuple[int, Path]]:
    current: int = conn.execute("PRAGMA user_version").fetchone()[0]
    found = []
    for path in migrations_dir.glob("*.sql"):
        match = _MIGRATION_NAME.match(path.name)
        if match is None:
            raise ValueError(f"Migration file name must look like 0001_name.sql: {path.name}")
        found.append((int(match.group(1)), path))
    found.sort()
    numbers = [n for n, _ in found]
    if len(numbers) != len(set(numbers)):
        raise ValueError(f"Duplicate migration numbers in {migrations_dir}")
    return [(n, p) for n, p in found if n > current]


def latest_version(migrations_dir: Path | None = None) -> int:
    """The schema version a fully migrated database has (the highest migration number)."""
    numbers = [
        int(m.group(1))
        for p in (migrations_dir or MIGRATIONS_DIR).glob("*.sql")
        if (m := _MIGRATION_NAME.match(p.name))
    ]
    return max(numbers, default=0)


def migrate(conn: sqlite3.Connection, migrations_dir: Path | None = None) -> list[int]:
    """Apply migrations newer than ``PRAGMA user_version``, each in its own transaction.

    Returns the numbers applied. A failing migration is rolled back completely and
    the error is raised; earlier migrations stay applied. Migration files must not
    contain their own BEGIN or COMMIT.
    """
    applied = []
    for number, path in _pending(conn, migrations_dir or MIGRATIONS_DIR):
        script = path.read_text(encoding="utf-8")
        try:
            conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        applied.append(number)
    return applied
