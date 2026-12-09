"""Back up the database safely while the worker may be writing (M10).

Usage:
    uv run python -m webscrapper.backup [--data-dir data] [--to data/backups]

SQLite's `VACUUM INTO` writes a consistent, compacted copy from one read transaction, so it
is safe on a live WAL database, unlike copying the file. The copy is then opened and checked
with `PRAGMA integrity_check`. To restore: stop `webscrapper.start`, copy the backup over
`data/scraper.db`, and delete `data/scraper.db-wal` and `data/scraper.db-shm` if present.
"""

import argparse
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path


class BackupError(Exception):
    pass


def integrity(path: Path) -> str:
    """PRAGMA integrity_check of a database file, opened read-only: 'ok' when sound.

    A file too damaged to check gives SQLite's error message instead.
    """
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            rows = conn.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as e:
        return str(e)
    return "; ".join(r[0] for r in rows)


def backup(db_path: Path, to_dir: Path, now: datetime | None = None) -> Path:
    """Write a checked copy of db_path into to_dir; return the new file's path."""
    if not db_path.is_file():
        raise BackupError(f"no database at {db_path}")
    to_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    target = to_dir / f"scraper-{stamp}.db"
    if target.exists():
        raise BackupError(f"{target} already exists")
    with closing(sqlite3.connect(db_path, timeout=10.0)) as conn:
        conn.execute("VACUUM INTO ?", (str(target),))
    result = integrity(target)
    if result != "ok":
        raise BackupError(f"the backup {target} failed its integrity check: {result}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="webscrapper.backup", description="Back up data/scraper.db and check the copy."
    )
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="folder of scraper.db")
    parser.add_argument("--to", type=Path, help="backup folder (default <data-dir>/backups)")
    args = parser.parse_args(argv)
    try:
        target = backup(args.data_dir / "scraper.db", args.to or args.data_dir / "backups")
    except (BackupError, sqlite3.Error) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    size = target.stat().st_size / 1024 / 1024
    print(f"backup written and checked (integrity ok): {target} ({size:.1f} MB)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
