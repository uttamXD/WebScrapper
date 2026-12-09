"""M9b: follow each item's own page, a per-recipe page limit, and fields that keep every match."""

import csv
import json
import sqlite3
from pathlib import Path

import pytest

from webscrapper.dashboard.queries import recent_records
from webscrapper.db import connect, migrate
from webscrapper.extract import (
    DEFAULT_MAX_PAGES,
    MAX_PAGES_CEILING,
    Page,
    Record,
    detail_links,
    extract_items,
    extract_records,
    fetch_pages,
)
from webscrapper.pipeline import reextract, run_recipe
from webscrapper.recipe import Recipe, RecipeError, Selector, load_recipe
from webscrapper.storage import read_snapshots, save_snapshot
from webscrapper.validate import DEFAULTS, fill_rate, validate

FIXTURES = Path(__file__).parent / "fixtures" / "wikivoyage-nepal-treks"
RECIPE_PATH = Path(__file__).parent.parent / "recipes" / "wikivoyage-nepal-treks.yaml"
WIKI = "https://en.wikivoyage.org/wiki/"
LIST_URL = WIKI + "Trekking_in_Nepal"
SAVED_TREKS = ["Annapurna_Circuit", "Langtang_Valley_Trek", "Everest_Base_Camp_Trek"]


def fixture(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def clock() -> str:
    return "2026-12-09T08:00:00Z"


@pytest.fixture
def treks() -> Recipe:
    return load_recipe(RECIPE_PATH)


@pytest.fixture
def saved_treks(treks: Recipe) -> Recipe:
    """The real recipe, narrowed to the three treks whose pages are saved as fixtures."""
    section = "section[aria-labelledby=Itineraries]"
    css = ", ".join(f'{section} a[href="{WIKI}{name}"]' for name in SAVED_TREKS)
    return treks.model_copy(update={"detail": Selector(css=css)})


@pytest.fixture
def db(tmp_path: Path) -> sqlite3.Connection:
    conn = connect(tmp_path / "scraper.db")
    migrate(conn)
    return conn


def fixture_fetch(fetched: list[str]):  # type: ignore[no-untyped-def]
    pages = {LIST_URL: fixture("Trekking_in_Nepal")} | {
        WIKI + name: fixture(name) for name in SAVED_TREKS
    }

    def fetch(url: str) -> str:
        fetched.append(url)
        return pages[url]

    return fetch


def recipe_from(tmp_path: Path, body: str) -> Recipe:
    text = "name: t\ntopic: t\nstart_urls: ['https://example.org/list/']\n" + body
    path = tmp_path / "t.yaml"
    path.write_text(text, encoding="utf-8")
    return load_recipe(path)


# --- recipe keys ---------------------------------------------------------------------------


def test_page_limit_defaults_to_5_and_has_a_ceiling(tmp_path: Path) -> None:
    fields = "item: { css: div }\nfields: { t: { css: h2 } }\n"
    assert DEFAULT_MAX_PAGES == 5
    assert recipe_from(tmp_path, fields).max_pages == DEFAULT_MAX_PAGES
    assert recipe_from(tmp_path, fields + f"max_pages: {MAX_PAGES_CEILING}\n").max_pages == 50
    for bad in (0, MAX_PAGES_CEILING + 1):
        with pytest.raises(RecipeError, match="max_pages"):
            recipe_from(tmp_path, fields + f"max_pages: {bad}\n")


def test_all_must_be_true_or_false(tmp_path: Path) -> None:
    with pytest.raises(RecipeError, match="all"):
        recipe_from(tmp_path, "item: { css: div }\nfields: { t: { css: h2, all: sometimes } }\n")


# --- detail links --------------------------------------------------------------------------


def test_real_list_page_gives_the_twelve_trek_links_in_order(treks: Recipe) -> None:
    assert treks.detail is not None
    links = detail_links(fixture("Trekking_in_Nepal"), LIST_URL, treks.detail)
    assert [link.removeprefix(WIKI) for link in links] == [
        "Annapurna_Circuit",
        "Annapurna_Sanctuary_trek",
        "Mardi_Himal_trek",
        "Nar_Phu_Valley_Trek",
        "Manaslu_Trek",
        "Nagarkot",
        "Indigenous_Peoples_Trail",
        "Langtang_Valley_Trek",
        "Khumbu",
        "Everest_Base_Camp_Trek",
        "Island_Peak_Trek",
        "Numbur_Cheese_Circuit",
    ]


def test_detail_links_are_absolute_and_unique() -> None:
    html = (
        "<a class=d href='/a'>1</a><a class=d href='b'>2</a>"
        "<a class=d href='/a'>again</a><a class=d>none</a>"
    )
    assert detail_links(html, "https://example.org/list/", Selector(css="a.d")) == [
        "https://example.org/a",
        "https://example.org/list/b",
    ]


# --- acceptance: a list page and its detail pages ------------------------------------------


def test_list_and_detail_pages_give_one_record_per_detail_page(saved_treks: Recipe) -> None:
    fetched: list[str] = []
    pages = fetch_pages(saved_treks, fixture_fetch(fetched), now=clock)
    assert fetched == [LIST_URL] + [WIKI + name for name in SAVED_TREKS]
    assert [p.kind for p in pages] == ["list", "detail", "detail", "detail"]

    records = extract_records(pages, saved_treks)
    assert [r.page_url for r in records] == [WIKI + name for name in SAVED_TREKS]
    names = [r.fields["name"] for r in records]
    assert names == ["Annapurna Circuit", "Langtang Valley Trek", "Everest Base Camp Trek"]

    annapurna, langtang, everest = (r.fields for r in records)
    assert isinstance(annapurna["summary"], str)
    assert annapurna["summary"].startswith("The Annapurna Circuit is a trekking route")
    # Text joins element boundaries with a space, so a link before punctuation gets one
    # (a known issue in STATUS.md, kept so existing records hash the same).
    assert everest["summary"] == (
        "Everest Base Camp Trek is a famous and moderately challenging trek in Khumbu , Nepal ."
    )
    stages = annapurna["stages"]
    assert isinstance(stages, list) and len(stages) == 18
    assert stages[:2] == ["Besisahar - Bahundanda", "Bahundanda - Chamche"]
    assert stages[-1] == "Ghorepani - Nayapul"
    assert everest["stages"] == [
        "Lukla airport to Monju",
        "Monju to Namche",
        "Namche to Khumjung (detour)",
        "Namche to Thame (detour)",
        "Namche to Tengboche",
        "Tengboche to Periche",
        "Periche to Lobuche",
        "Lobuche to Pokalde (detour)",
        "Lobuche to Dzongla (detour)",
        "Dzongla to Gokyo via Cho La (detour)",
        "Lobuche to Everest Base Camp",
    ]
    stops = langtang["stops"]
    assert isinstance(stops, list) and len(stops) == 20
    assert (stops[0], stops[-1]) == ("Shyaphru Besi", "Yala Peak")


def test_detail_run_through_the_pipeline_saves_and_exports_arrays(
    db: sqlite3.Connection, saved_treks: Recipe, tmp_path: Path
) -> None:
    fetched: list[str] = []
    result = run_recipe(db, saved_treks, RECIPE_PATH, tmp_path, fixture_fetch(fetched), clock)
    assert (result.pages, result.saved, result.validation.status) == (4, 3, "ok")
    assert result.validation.fill_rate == 1.0
    assert db.execute("SELECT pages_fetched FROM runs").fetchone() == (4,)

    jsonl = tmp_path / "exports" / "nepal-treks" / "wikivoyage-nepal-treks-2026-12-09.jsonl"
    rows = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines()]
    assert rows[1]["fields"]["stops"][:2] == ["Shyaphru Besi", "Domen"]
    with jsonl.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as f:
        csv_rows = list(csv.DictReader(f))
    assert csv_rows[2]["stages"].startswith("Lukla airport to Monju | Monju to Namche | ")
    assert csv_rows[2]["source_url"] == WIKI + "Everest_Base_Camp_Trek"


# --- page limit ----------------------------------------------------------------------------


def numbered_links(n: int) -> str:
    return "".join(f"<a class=d href='/item/{i}'>{i}</a>" for i in range(1, n + 1))


def test_page_limit_counts_list_and_detail_pages_and_logs_what_was_left(
    tmp_path: Path,
) -> None:
    recipe = recipe_from(
        tmp_path,
        "detail: { css: a.d }\nitem: { css: body }\nfields: { t: { css: h1 } }\nmax_pages: 4\n",
    )
    fetched: list[str] = []
    logged: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return numbered_links(10) if url.endswith("/list/") else f"<h1>{url}</h1>"

    pages = fetch_pages(recipe, fetch, now=clock, log=logged.append)
    assert fetched == ["https://example.org/list/"] + [
        f"https://example.org/item/{i}" for i in (1, 2, 3)
    ]
    assert len(pages) == 4
    assert logged == ["page limit 4 reached; 7 detail links not visited"]


def test_default_page_limit_is_5_for_detail_recipes(tmp_path: Path) -> None:
    recipe = recipe_from(
        tmp_path, "detail: { css: a.d }\nitem: { css: body }\nfields: { t: { css: h1 } }\n"
    )
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return numbered_links(10)

    fetch_pages(recipe, fetch, now=clock)
    assert len(fetched) == 5


def test_details_of_each_list_page_come_before_the_next_list_page(tmp_path: Path) -> None:
    recipe = recipe_from(
        tmp_path,
        "follow: { css: a.next }\ndetail: { css: a.d }\nitem: { css: body }\n"
        "fields: { t: { css: h1 } }\nmax_pages: 10\n",
    )
    site = {
        "https://example.org/list/": "<a class=d href='/x'>x</a><a class=next href='/p2'>n</a>",
        "https://example.org/p2": "<a class=d href='/y'>y</a><a class=d href='/x'>x again</a>",
        "https://example.org/x": "<h1>X</h1>",
        "https://example.org/y": "<h1>Y</h1>",
    }
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return site[url]

    pages = fetch_pages(recipe, fetch, now=clock)
    assert fetched == [
        "https://example.org/list/",
        "https://example.org/x",
        "https://example.org/p2",
        "https://example.org/y",
    ]
    records = extract_records(pages, recipe)
    assert [r.fields["t"] for r in records] == ["X", "Y"]  # list pages give no records


def test_detail_links_to_other_hosts_are_skipped_and_logged(tmp_path: Path) -> None:
    recipe = recipe_from(
        tmp_path, "detail: { css: a.d }\nitem: { css: body }\nfields: { t: { css: h1 } }\n"
    )
    fetched: list[str] = []
    logged: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return (
            "<a class=d href='https://elsewhere.example/a'>a</a><a class=d href='/b'>b</a>"
            if url.endswith("/list/")
            else "<h1>b</h1>"
        )

    fetch_pages(recipe, fetch, now=clock, log=logged.append)
    assert fetched == ["https://example.org/list/", "https://example.org/b"]
    assert logged == [
        "skipped https://elsewhere.example/a: not on a start URL's host (example.org)"
    ]


# --- list fields ---------------------------------------------------------------------------


def test_all_keeps_every_match_in_order_and_no_match_is_an_empty_list(tmp_path: Path) -> None:
    recipe = recipe_from(
        tmp_path,
        "item: { css: div.item }\nfields:\n"
        "  days: { css: li, all: true }\n"
        "  links: { css: a, get: href, all: true }\n"
        "  first: { css: li }\n",
    )
    html = (
        "<div class='item'><li> Day 1 </li><li></li><li>Day 2</li><a href='/x'>x</a><a>no</a></div>"
        "<div class='item'></div>"
    )
    assert extract_items(html, "https://example.org/list/", recipe) == [
        {"days": ["Day 1", "Day 2"], "links": ["https://example.org/x"], "first": "Day 1"},
        {"days": [], "links": [], "first": None},
    ]


def test_empty_list_counts_as_empty_for_fill_rate_and_require(tmp_path: Path) -> None:
    recipe = recipe_from(
        tmp_path,
        "item: { css: div }\nfields:\n  name: { css: h2 }\n  days: { css: li, all: true }\n"
        "require: [days]\n",
    )
    records = [
        Record("u", "t", {"name": "a", "days": ["d1"]}),
        Record("u", "t", {"name": "b", "days": []}),
    ]
    assert fill_rate(records, ["name", "days"]) == 0.75
    v = validate(records, recipe, DEFAULTS, pages=1)
    assert [r.fields["name"] for r in v.kept] == ["a"]
    assert v.status == "degraded"
    assert "days: 1" in v.reason


# --- snapshots keep the page kind ----------------------------------------------------------


def test_snapshots_keep_list_or_detail_and_old_ones_read_as_list(tmp_path: Path) -> None:
    save_snapshot(tmp_path, "s", Page("https://e.org/l", "<p>l</p>", clock(), "list"), 1, 1)
    save_snapshot(tmp_path, "s", Page("https://e.org/d", "<p>d</p>", clock(), "detail"), 1, 2)
    directory = tmp_path / "raw" / "s" / "2026-12-09"
    assert [p.kind for p in read_snapshots(directory)] == ["list", "detail"]

    for sidecar in directory.glob("*.json"):  # a snapshot saved before M9b has no kind
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        del meta["kind"]
        sidecar.write_text(json.dumps(meta), encoding="utf-8")
    assert [p.kind for p in read_snapshots(directory)] == ["list", "list"]


def test_reextract_of_a_detail_run_uses_only_the_detail_pages(
    db: sqlite3.Connection, saved_treks: Recipe, tmp_path: Path
) -> None:
    run_recipe(db, saved_treks, RECIPE_PATH, tmp_path, fixture_fetch([]), clock)
    snapshots = tmp_path / "raw" / "wikivoyage-nepal-treks" / "2026-12-09"
    result = reextract(db, saved_treks, RECIPE_PATH, tmp_path, snapshots, clock)
    assert len(result.records) == 3
    assert result.saved == 0  # same content as the first run


# --- dashboard preview ---------------------------------------------------------------------


def test_dashboard_preview_joins_list_values(db: sqlite3.Connection) -> None:
    db.execute("INSERT INTO sources (name, topic, recipe_path) VALUES ('s', 't', 'p')")
    db.execute(
        "INSERT INTO records (source_id, topic, source_url, fetched_at, content_hash, fields)"
        " VALUES (1, 't', 'u', '2026-12-09T08:00:00Z', 'h', ?)",
        (json.dumps({"name": "EBC", "days": ["Lukla", "Namche"], "none": []}),),
    )
    (row,) = recent_records(db)
    assert row.summary == "name: EBC; days: Lukla | Namche"
