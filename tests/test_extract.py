from pathlib import Path

import pytest

from webscrapper.extract import (
    DEFAULT_MAX_PAGES,
    Page,
    extract_items,
    extract_records,
    fetch_pages,
    next_page_url,
)
from webscrapper.recipe import Recipe, load_recipe

REPO = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures" / "books-toscrape"
PAGE1_URL = "https://books.toscrape.com/index.html"
PAGE2_URL = "https://books.toscrape.com/catalogue/page-2.html"
PAGE3_URL = "https://books.toscrape.com/catalogue/page-3.html"


@pytest.fixture
def books() -> Recipe:
    return load_recipe(REPO / "tests" / "fixtures" / "books-toscrape" / "recipe.yaml")


def page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_page1_yields_20_books_with_expected_first_record(books: Recipe) -> None:
    items = extract_items(page("index.html"), PAGE1_URL, books)
    assert len(items) == 20
    assert items[0] == {
        "title": "A Light in the ...",
        "url": "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html",
        "price": "£51.77",
        "availability": "In stock",
    }


def test_page2_resolves_links_relative_to_catalogue_and_decodes_entities(books: Recipe) -> None:
    items = extract_items(page("page-2.html"), PAGE2_URL, books)
    assert len(items) == 20
    assert items[-1] == {
        "title": "You can't bury them ...",
        "url": "https://books.toscrape.com/catalogue/you-cant-bury-them-all-poems_961/index.html",
        "price": "£33.63",
        "availability": "In stock",
    }


def test_next_page_link_is_absolute(books: Recipe) -> None:
    assert books.follow is not None
    assert next_page_url(page("index.html"), PAGE1_URL, books.follow) == PAGE2_URL
    assert next_page_url(page("page-2.html"), PAGE2_URL, books.follow) == PAGE3_URL


def test_no_next_link_returns_none(books: Recipe) -> None:
    assert books.follow is not None
    assert next_page_url("<html><body></body></html>", PAGE1_URL, books.follow) is None


def recipe_from(tmp_path: Path, fields_yaml: str, follow: str = "") -> Recipe:
    text = (
        "name: t\ntopic: t\nstart_urls: ['https://example.org/list/']\n"
        f"item: {{ css: 'div.item' }}\n{follow}fields:\n{fields_yaml}"
    )
    path = tmp_path / "t.yaml"
    path.write_text(text, encoding="utf-8")
    return load_recipe(path)


def test_missing_element_gives_none_and_whitespace_is_collapsed(tmp_path: Path) -> None:
    recipe = recipe_from(
        tmp_path,
        "  title: { css: h2 }\n  author: { css: .author }\n",
    )
    html = "<div class='item'><h2>  Big\n   <b>news</b>  </h2></div>"
    assert extract_items(html, "https://example.org/list/", recipe) == [
        {"title": "Big news", "author": None}
    ]


@pytest.mark.parametrize(
    ("time_html", "expected"),
    [
        ('<time datetime="2026-12-08T09:30:00Z">8 Dec</time>', "2026-12-08T09:30:00+00:00"),
        ("<time>2026-12-08</time>", "2026-12-08T00:00:00"),
        ("<time>yesterday</time>", None),
        ("<span>no time element</span>", None),
    ],
)
def test_datetime_prefers_attribute_and_normalizes_to_iso(
    tmp_path: Path, time_html: str, expected: str | None
) -> None:
    recipe = recipe_from(tmp_path, "  published: { css: time, get: datetime }\n")
    html = f"<div class='item'>{time_html}</div>"
    assert extract_items(html, "https://example.org/list/", recipe) == [{"published": expected}]


def test_href_missing_attribute_gives_none(tmp_path: Path) -> None:
    recipe = recipe_from(tmp_path, "  link: { css: a, get: href }\n")
    html = "<div class='item'><a>no href</a></div>"
    assert extract_items(html, "https://example.org/list/", recipe) == [{"link": None}]


def fixed_now() -> str:
    return "2026-12-08T09:30:00Z"


def test_fetch_pages_follows_next_links_and_stamps_fetch_time(books: Recipe) -> None:
    pages = {PAGE1_URL: page("index.html"), PAGE2_URL: page("page-2.html")}
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return pages[url]

    result = fetch_pages(books, fetch, max_pages=2, now=fixed_now)
    assert fetched == [PAGE1_URL, PAGE2_URL]
    assert [p.url for p in result] == [PAGE1_URL, PAGE2_URL]
    assert result[1].html == pages[PAGE2_URL]
    assert all(p.fetched_at == "2026-12-08T09:30:00Z" for p in result)


def test_fetch_pages_stops_at_the_page_cap(books: Recipe) -> None:
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        n = len(fetched)
        return f"<li class='next'><a href='/catalogue/page-{n + 1}.html'>next</a></li>"

    fetch_pages(books, fetch)
    assert len(fetched) == DEFAULT_MAX_PAGES


def test_fetch_pages_never_fetches_the_same_url_twice(books: Recipe) -> None:
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return "<li class='next'><a href='index.html'>next</a></li>"  # points back to itself

    fetch_pages(books, fetch)
    assert fetched == [PAGE1_URL]


def test_fetch_pages_without_follow_fetches_only_start_urls(tmp_path: Path) -> None:
    recipe = recipe_from(tmp_path, "  title: { css: h2 }\n")
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return "<div class='item'><h2>x</h2></div><li class='next'><a href='p2'>n</a></li>"

    fetch_pages(recipe, fetch)
    assert fetched == ["https://example.org/list/"]


def test_extract_records_tags_each_record_with_its_page_and_fetch_time(books: Recipe) -> None:
    pages = [
        Page(PAGE1_URL, page("index.html"), "2026-12-08T09:30:00Z"),
        Page(PAGE2_URL, page("page-2.html"), "2026-12-08T09:30:02Z"),
    ]
    records = extract_records(pages, books)
    assert len(records) == 40
    assert (records[0].page_url, records[0].fetched_at) == (PAGE1_URL, "2026-12-08T09:30:00Z")
    assert (records[-1].page_url, records[-1].fetched_at) == (PAGE2_URL, "2026-12-08T09:30:02Z")
    assert records[-1].fields["price"] == "£33.63"


# B1: get: attr reads any attribute.

WIKIVOYAGE = Path(__file__).parent / "fixtures" / "wikivoyage-nepal-treks"


def attr_recipe(fields: dict[str, dict[str, object]], item: str = "body") -> Recipe:
    return Recipe.model_validate(
        {
            "name": "attr-demo",
            "topic": "demo",
            "start_urls": ["https://example.org/"],
            "item": {"css": item},
            "fields": fields,
        }
    )


def test_get_attr_reads_full_titles_that_the_link_text_truncates() -> None:
    recipe = attr_recipe(
        {"title": {"css": "h3 a", "get": "attr", "attr": "title"}}, item="article.product_pod"
    )
    items = extract_items(page("index.html"), PAGE1_URL, recipe)
    assert len(items) == 20
    assert items[0] == {"title": "A Light in the Attic"}
    assert all(isinstance(i["title"], str) and not i["title"].endswith("...") for i in items)


def test_get_attr_with_all_reads_every_map_position_on_a_trek_page() -> None:
    maplink = "a.mw-kartographer-maplink"
    recipe = attr_recipe(
        {
            "lat": {"css": maplink, "get": "attr", "attr": "data-lat", "all": True},
            "lon": {"css": maplink, "get": "attr", "attr": "data-lon", "all": True},
        }
    )
    html = (WIKIVOYAGE / "Annapurna_Circuit.html").read_text(encoding="utf-8")
    [item] = extract_items(html, "https://en.wikivoyage.org/wiki/Annapurna_Circuit", recipe)
    assert isinstance(item["lat"], list) and isinstance(item["lon"], list)
    assert len(item["lat"]) == len(item["lon"]) == 22
    assert (item["lat"][0], item["lon"][0]) == ("28.231111", "84.3775")


def test_get_attr_missing_or_blank_attribute_is_empty() -> None:
    html = "<div><a>none</a><a title='  '>blank</a><a title=' Kept '>ok</a></div>"
    one = attr_recipe({"t": {"css": "a", "get": "attr", "attr": "title"}}, item="div")
    every = attr_recipe({"t": {"css": "a", "get": "attr", "attr": "title", "all": True}}, "div")
    assert extract_items(html, "https://example.org/", one) == [{"t": None}]
    assert extract_items(html, "https://example.org/", every) == [{"t": ["Kept"]}]
    trimmed = attr_recipe({"t": {"css": "a[title*=K]", "get": "attr", "attr": "title"}}, "div")
    assert extract_items(html, "https://example.org/", trimmed) == [{"t": "Kept"}]


def test_get_attr_does_not_resolve_urls() -> None:
    recipe = attr_recipe({"h": {"css": "a", "get": "attr", "attr": "href"}}, item="div")
    items = extract_items("<div><a href='p2'>n</a></div>", "https://example.org/list/", recipe)
    assert items == [{"h": "p2"}]
