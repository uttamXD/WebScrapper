"""Turn fetched HTML into records using a recipe's item and field selectors."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from webscrapper.db import utc_now
from webscrapper.recipe import FieldSpec, Recipe, Selector

# Hard cap on pages fetched per crawl, across all start URLs (T-005).
MAX_PAGES = 5


@dataclass
class Record:
    page_url: str
    fetched_at: str
    fields: dict[str, str | None]


def _text(node: Node) -> str:
    return " ".join(node.text(deep=True, separator=" ").split())


def _value(item: Node, spec: FieldSpec, page_url: str) -> str | None:
    node = item.css_first(spec.css)
    if node is None:
        return None
    if spec.get == "href":
        href = node.attributes.get("href")
        return urljoin(page_url, href.strip()) if href else None
    if spec.get == "datetime":
        raw = node.attributes.get("datetime") or _text(node)
        try:
            return datetime.fromisoformat(raw.strip()).isoformat()
        except ValueError:
            return None
    return _text(node) or None


def extract_items(html: str, page_url: str, recipe: Recipe) -> list[dict[str, str | None]]:
    tree = HTMLParser(html)
    return [
        {name: _value(item, spec, page_url) for name, spec in recipe.fields.items()}
        for item in tree.css(recipe.item.css)
    ]


def next_page_url(html: str, page_url: str, follow: Selector) -> str | None:
    node = HTMLParser(html).css_first(follow.css)
    href = node.attributes.get("href") if node is not None else None
    return urljoin(page_url, href.strip()) if href else None


@dataclass
class Page:
    url: str
    html: str
    fetched_at: str


def fetch_pages(
    recipe: Recipe,
    fetch: Callable[[str], str],
    max_pages: int = MAX_PAGES,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], str] = utc_now,
) -> list[Page]:
    """Fetch each start URL, follow next-page links, stop at max_pages in total.

    Never fetches a URL twice. Waits 1 / per_domain_rps seconds between requests;
    M4 replaces this with a per-domain token bucket.
    """
    interval = 1.0 / recipe.rate_limit.per_domain_rps
    pages: list[Page] = []
    seen: set[str] = set()
    for start in recipe.start_urls:
        url: str | None = start
        while url is not None and url not in seen and len(seen) < max_pages:
            if seen:
                sleep(interval)
            seen.add(url)
            html = fetch(url)
            pages.append(Page(url, html, now()))
            url = next_page_url(html, url, recipe.follow) if recipe.follow else None
    return pages


def extract_records(pages: list[Page], recipe: Recipe) -> list[Record]:
    return [
        Record(page.url, page.fetched_at, fields)
        for page in pages
        for fields in extract_items(page.html, page.url, recipe)
    ]
