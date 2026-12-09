"""Headless Chromium for recipes with `render: browser` (M9).

One browser is shared by the whole process and started on first use. Playwright's async
API runs on a thread of its own, so any thread may call `render`; at most `limit` pages are
open at once (T-025). The browser only loads pages: robots.txt, the rate limit, retries and
block detection stay in `fetch.Fetcher`, which calls `render` instead of an HTTP GET.
"""

import asyncio
import threading
from collections.abc import Callable, Coroutine
from types import TracebackType
from typing import Any, Protocol

import httpx
from playwright.async_api import Browser, Error, Playwright, Route, async_playwright

from webscrapper.fetch import RenderError

__all__ = ["BrowserPool", "BrowserUnavailable", "RenderError", "launch_chromium"]

CONCURRENCY = 1  # pages open at once; the worker runs one job at a time anyway
TIMEOUT_SECONDS = 20.0  # the same page timeout as the HTTP fetcher
# Not needed to build the page's HTML; skipping them keeps the load on the site low.
SKIPPED_RESOURCES = frozenset({"image", "media", "font", "stylesheet"})
# Response headers the Fetcher looks at (block and Retry-After handling).
_KEPT_HEADERS = ("retry-after", "cf-mitigated")
INSTALL_HINT = "uv run playwright install chromium --only-shell"


class BrowserUnavailable(Exception):
    """Chromium could not be started; retrying will not help until it is installed."""


class Engine(Protocol):
    async def render(self, url: str, user_agent: str) -> httpx.Response: ...

    async def close(self) -> None: ...


class _Chromium:
    def __init__(self, playwright: Playwright, browser: Browser) -> None:
        self._playwright = playwright
        self._browser = browser

    async def render(self, url: str, user_agent: str) -> httpx.Response:
        async def skip_heavy(route: Route) -> None:
            if route.request.resource_type in SKIPPED_RESOURCES:
                await route.abort()
            else:
                await route.continue_()

        # A fresh context per page: no cookies or storage carried between pages.
        context = await self._browser.new_context(user_agent=user_agent)
        try:
            await context.route("**/*", skip_heavy)
            page = await context.new_page()
            try:
                response = await page.goto(
                    url, wait_until="networkidle", timeout=TIMEOUT_SECONDS * 1000
                )
                html = await page.content()
            except Error as e:
                raise RenderError(f"{type(e).__name__}: {str(e).splitlines()[0]}") from e
            if response is None:
                raise RenderError(f"{url}: the browser got no response")
            headers = await response.all_headers()
            return httpx.Response(
                response.status,
                headers={k: v for k, v in headers.items() if k in _KEPT_HEADERS},
                text=html,
                request=httpx.Request("GET", url),
            )
        finally:
            await context.close()

    async def close(self) -> None:
        await self._browser.close()
        await self._playwright.stop()


async def launch_chromium() -> Engine:
    playwright = await async_playwright().start()
    try:
        browser = await playwright.chromium.launch(headless=True)
    except BaseException:
        await playwright.stop()
        raise
    return _Chromium(playwright, browser)


class BrowserPool:
    """One shared browser, started on first render, with at most `limit` pages open."""

    def __init__(
        self,
        limit: int = CONCURRENCY,
        launch: Callable[[], Coroutine[Any, Any, Engine]] = launch_chromium,
    ) -> None:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self._limit = limit
        self._launch = launch
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._engine: Engine | None = None
        self._pages: asyncio.Semaphore | None = None

    def __enter__(self) -> "BrowserPool":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def render(self, url: str, user_agent: str) -> httpx.Response:
        """Load url in the browser and return its status and rendered HTML."""
        loop = self._started()
        return asyncio.run_coroutine_threadsafe(self._render(url, user_agent), loop).result()

    async def _render(self, url: str, user_agent: str) -> httpx.Response:
        assert self._pages is not None and self._engine is not None
        async with self._pages:
            return await self._engine.render(url, user_agent)

    def _started(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None:
                return self._loop
            loop = asyncio.new_event_loop()
            thread = threading.Thread(
                target=loop.run_forever, name="webscrapper-browser", daemon=True
            )
            thread.start()
            try:
                engine = asyncio.run_coroutine_threadsafe(self._launch(), loop).result()
            except Exception as e:
                _stop(loop, thread)
                raise BrowserUnavailable(
                    f"could not start Chromium ({str(e).splitlines()[0]});"
                    f" install it with: {INSTALL_HINT}"
                ) from e
            self._loop, self._thread, self._engine = loop, thread, engine
            self._pages = asyncio.Semaphore(self._limit)
            return loop

    def close(self) -> None:
        """Close the browser and its thread. Safe to call more than once."""
        with self._lock:
            if self._loop is None or self._thread is None or self._engine is None:
                return
            # Ctrl+C reaches Playwright's driver process too, so the browser may already be
            # gone; that is the outcome we want, so errors while closing are not reported.
            self._loop.set_exception_handler(lambda loop, context: None)
            try:
                asyncio.run_coroutine_threadsafe(self._engine.close(), self._loop).result(
                    timeout=30
                )
            except Exception:
                pass
            finally:
                _stop(self._loop, self._thread)
                self._loop = self._thread = self._engine = self._pages = None


def _stop(loop: asyncio.AbstractEventLoop, thread: threading.Thread) -> None:
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=10)
    loop.close()
