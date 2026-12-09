from pathlib import Path

import pytest

from webscrapper.extract import Page, Record, extract_records
from webscrapper.recipe import Recipe, RecipeError, load_recipe
from webscrapper.validate import Thresholds, fill_rate, global_thresholds, thresholds_for, validate

REPO = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures" / "books-toscrape"
INDEX = "https://books.toscrape.com/index.html"


@pytest.fixture
def books() -> Recipe:
    return load_recipe(REPO / "tests" / "fixtures" / "books-toscrape" / "recipe.yaml")


def page(name: str) -> Page:
    html = (FIXTURES / name).read_text(encoding="utf-8")
    return Page(INDEX, html, "2026-12-08T09:30:00Z")


def rec(**fields: str | None) -> Record:
    return Record(INDEX, "2026-12-08T09:30:00Z", dict(fields))


# --- fill rate (T-018) ---


def test_fill_rate_is_filled_cells_over_records_times_recipe_fields() -> None:
    records = [rec(a="x", b=None), rec(a="y", b="z")]
    assert fill_rate(records, ["a", "b"]) == 0.75


def test_fill_rate_counts_empty_strings_and_absent_fields_as_empty() -> None:
    records = [rec(a="", b="z"), rec(b="z")]
    assert fill_rate(records, ["a", "b"]) == 0.5


def test_fill_rate_of_zero_records_is_none() -> None:
    assert fill_rate([], ["a", "b"]) is None


# --- run verdicts ---


def test_healthy_fixture_is_ok(books: Recipe) -> None:
    records = extract_records([page("index.html")], books)
    v = validate(records, books, Thresholds(), pages=1)
    assert v.status == "ok"
    assert v.fill_rate == 1.0
    assert v.kept == records
    assert v.dropped == 0
    assert v.reasons == []


def test_redesign_fixture_is_degraded_and_drops_records_missing_a_required_field(
    books: Recipe,
) -> None:
    records = extract_records([page("redesign.html")], books)
    assert len(records) == 20
    v = validate(records, books, Thresholds(), pages=1)
    assert v.status == "degraded"
    assert v.kept == []
    assert v.dropped == 20
    assert v.fill_rate == 0.75
    assert v.reason == (
        "20 of 20 records dropped for missing a required field (price: 20);"
        " fill rate 75% is under the minimum 80% (empty: price 20 of 20);"
        " only 0 records kept, minimum 1"
    )


def test_zero_records_is_degraded_with_the_item_selector_named(books: Recipe) -> None:
    v = validate([], books, Thresholds(), pages=3)
    assert v.status == "degraded"
    assert v.fill_rate is None
    assert v.reason == "no records: item selector 'article.product_pod' matched nothing on 3 pages"


def test_broken_optional_field_is_degraded_by_fill_rate_but_records_are_kept(
    books: Recipe,
) -> None:
    broken = books.model_copy(
        update={
            "fields": {
                **books.fields,
                "availability": books.fields["availability"].model_copy(update={"css": "p.x"}),
            }
        }
    )
    records = extract_records([page("index.html")], broken)
    v = validate(records, broken, Thresholds(), pages=1)
    assert v.status == "degraded"
    assert len(v.kept) == 20
    assert v.reason == "fill rate 75% is under the minimum 80% (empty: availability 20 of 20)"


def test_fewer_records_than_the_minimum_is_degraded(books: Recipe) -> None:
    records = extract_records([page("index.html")], books)
    v = validate(records, books, Thresholds(min_records=21), pages=1)
    assert v.status == "degraded"
    assert v.reason == "only 20 records kept, minimum 21"


def test_fill_rate_exactly_at_the_minimum_is_ok() -> None:
    recipe = Recipe.model_validate(
        {
            "name": "t",
            "topic": "t",
            "start_urls": [INDEX],
            "item": {"css": "li"},
            "fields": {"a": {"css": "a"}, "b": {"css": "b"}},
        }
    )
    v = validate([rec(a="x", b=None)], recipe, Thresholds(min_fill_rate=0.5), pages=1)
    assert v.status == "ok"


# --- thresholds: global from the environment, per-source override in the recipe ---


def test_global_thresholds_default_when_unset() -> None:
    assert global_thresholds({}) == Thresholds(min_fill_rate=0.8, min_records=1)


def test_global_thresholds_read_the_environment() -> None:
    env = {"WEBSCRAPPER_MIN_FILL_RATE": "0.6", "WEBSCRAPPER_MIN_RECORDS": "10"}
    assert global_thresholds(env) == Thresholds(min_fill_rate=0.6, min_records=10)


def test_blank_environment_values_mean_the_default() -> None:
    env = {"WEBSCRAPPER_MIN_FILL_RATE": "", "WEBSCRAPPER_MIN_RECORDS": " "}
    assert global_thresholds(env) == Thresholds()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WEBSCRAPPER_MIN_FILL_RATE", "80%"),
        ("WEBSCRAPPER_MIN_FILL_RATE", "1.5"),
        ("WEBSCRAPPER_MIN_FILL_RATE", "-0.1"),
        ("WEBSCRAPPER_MIN_RECORDS", "1.5"),
        ("WEBSCRAPPER_MIN_RECORDS", "-1"),
    ],
)
def test_bad_global_threshold_is_a_readable_error(name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        global_thresholds({name: value})


def test_recipe_validate_block_overrides_the_global_values(tmp_path: Path) -> None:
    path = tmp_path / "r.yaml"
    path.write_text(
        "name: r\ntopic: t\nstart_urls: ['https://example.org/']\n"
        "item: { css: li }\nfields: { a: { css: a } }\n"
        "validate: { min_fill_rate: 0.5 }\n",
        encoding="utf-8",
    )
    recipe = load_recipe(path)
    base = Thresholds(min_fill_rate=0.8, min_records=5)
    assert thresholds_for(recipe, base) == Thresholds(min_fill_rate=0.5, min_records=5)


def test_recipe_without_validate_block_uses_the_global_values(books: Recipe) -> None:
    base = Thresholds(min_fill_rate=0.9, min_records=3)
    assert thresholds_for(books, base) == base


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ("{ min_fill_rate: 1.2 }", "validate.min_fill_rate"),
        ("{ min_records: -1 }", "validate.min_records"),
        ("{ min_fill: 0.5 }", "validate.min_fill"),
    ],
)
def test_invalid_validate_block_is_a_readable_recipe_error(
    tmp_path: Path, block: str, message: str
) -> None:
    path = tmp_path / "r.yaml"
    path.write_text(
        "name: r\ntopic: t\nstart_urls: ['https://example.org/']\n"
        f"item: {{ css: li }}\nfields: {{ a: {{ css: a }} }}\nvalidate: {block}\n",
        encoding="utf-8",
    )
    with pytest.raises(RecipeError, match=message):
        load_recipe(path)
