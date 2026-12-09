import sqlite3
from pathlib import Path

import pytest

from webscrapper.db import connect, migrate
from webscrapper.fetch import BlockedError
from webscrapper.pipeline import reextract, run_recipe
from webscrapper.recipe import Recipe, load_recipe
from webscrapper.validate import Thresholds

REPO = Path(__file__).parent.parent
RECIPE_PATH = REPO / "tests" / "fixtures" / "books-toscrape" / "recipe.yaml"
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
    first = run_recipe(db, books, RECIPE_PATH, tmp_path, fake_fetch, now=clock)
    second = run_recipe(db, books, RECIPE_PATH, tmp_path, fake_fetch, now=clock)
    assert (first.pages, len(first.records), first.saved) == (3, 40, 40)
    assert (second.pages, len(second.records), second.saved) == (3, 40, 0)
    assert count(db, "records") == 40
    # records_kept (M8): the second run kept 40 records, all duplicates, so it saved none.
    assert db.execute(
        "SELECT pages_fetched, records_saved, records_kept, status FROM runs ORDER BY id"
    ).fetchall() == [(3, 40, 40, "ok"), (3, 0, 40, "ok")]
    assert db.execute("SELECT DISTINCT status FROM jobs").fetchall() == [("done",)]


def test_run_saves_raw_snapshots_and_exports(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    result = run_recipe(db, books, RECIPE_PATH, tmp_path, fake_fetch, now=clock)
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
    original = run_recipe(db, books, RECIPE_PATH, tmp_path, fake_fetch, now=clock)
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
    first = run_recipe(db, broken, RECIPE_PATH, tmp_path, fake_fetch, now=clock)
    assert first.saved == 0  # every title is None, and title is required (D-018)
    assert first.validation.status == "degraded"
    snapshots = tmp_path / "raw" / "books-toscrape" / "2026-12-08"
    fixed = reextract(db, books, RECIPE_PATH, tmp_path, snapshots, now=clock)
    assert fixed.saved == 40
    assert fixed.validation.status == "ok"


def test_healthy_run_is_ok_with_its_fill_rate_stored(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    result = run_recipe(db, books, RECIPE_PATH, tmp_path, fake_fetch, now=clock)
    assert result.validation.status == "ok"
    assert db.execute("SELECT status, fill_rate FROM runs").fetchone() == ("ok", 1.0)


def test_redesigned_page_gives_a_degraded_run_that_saves_nothing(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    redesign = (FIXTURES / "redesign.html").read_text(encoding="utf-8")

    def fetch(url: str) -> str:
        return redesign if url == books.start_urls[0] else "<html></html>"

    result = run_recipe(db, books, RECIPE_PATH, tmp_path, fetch, now=clock)
    assert result.validation.status == "degraded"
    assert "dropped for missing a required field (price: 20)" in result.validation.reason
    assert db.execute("SELECT status, fill_rate, records_saved FROM runs").fetchone() == (
        "degraded",
        0.75,
        0,
    )
    assert db.execute("SELECT status FROM jobs").fetchone() == ("done",)
    assert count(db, "records") == 0
    assert not (tmp_path / "exports").exists()
    # The page is still snapshotted, so a fixed recipe can re-extract it later.
    assert len(list((tmp_path / "raw" / "books-toscrape" / "2026-12-08").glob("*.html"))) == 2


def test_per_source_override_relaxes_the_global_threshold(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    relaxed = Recipe.model_validate(
        {**books.model_dump(exclude={"validation"}), "validate": {"min_records": 0}}
    )
    result = run_recipe(
        db,
        relaxed,
        RECIPE_PATH,
        tmp_path,
        lambda url: "<html></html>",
        now=clock,
        thresholds=Thresholds(min_records=5),
    )
    assert result.validation.status == "ok"
    strict = run_recipe(
        db,
        books,
        RECIPE_PATH,
        tmp_path,
        lambda url: "<html></html>",
        now=clock,
        thresholds=Thresholds(min_records=5),
    )
    assert strict.validation.status == "degraded"
    assert strict.validation.reason.startswith("no records")


def test_blocked_run_is_failed_with_reason_and_saves_nothing(
    db: sqlite3.Connection, books: Recipe, tmp_path: Path
) -> None:
    def blocked(url: str) -> str:
        raise BlockedError(f"{url} answered HTTP 403; stopping")

    with pytest.raises(BlockedError):
        run_recipe(db, books, RECIPE_PATH, tmp_path, blocked, now=clock)
    assert db.execute("SELECT status FROM runs").fetchall() == [("failed",)]
    (status, error) = db.execute("SELECT status, last_error FROM jobs").fetchone()
    assert status == "failed" and "HTTP 403" in error
    assert count(db, "records") == 0
    assert not (tmp_path / "exports").exists()
