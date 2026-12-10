"""Polite HTTP fetching (M4): User-Agent with contact, robots.txt, per-domain rate limit,
retries with backoff, and blocks treated as a stop signal (guide: Drift Guard rules 2 and 3).
"""

import random as _random
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import TracebackType
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from webscrapper import __version__

AGENT_NAME = "WebScrapper"  # the token robots.txt rules are matched against
TIMEOUT_SECONDS = 20.0
MAX_RETRIES = 3  # retries after the first attempt (T-012)
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_MAX_SECONDS = 60.0
MAX_RETRY_AFTER_SECONDS = 120.0  # a server asking for a longer wait: give up for this run

_CHALLENGE_MARKERS = (
    re.compile(r"<title>\s*just a moment\.\.\.\s*</title>"),
    re.compile(r"<title>\s*attention required! \| cloudflare\s*</title>"),
    re.compile(r"/cdn-cgi/challenge-platform/"),
    re.compile(r"<title>[^<]*captcha[^<]*</title>"),
)


class FetchError(Exception):
    """A page could not be fetched. Subclasses say why."""


class BlockedError(FetchError):
    """The site refused us (403, a challenge page, or repeated 429). Stop; do not evade."""


class RetriesExhausted(FetchError):
    """Server or network errors continued past the retry cap."""


class RobotsDisallowed(FetchError):
    """robots.txt forbids this URL, or could not be read, so we stay away."""


class RenderError(Exception):
    """The browser could not load a page (timeout, connection error); retried like a
    network error."""


# A browser page load for `render: browser` recipes (browser.BrowserPool.render): takes the
# URL and the User-Agent, returns the status, the few headers that matter and the HTML.
Render = Callable[[str, str], httpx.Response]


def user_agent(contact: str) -> str:
    if not contact.strip():
        raise ValueError("WEBSCRAPPER_CONTACT is empty: set a real contact URL or email in .env")
    return f"{AGENT_NAME}/{__version__} (+{contact.strip()})"


def _retry_after_seconds(value: str | None) -> float | None:
    """Parse Retry-After as seconds or an HTTP date; None if absent or unreadable."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _is_challenge(response: httpx.Response) -> bool:
    if response.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    head = response.text[:20_000].lower()
    return any(marker.search(head) for marker in _CHALLENGE_MARKERS)


class Fetcher:
    """Fetch pages politely. One instance per run; it remembers robots.txt, timing and blocks.

    Rate limit: a token bucket per host with capacity 1, refilled at per_domain_rps
    (raised to robots.txt Crawl-delay if that is slower). Every request counts,
    including robots.txt and retries.
    """

    def __init__(
        self,
        contact: str,
        per_domain_rps: float,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        random: Callable[[], float] = _random.random,
        log: Callable[[str], None] = lambda message: None,
        render: Render | None = None,
    ) -> None:
        """render: load pages in a browser instead of over HTTP (robots.txt stays HTTP)."""
        if per_domain_rps <= 0:
            raise ValueError("per_domain_rps must be positive")
        self._user_agent = user_agent(contact)
        self._render = render
        self._client = httpx.Client(
            headers={"User-Agent": self._user_agent},
            timeout=TIMEOUT_SECONDS,
            follow_redirects=True,
            transport=transport,
        )
        self._interval = 1.0 / per_domain_rps
        self._clock = clock
        self._sleep = sleep
        self._random = random
        self._log = log
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser] = {}
        self._robots_problem: dict[str, str] = {}
        self._blocked: dict[str, str] = {}

    def __enter__(self) -> "Fetcher":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._client.close()

    # -- public --------------------------------------------------------------------------

    def fetch(self, url: str) -> str:
        """Return the page's text, or raise a FetchError subclass."""
        host = urlsplit(url).netloc.lower()
        if host in self._blocked:
            raise BlockedError(self._blocked[host])
        self._check_robots(url, host)

        attempt = 0
        while True:
            self._wait_turn(host)
            retry_after: float | None = None
            try:
                if self._render is None:
                    self._log(f"fetching {url}")
                    response = self._client.get(url)
                else:
                    self._log(f"rendering {url} in the browser")
                    response = self._render(url, self._user_agent)
            except (httpx.TransportError, RenderError) as e:
                problem = f"network error ({type(e).__name__}: {e})"
                status = None
            else:
                status = response.status_code
                if _is_challenge(response):
                    self._block(host, f"{url} returned a challenge page (HTTP {status})")
                if status == 403:
                    self._block(host, f"{url} answered HTTP 403")
                if status < 400:
                    return response.text
                if status != 429 and status < 500:
                    raise FetchError(f"{url} answered HTTP {status}")
                problem = f"HTTP {status}"
                retry_after = _retry_after_seconds(response.headers.get("Retry-After"))

            attempt += 1
            if attempt > MAX_RETRIES:
                if status == 429:
                    self._block(host, f"{url} kept answering HTTP 429 after {MAX_RETRIES} retries")
                raise RetriesExhausted(
                    f"{url}: gave up after {MAX_RETRIES} retries; last: {problem}"
                )
            if retry_after is not None and retry_after > MAX_RETRY_AFTER_SECONDS:
                raise RetriesExhausted(
                    f"{url}: {problem} with Retry-After {retry_after:.0f}s,"
                    f" longer than {MAX_RETRY_AFTER_SECONDS:.0f}s; giving up for this run"
                )
            wait = max(self._backoff(attempt), retry_after or 0.0)
            self._log(
                f"retry {attempt}/{MAX_RETRIES} for {url} after {problem}; waiting {wait:.1f}s"
            )
            self._sleep(wait)

    # -- internals -----------------------------------------------------------------------

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff with 'equal jitter': between half and all of base * 2^(n-1)."""
        ceiling = min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * 2.0 ** (attempt - 1))
        return ceiling * (0.5 + 0.5 * self._random())

    def _block(self, host: str, reason: str) -> None:
        message = f"{reason}; no more requests to {host} this run"
        self._blocked[host] = message
        raise BlockedError(message)

    def _host_interval(self, host: str) -> float:
        robots = self._robots.get(host)
        delay = robots.crawl_delay(AGENT_NAME) if robots is not None else None
        return max(self._interval, float(delay or 0))

    def _wait_turn(self, host: str) -> None:
        now = self._clock()
        last = self._last_request.get(host)
        if last is not None:
            due = last + self._host_interval(host)
            if now < due:
                if due - now >= 0.1:  # shorter waits are noise in the log
                    self._log(
                        f"rate limit: waiting {due - now:.1f}s before the next request to {host}"
                    )
                self._sleep(due - now)
                now = due
        self._last_request[host] = now

    def _check_robots(self, url: str, host: str) -> None:
        if host not in self._robots:
            self._robots[host] = self._load_robots(url, host)
        if host in self._robots_problem:
            raise RobotsDisallowed(f"{url}: {self._robots_problem[host]}; staying away")
        if not self._robots[host].can_fetch(AGENT_NAME, url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")

    def _load_robots(self, url: str, host: str) -> RobotFileParser:
        """Read robots.txt per RFC 9309.

        2xx: parse the rules. 4xx: no rules. 5xx, 429 or no answer: stay away this run.
        """
        parts = urlsplit(url)
        robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
        parser = RobotFileParser(robots_url)
        self._wait_turn(host)
        try:
            response = self._client.get(robots_url)
        except httpx.TransportError as e:
            self._robots_problem[host] = f"robots.txt unreachable ({type(e).__name__})"
            self._log(f"robots.txt for {host}: unreachable, staying away")
            return parser
        status = response.status_code
        if status >= 500 or status == 429:
            self._robots_problem[host] = f"robots.txt answered HTTP {status}"
            self._log(f"robots.txt for {host}: HTTP {status}, staying away")
        elif status >= 400:
            parser.parse([])
            self._log(f"robots.txt for {host}: HTTP {status}, no rules")
        else:
            parser.parse(response.text.splitlines())
            self._log(f"robots.txt for {host}: HTTP {status}, rules loaded")
        return parser
