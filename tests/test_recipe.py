from pathlib import Path

import pytest

from webscrapper.recipe import RecipeError, load_recipe, load_recipes

REPO = Path(__file__).parent.parent

VALID = """\
name: demo
topic: news
start_urls: ["https://example.org/"]
item: { css: "article" }
fields:
  title: { css: "h2", get: text }
  link:  { css: "h2 a", get: href }
require: [title]
"""


def write(tmp_path: Path, text: str, name: str = "demo.yaml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_minimal_recipe_gets_defaults(tmp_path: Path) -> None:
    r = load_recipe(write(tmp_path, VALID))
    assert r.name == "demo"
    assert r.start_urls == ["https://example.org/"]
    assert r.render == "static"
    assert r.follow is None
    assert r.schedule is None
    assert r.rate_limit.per_domain_rps == 0.5
    assert r.fields["link"].get == "href"


def test_shipped_books_recipe_loads() -> None:
    r = load_recipe(REPO / "tests" / "fixtures" / "books-toscrape" / "recipe.yaml")
    assert r.name == "books-toscrape"
    assert r.topic == "books"
    assert r.follow is not None and r.follow.css == "li.next a"
    assert r.require == ["title", "url", "price"]


def test_get_attr_takes_the_attribute_name(tmp_path: Path) -> None:
    r = load_recipe(write(tmp_path, VALID.replace("get: href", "get: attr, attr: data-lat")))
    assert (r.fields["link"].get, r.fields["link"].attr) == ("attr", "data-lat")


def test_get_defaults_to_text(tmp_path: Path) -> None:
    r = load_recipe(write(tmp_path, VALID.replace(", get: text", "")))
    assert r.fields["title"].get == "text"


@pytest.mark.parametrize(
    ("change", "expected_in_message"),
    [
        (lambda t: t.replace('item: { css: "article" }\n', ""), "item"),
        (lambda t: t.replace("get: href", "get: html"), "fields.link.get"),
        (lambda t: t.replace("require: [title]", "require: [title, author]"), "author"),
        (lambda t: t.replace('["https://example.org/"]', "[]"), "start_urls"),
        (lambda t: t.replace('["https://example.org/"]', '["ftp://example.org/"]'), "start_urls"),
        (lambda t: t.replace("name: demo", "name: Demo Recipe"), "name"),
        (lambda t: t + "rate_limit: { per_domain_rps: 0 }\n", "per_domain_rps"),
        (lambda t: t + "render: chrome\n", "render"),
        (lambda t: t + "folow: { css: a.next }\n", "folow"),
        (lambda t: t.replace("  link:", "  source_url:"), "reserved"),
        (lambda t: t + 'schedule: "every morning"\n', "schedule"),
        (lambda t: t + 'schedule: "0 25 * * *"\n', "schedule"),
        (lambda t: t.replace("get: href", "get: attr"), "fields.link: get: attr needs attr:"),
        (lambda t: t.replace("get: href", "get: href, attr: title"), "fields.link: attr: is"),
        (lambda t: t.replace("get: href", "get: attr, attr: ''"), "fields.link.attr"),
    ],
    ids=[
        "missing-item",
        "bad-get",
        "require-unknown-field",
        "no-start-urls",
        "non-http-url",
        "bad-name",
        "zero-rate",
        "bad-render",
        "typo-key",
        "reserved-field-name",
        "schedule-not-cron",
        "schedule-bad-hour",
        "attr-missing-name",
        "attr-without-get-attr",
        "attr-empty-name",
    ],
)
def test_invalid_recipe_names_the_problem_and_the_file(
    tmp_path: Path, change: object, expected_in_message: str
) -> None:
    assert callable(change)
    path = write(tmp_path, change(VALID))
    with pytest.raises(RecipeError) as err:
        load_recipe(path)
    message = str(err.value)
    assert "demo.yaml" in message
    assert expected_in_message in message


def test_yaml_syntax_error_is_readable(tmp_path: Path) -> None:
    path = write(tmp_path, "name: demo\nfields: { title: [unclosed\n")
    with pytest.raises(RecipeError, match=r"demo\.yaml.*not valid YAML"):
        load_recipe(path)


def test_top_level_must_be_a_mapping(tmp_path: Path) -> None:
    path = write(tmp_path, "- just\n- a list\n")
    with pytest.raises(RecipeError, match=r"demo\.yaml.*mapping"):
        load_recipe(path)


def test_load_recipes_reads_every_yaml_file_sorted_by_name(tmp_path: Path) -> None:
    write(tmp_path, VALID.replace("name: demo", "name: zeta"), "z.yaml")
    write(tmp_path, VALID.replace("name: demo", "name: alpha"), "a.yaml")
    (tmp_path / "notes.txt").write_text("ignored")
    loaded = load_recipes(tmp_path)
    assert [(path.name, r.name) for path, r in loaded] == [("a.yaml", "alpha"), ("z.yaml", "zeta")]


def test_load_recipes_rejects_duplicate_names(tmp_path: Path) -> None:
    write(tmp_path, VALID, "one.yaml")
    write(tmp_path, VALID, "two.yaml")
    with pytest.raises(RecipeError, match="duplicate recipe name 'demo'"):
        load_recipes(tmp_path)
