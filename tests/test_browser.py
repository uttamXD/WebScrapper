"""M9: the browser fetcher behind `render: browser`. No live requests.

The real-Chromium tests render saved fixtures served from 127.0.0.1; they are skipped if
Chromium is not installed (`uv run playwright install chromium --only-shell`).
"""

import asyncio
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from webscrapper.browser import BrowserPool, BrowserUnavailable, RenderError
from webscrapper.extract import Page, extract_records
from webscrapper.fetch import BlockedError, Fetcher, RetriesExhausted, RobotsDisallowed
from webscrapper.recipe import load_recipe

REPO = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures" / "quotes-js"
RECIPE = REPO / "tests" / "fixtures" / "quotes-js" / "recipe.yaml"
UA_CONTACT = "mailto:me@example.org"


# --- A stand-in for Chromium, to test the pool without a browser ---


class FakeEngine:
    def __init__(self, delay: float = 0.05) -> None:
        self.delay = delay
        self.in_flight = 0
        self.most = 0
        self.closed = False
        self.calls: list[tuple[str, str]] = []

    async def render(self, url: str, user_agent: str) -> httpx.Response:
        self.calls.append((url, user_agent))
        self.in_flight += 1
        self.most = max(self.most, self.in_flight)
        await asyncio.sleep(self.delay)
        self.in_flight -= 1
        return httpx.Response(200, text=f"<html>{url}</html>")

    async def close(self) -> None:
        self.closed = True


def pool_with(engine: FakeEngine, limit: int) -> tuple[BrowserPool, list[int]]:
    launches: list[int] = []

    async def launch() -> FakeEngine:
        launches.append(1)
        return engine

    return BrowserPool(limit=limit, launch=launch), launches


@pytest.mark.parametrize("limit", [1, 2])
def test_pool_never_has_more_pages_open_than_its_limit(limit: int) -> None:
    engine = FakeEngine()
    pool, launches = pool_with(engine, limit)
    threads = [
        threading.Thread(target=pool.render, args=(f"https://x.example/{i}", "UA"))
        for i in range(6)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    pool.close()
    assert len(engine.calls) == 6
    assert engine.most == limit
    assert launches == [1]  # one shared browser, launched on first use


def test_pool_launches_lazily_and_close_stops_it() -> None:
    engine = FakeEngine(delay=0)
    pool, launches = pool_with(engine, 1)
    pool.close()  # never used: nothing to stop
    assert launches == [] and not engine.closed
    with pool:
        assert pool.render("https://x.example/", "UA").text == "<html>https://x.example/</html>"
    assert engine.closed
    assert not any(t.name == "webscrapper-browser" for t in threading.enumerate())


def test_a_browser_that_will_not_start_says_how_to_install_it() -> None:
    async def launch() -> FakeEngine:
        raise RuntimeError("Executable doesn't exist at C:\\...\\chrome-headless-shell.exe")

    pool = BrowserPool(launch=launch)
    with pytest.raises(BrowserUnavailable, match="playwright install chromium"):
        pool.render("https://x.example/", "UA")
    pool.close()


# --- Fetcher with a renderer: same robots.txt, rate limit, User-Agent and blocks ---


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


def robots(rules: str = "") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=rules) if rules else httpx.Response(404)
        raise AssertionError(f"page {request.url} fetched over HTTP, not rendered")

    return httpx.MockTransport(handler)


def browser_fetcher(
    render: object, clock: FakeClock, rules: str = "", log: list[str] | None = None
) -> Fetcher:
    return Fetcher(
        UA_CONTACT,
        0.5,
        transport=robots(rules),
        clock=clock.now,
        sleep=clock.sleep,
        random=lambda: 1.0,
        log=(log.append if log is not None else lambda _: None),
        render=render,  # type: ignore[arg-type]
    )


def test_rendered_pages_use_the_same_user_agent_robots_and_rate_limit() -> None:
    seen: list[tuple[str, str]] = []

    def render(url: str, user_agent: str) -> httpx.Response:
        seen.append((url, user_agent))
        return httpx.Response(200, text="<html>ok</html>")

    clock, log = FakeClock(), []
    with browser_fetcher(render, clock, log=log) as f:
        assert f.fetch("https://q.example/js/") == "<html>ok</html>"
        f.fetch("https://q.example/js/page/2/")
    assert [ua for _, ua in seen] == ["WebScrapper/0.1.0 (+mailto:me@example.org)"] * 2
    assert clock.sleeps == [2.0, 2.0]  # robots.txt, then each page, 2 s apart at 0.5 req/s
    assert "rendering https://q.example/js/ in the browser" in log


def test_robots_disallow_means_the_browser_never_opens_the_page() -> None:
    def render(url: str, user_agent: str) -> httpx.Response:
        raise AssertionError("must not render")

    with browser_fetcher(render, FakeClock(), rules="User-agent: *\nDisallow: /js/") as f:
        with pytest.raises(RobotsDisallowed):
            f.fetch("https://q.example/js/")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403, text="no"),
        httpx.Response(200, text="<html><title>Just a moment...</title></html>"),
    ],
)
def test_a_block_seen_by_the_browser_stops_the_site(response: httpx.Response) -> None:
    calls: list[str] = []

    def render(url: str, user_agent: str) -> httpx.Response:
        calls.append(url)
        return response

    with browser_fetcher(render, FakeClock()) as f:
        with pytest.raises(BlockedError):
            f.fetch("https://q.example/js/")
        with pytest.raises(BlockedError):
            f.fetch("https://q.example/js/page/2/")
    assert calls == ["https://q.example/js/"]  # no second request after a block


def test_render_errors_are_retried_up_to_the_cap() -> None:
    calls: list[str] = []

    def render(url: str, user_agent: str) -> httpx.Response:
        calls.append(url)
        raise RenderError("Timeout 20000ms exceeded")

    with browser_fetcher(render, FakeClock()) as f:
        with pytest.raises(RetriesExhausted, match="Timeout"):
            f.fetch("https://q.example/js/")
    assert len(calls) == 4  # the first attempt and 3 retries


# --- The quotes-js recipe against saved pages ---


def test_raw_page_has_no_quotes_but_the_rendered_page_has_ten() -> None:
    recipe = load_recipe(RECIPE)
    assert recipe.render == "browser"
    raw = (FIXTURES / "site" / "js" / "index.html").read_text(encoding="utf-8")
    rendered = (FIXTURES / "rendered.html").read_text(encoding="utf-8")
    url = "https://quotes.toscrape.com/js/"
    t = "2026-12-09T06:30:00Z"
    assert extract_records([Page(url, raw, t)], recipe) == []
    records = extract_records([Page(url, rendered, t)], recipe)
    assert len(records) == 10
    first = records[0].fields
    assert first["author"] == "Albert Einstein"
    assert first["text"] is not None and first["text"].startswith("\u201cThe world as we have")
    assert first["tags"] == "Tags: change deep-thoughts thinking world"


# --- Real Chromium, offline: the saved page and its jQuery served from 127.0.0.1 ---


def _shell_installed() -> bool:
    import os

    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ms-playwright"
    return any(base.glob("chromium_headless_shell-*"))


needs_chromium = pytest.mark.skipif(not _shell_installed(), reason="Chromium not installed")


@pytest.fixture
def site() -> Iterator[tuple[str, list[tuple[str, str]]]]:
    """Serve tests/fixtures/quotes-js/site on 127.0.0.1; yield (base URL, requests seen)."""
    seen: list[tuple[str, str]] = []
    root = str(FIXTURES / "site")

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, directory=root, **kwargs)  # type: ignore[arg-type]

        def do_GET(self) -> None:
            seen.append((self.path, self.headers.get("User-Agent", "")))
            super().do_GET()

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen
    server.shutdown()


def headless_shells() -> int:
    if sys.platform != "win32":
        return 0
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq chrome-headless-shell.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
    ).stdout
    return out.count("chrome-headless-shell.exe")


@needs_chromium
def test_chromium_runs_the_page_script_and_leaves_no_processes(
    site: tuple[str, list[tuple[str, str]]],
) -> None:
    base, seen = site
    before = headless_shells()
    ua = "WebScrapper/0.1.0 (+mailto:me@example.org)"
    with BrowserPool() as pool:
        response = pool.render(f"{base}/js/", ua)
        assert headless_shells() > before
    assert response.status_code == 200
    assert response.text.count('class="quote"') == 10
    recipe = load_recipe(RECIPE)
    records = extract_records([Page(f"{base}/js/", response.text, "t")], recipe)
    assert records[0].fields["author"] == "Albert Einstein"
    paths = [p for p, _ in seen]
    assert "/js/" in paths and "/static/jquery.js" in paths
    assert not any(p.endswith(".css") for p in paths)  # stylesheets are not downloaded
    assert {agent for _, agent in seen} == {ua}
    for _ in range(50):  # Chromium may take a moment to exit
        if headless_shells() == before:
            break
        time.sleep(0.1)
    assert headless_shells() == before


@needs_chromium
def test_chromium_reports_the_http_status(site: tuple[str, list[tuple[str, str]]]) -> None:
    base, _ = site
    with BrowserPool() as pool:
        assert pool.render(f"{base}/missing/", "UA").status_code == 404


def test_close_tolerates_a_browser_that_already_died() -> None:
    # Ctrl+C reaches Playwright's driver too, so it can be gone before the worker closes it.
    class DeadEngine(FakeEngine):
        async def close(self) -> None:
            raise Exception("Connection closed while reading from the driver")

    pool, _ = pool_with(DeadEngine(delay=0), 1)
    pool.render("https://x.example/", "UA")
    pool.close()
    assert not any(t.name == "webscrapper-browser" for t in threading.enumerate())
