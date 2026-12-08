import sqlite3
from pathlib import Path

import pytest

from webscrapper.db import connect, migrate
from webscrapper.fetch import BlockedError
from webscrapper.pipeline import reextract, run_recipe
from webscrapper.recipe import Recipe, load_recipe

REPO = Path(__file__).parent.parent
RECIPE_PATH = REPO / "recipes" / "books-toscrape.yaml"
FIXTURES = Path(__file__).parent / "fixtures" / "books-toscrape"
PAGES = {
    "https://books.toscrape.com/index.html": (FIXTURES / "index.html").read_text(encoding="utf-8"),
    "https://books.toscrape.com/catalogue/page-2.html": (FIXTURES / "page-2.html").read_text(
        encoding="utf-8"
    ),
}


def fake_fetch(url: str) -> str:
    return PAGES.get(url, "<html><body>no more books</body></html>")


def clock() -> str:
    return "2026-12-08T09:30:00Z"


@pytest.fixture
def books() -> Recipe:
    return load_recipe(RECIPE_PATH)


@pytest.fixture
def db(tmp_path: Path) -> sqlite3.Connection:
    conn = connect(tmp_path / "scraper.db")
    migrate(conn)
    return conn


def count(conn: sqlite3.Connection, table: str) -> int:
    n: int = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return n


def test_second_run_of_the_same_source_adds_no_rows(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    first = run_recipe(
        db, books, RECIPE_PATH, tmp_path, fake_fetch, sleep=lambda _: None, now=clock
    )
    second = run_recipe(
        db, books, RECIPE_PATH, tmp_path, fake_fetch, sleep=lambda _: None, now=clock
    )
    assert (first.pages, len(first.records), first.saved) == (3, 40, 40)
    assert (second.pages, len(second.records), second.saved) == (3, 40, 0)
    assert count(db, "records") == 40
    assert db.execute(
        "SELECT pages_fetched, records_saved, status FROM runs ORDER BY id"
    ).fetchall() == [(3, 40, "ok"), (3, 0, "ok")]
    assert db.execute("SELECT DISTINCT status FROM jobs").fetchall() == [("done",)]


def test_run_saves_raw_snapshots_and_exports(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    result = run_recipe(
        db, books, RECIPE_PATH, tmp_path, fake_fetch, sleep=lambda _: None, now=clock
    )
    raw = tmp_path / "raw" / "books-toscrape" / "2026-12-08"
    assert len(list(raw.glob("*.html"))) == 3
    assert len(list(raw.glob("*.json"))) == 3
    assert result.exports == [
        tmp_path / "exports" / "books" / "books-toscrape-2026-12-08.jsonl",
        tmp_path / "exports" / "books" / "books-toscrape-2026-12-08.csv",
    ]
    assert len(result.exports[0].read_text(encoding="utf-8").splitlines()) == 40
    assert len(result.exports[1].read_text(encoding="utf-8-sig").splitlines()) == 41


def test_reextract_from_snapshots_gives_the_same_records_without_fetching(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    original = run_recipe(
        db, books, RECIPE_PATH, tmp_path, fake_fetch, sleep=lambda _: None, now=clock
    )
    snapshots = tmp_path / "raw" / "books-toscrape" / "2026-12-08"

    again = reextract(db, books, RECIPE_PATH, tmp_path, snapshots, now=clock)

    assert again.records == original.records
    assert (again.pages, again.saved) == (3, 0)
    assert count(db, "records") == 40
    assert db.execute(
        "SELECT pages_fetched, status FROM runs ORDER BY id DESC LIMIT 1"
    ).fetchone() == (
        0,
        "ok",
    )


def test_reextract_with_fixed_recipe_saves_the_new_records(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    broken = books.model_copy(
        update={"fields": {"title": books.fields["title"].model_copy(update={"css": "h4 a"})}}
    )
    first = run_recipe(
        db, broken, RECIPE_PATH, tmp_path, fake_fetch, sleep=lambda _: None, now=clock
    )
    assert first.saved == 1  # every title is None, so all 40 items hash the same
    snapshots = tmp_path / "raw" / "books-toscrape" / "2026-12-08"
    fixed = reextract(db, books, RECIPE_PATH, tmp_path, snapshots, now=clock)
    assert fixed.saved == 40


def test_blocked_run_is_failed_with_reason_and_saves_nothing(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    def blocked(url: str) -> str:
        raise BlockedError(f"{url} answered HTTP 403; stopping")

    with pytest.raises(BlockedError):
        run_recipe(db, books, RECIPE_PATH, tmp_path, blocked, sleep=lambda _: None, now=clock)
    assert db.execute("SELECT status FROM runs").fetchall() == [("failed",)]
    (status, error) = db.execute("SELECT status, last_error FROM jobs").fetchone()
    assert status == "failed" and "HTTP 403" in error
    assert count(db, "records") == 0
    assert not (tmp_path / "exports").exists()
