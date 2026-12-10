"""Turn fetched HTML into records using a recipe's item and field selectors."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from webscrapper.db import utc_now
from webscrapper.recipe import DEFAULT_MAX_PAGES, MAX_PAGES_CEILING, FieldSpec, Recipe, Selector

__all__ = ["DEFAULT_MAX_PAGES", "MAX_PAGES_CEILING"]

# A field's value: text, or a list of texts for a field with `all: true` (T-027).
Value = str | list[str] | None


@dataclass
class Record:
    page_url: str
    fetched_at: str
    fields: dict[str, Value]


def _text(node: Node) -> str:
    return " ".join(node.text(deep=True, separator=" ").split())


def _node_value(node: Node, spec: FieldSpec, page_url: str) -> str | None:
    if spec.get == "href":
        href = node.attributes.get("href")
        return urljoin(page_url, href.strip()) if href else None
    if spec.get == "attr":
        assert spec.attr is not None  # the recipe model requires it with get: attr
        return (node.attributes.get(spec.attr) or "").strip() or None
    if spec.get == "datetime":
        raw = node.attributes.get("datetime") or _text(node)
        try:
            return datetime.fromisoformat(raw.strip()).isoformat()
        except ValueError:
            return None
    return _text(node) or None


def _value(item: Node, spec: FieldSpec, page_url: str) -> Value:
    if spec.all:
        values = (_node_value(node, spec, page_url) for node in item.css(spec.css))
        return [v for v in values if v is not None]
    node = item.css_first(spec.css)
    return None if node is None else _node_value(node, spec, page_url)


def extract_items(html: str, page_url: str, recipe: Recipe) -> list[dict[str, Value]]:
    tree = HTMLParser(html)
    return [
        {name: _value(item, spec, page_url) for name, spec in recipe.fields.items()}
        for item in tree.css(recipe.item.css)
    ]


def next_page_url(html: str, page_url: str, follow: Selector) -> str | None:
    node = HTMLParser(html).css_first(follow.css)
    href = node.attributes.get("href") if node is not None else None
    return urljoin(page_url, href.strip()) if href else None


def detail_links(html: str, page_url: str, detail: Selector) -> list[str]:
    """Absolute URLs of the links the selector matches, in page order, each once."""
    links: list[str] = []
    for node in HTMLParser(html).css(detail.css):
        href = node.attributes.get("href")
        if href and href.strip():
            url = urljoin(page_url, href.strip())
            if url not in links:
                links.append(url)
    return links


@dataclass
class Page:
    url: str
    html: str
    fetched_at: str
    # "detail" for an item's own page reached through `detail`; every other page is "list".
    kind: Literal["list", "detail"] = "list"


def _host(url: str) -> str:
    return urlsplit(url).netloc.lower()


def fetch_pages(
    recipe: Recipe,
    fetch: Callable[[str], str],
    max_pages: int | None = None,
    now: Callable[[], str] = utc_now,
    log: Callable[[str], None] = lambda message: None,
) -> list[Page]:
    """Fetch each start URL and follow next-page links, up to the page limit in total.

    With `detail`, each list page's detail links are fetched before the next list page.
    Detail links to a host that no start URL is on are skipped (approved sources only).
    Never fetches a URL twice. Spacing, robots.txt and retries are the fetch function's
    job (fetch.Fetcher). max_pages overrides the recipe's limit.
    """
    limit = recipe.max_pages if max_pages is None else max_pages
    hosts = {_host(url) for url in recipe.start_urls}
    host_list = ", ".join(sorted(hosts))
    pages: list[Page] = []
    seen: set[str] = set()
    left_behind = 0

    def get(url: str, kind: Literal["list", "detail"]) -> str:
        seen.add(url)
        html = fetch(url)
        pages.append(Page(url, html, now(), kind))
        return html

    for start in recipe.start_urls:
        url: str | None = start
        while url is not None and url not in seen and len(seen) < limit:
            html = get(url, "list")
            if recipe.detail is not None:
                for link in detail_links(html, url, recipe.detail):
                    if link in seen:
                        continue
                    if _host(link) not in hosts:
                        log(f"skipped {link}: not on a start URL's host ({host_list})")
                        continue
                    if len(seen) >= limit:
                        left_behind += 1
                        continue
                    get(link, "detail")
            url = next_page_url(html, url, recipe.follow) if recipe.follow else None
    if left_behind:
        log(f"page limit {limit} reached; {left_behind} detail links not visited")
    return pages


def extract_records(pages: list[Page], recipe: Recipe) -> list[Record]:
    """Records from every page; with `detail`, only from the detail pages."""
    wanted = [p for p in pages if p.kind == "detail"] if recipe.detail is not None else pages
    return [
        Record(page.url, page.fetched_at, fields)
        for page in wanted
        for fields in extract_items(page.html, page.url, recipe)
    ]
