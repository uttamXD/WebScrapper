"""M10: VACUUM INTO backup of a live WAL database, restored and checked."""

import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from webscrapper import backup
from webscrapper.db import connect, migrate

WHEN = datetime(2026, 12, 9, 8, 30, 0, tzinfo=UTC)


@pytest.fixture
def live(tmp_path: Path) -> sqlite3.Connection:
    """A database with a write still in its WAL file, held open as the worker would."""
    (tmp_path / "data").mkdir()
    conn = connect(tmp_path / "data" / "scraper.db")
    migrate(conn)
    conn.execute("PRAGMA wal_autocheckpoint = 0")  # keep the rows in the WAL, not the main file
    conn.execute(
        "INSERT INTO sources (name, topic, recipe_path) VALUES ('s', 't', 'recipes/s.yaml')"
    )
    return conn


def test_backup_of_a_live_database_restores_with_its_latest_rows(
    live: sqlite3.Connection, tmp_path: Path
) -> None:
    db = tmp_path / "data" / "scraper.db"
    assert (tmp_path / "data" / "scraper.db-wal").stat().st_size > 0
    target = backup.backup(db, tmp_path / "data" / "backups", now=WHEN)
    assert target == tmp_path / "data" / "backups" / "scraper-20261209-083000.db"

    restored = tmp_path / "restore" / "scraper.db"
    restored.parent.mkdir()
    shutil.copy(target, restored)
    assert backup.integrity(restored) == "ok"
    check = connect(restored)
    assert check.execute("SELECT name FROM sources").fetchall() == [("s",)]
    assert (
        check.execute("PRAGMA user_version").fetchone()
        == live.execute("PRAGMA user_version").fetchone()
    )


def test_backup_refuses_to_overwrite_and_needs_a_database(
    live: sqlite3.Connection, tmp_path: Path
) -> None:
    db = tmp_path / "data" / "scraper.db"
    backup.backup(db, tmp_path / "b", now=WHEN)
    with pytest.raises(backup.BackupError, match="already exists"):
        backup.backup(db, tmp_path / "b", now=WHEN)
    with pytest.raises(backup.BackupError, match="no database"):
        backup.backup(tmp_path / "missing.db", tmp_path / "b")


def test_integrity_reports_a_damaged_file(tmp_path: Path, live: sqlite3.Connection) -> None:
    target = backup.backup(tmp_path / "data" / "scraper.db", tmp_path / "b", now=WHEN)
    data = bytearray(target.read_bytes())
    page_size = int.from_bytes(data[16:18], "big")
    data[page_size + 8 : page_size * 2] = b"\xff" * (page_size - 8)  # scramble page 2
    target.write_bytes(bytes(data))
    assert backup.integrity(target) != "ok"


def test_command_line(
    live: sqlite3.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert backup.main(["--data-dir", str(tmp_path / "data")]) == 0
    assert "integrity ok" in capsys.readouterr().err
    assert len(list((tmp_path / "data" / "backups").glob("scraper-*.db"))) == 1
    assert backup.main(["--data-dir", str(tmp_path / "nothing")]) == 1
    assert "no database" in capsys.readouterr().err
