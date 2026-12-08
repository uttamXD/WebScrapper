from pathlib import Path

import pytest

from webscrapper.extract import MAX_PAGES, crawl, extract_items, next_page_url
from webscrapper.recipe import Recipe, load_recipe

REPO = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures" / "books-toscrape"
PAGE1_URL = "https://books.toscrape.com/index.html"
PAGE2_URL = "https://books.toscrape.com/catalogue/page-2.html"
PAGE3_URL = "https://books.toscrape.com/catalogue/page-3.html"


@pytest.fixture
def books() -> Recipe:
    return load_recipe(REPO / "recipes" / "books-toscrape.yaml")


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


def test_crawl_follows_next_links_and_tags_each_record_with_its_page(books: Recipe) -> None:
    pages = {PAGE1_URL: page("index.html"), PAGE2_URL: page("page-2.html")}
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return pages[url]

    records = crawl(books, fetch, max_pages=2, sleep=lambda _: None)
    assert fetched == [PAGE1_URL, PAGE2_URL]
    assert len(records) == 40
    assert records[0].page_url == PAGE1_URL
    assert records[-1].page_url == PAGE2_URL
    assert records[-1].fields["price"] == "£33.63"


def test_crawl_stops_at_the_page_cap(books: Recipe) -> None:
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        n = len(fetched)
        return f"<li class='next'><a href='/catalogue/page-{n + 1}.html'>next</a></li>"

    crawl(books, fetch, sleep=lambda _: None)
    assert len(fetched) == MAX_PAGES


def test_crawl_never_fetches_the_same_url_twice(books: Recipe) -> None:
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return "<li class='next'><a href='index.html'>next</a></li>"  # points back to itself

    crawl(books, fetch, sleep=lambda _: None)
    assert fetched == [PAGE1_URL]


def test_crawl_waits_between_requests_per_rate_limit(books: Recipe) -> None:
    pages = {PAGE1_URL: page("index.html"), PAGE2_URL: page("page-2.html")}
    waits: list[float] = []
    crawl(books, pages.__getitem__, max_pages=2, sleep=waits.append)
    assert waits == [2.0]  # 0.5 requests/second, one wait between two fetches


def test_crawl_without_follow_fetches_only_start_urls(tmp_path: Path) -> None:
    recipe = recipe_from(tmp_path, "  title: { css: h2 }\n")
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return "<div class='item'><h2>x</h2></div><li class='next'><a href='p2'>n</a></li>"

    records = crawl(recipe, fetch, sleep=lambda _: None)
    assert fetched == ["https://example.org/list/"]
    assert [r.fields for r in records] == [{"title": "x"}]
