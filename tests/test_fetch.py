from collections.abc import Callable

import httpx
import pytest

from webscrapper.fetch import (
    MAX_RETRIES,
    BlockedError,
    Fetcher,
    FetchError,
    RetriesExhausted,
    RobotsDisallowed,
    user_agent,
)

CONTACT = "mailto:me@example.org"


class FakeClock:
    """Monotonic clock that only moves when the code under test sleeps."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


Handler = Callable[[httpx.Request], httpx.Response]


class Site:
    """Fake web: robots.txt per host plus a handler for everything else; logs each request."""

    def __init__(self, clock: FakeClock, handler: Handler, robots: dict[str, Handler]) -> None:
        self.clock = clock
        self.handler = handler
        self.robots = robots
        self.log: list[tuple[float, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.log.append((self.clock.t, f"{request.url.host}{request.url.path}"))
        if request.url.path == "/robots.txt":
            return self.robots.get(request.url.host, lambda r: httpx.Response(404))(request)
        return self.handler(request)

    def paths(self) -> list[str]:
        return [p for _, p in self.log]

    def times(self) -> list[float]:
        return [t for t, _ in self.log]


def make(
    handler: Handler = lambda r: httpx.Response(200, text="ok"),
    robots: dict[str, Handler] | None = None,
    rps: float = 0.5,
    random: float = 1.0,
) -> tuple[Fetcher, Site, FakeClock]:
    clock = FakeClock()
    site = Site(clock, handler, robots or {})
    fetcher = Fetcher(
        CONTACT,
        per_domain_rps=rps,
        transport=httpx.MockTransport(site),
        clock=clock.now,
        sleep=clock.sleep,
        random=lambda: random,
    )
    return fetcher, site, clock


def robots_txt(text: str) -> Handler:
    return lambda r: httpx.Response(200, text=text)


def responses(*items: httpx.Response | Exception) -> Handler:
    """Answer requests with these responses in order (an exception is raised instead)."""
    queue = list(items)

    def handler(request: httpx.Request) -> httpx.Response:
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return handler


# --- User-Agent ---------------------------------------------------------------------------


def test_user_agent_carries_the_contact() -> None:
    ua = user_agent("https://github.com/uttamXD/WebScrapper")
    assert ua.startswith("WebScrapper/")
    assert "(+https://github.com/uttamXD/WebScrapper)" in ua


@pytest.mark.parametrize("contact", ["", "   "])
def test_empty_contact_is_refused(contact: str) -> None:
    with pytest.raises(ValueError, match="WEBSCRAPPER_CONTACT"):
        user_agent(contact)


def test_every_request_including_robots_sends_the_user_agent() -> None:
    agents: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        agents.append(request.headers["User-Agent"])
        return httpx.Response(200, text="<html>ok</html>")

    clock = FakeClock()
    with Fetcher(
        CONTACT, 1.0, transport=httpx.MockTransport(handler), clock=clock.now, sleep=clock.sleep
    ) as fetcher:
        assert fetcher.fetch("https://example.org/") == "<html>ok</html>"
    assert agents == [user_agent(CONTACT)] * 2  # robots.txt, then the page


# --- Rate limit ---------------------------------------------------------------------------


def test_requests_to_one_domain_are_spaced_by_the_rate() -> None:
    fetcher, site, _ = make(rps=0.5)
    for n in range(3):
        fetcher.fetch(f"https://example.org/p{n}")
    assert site.paths() == [
        "example.org/robots.txt",
        "example.org/p0",
        "example.org/p1",
        "example.org/p2",
    ]
    assert site.times() == [1000.0, 1002.0, 1004.0, 1006.0]


def test_no_wait_when_enough_time_has_already_passed() -> None:
    fetcher, site, clock = make(rps=0.5)
    fetcher.fetch("https://example.org/a")
    clock.t += 30
    fetcher.fetch("https://example.org/b")
    assert site.times()[-1] == 1032.0


def test_domains_have_separate_limits() -> None:
    fetcher, site, _ = make(rps=0.5)
    fetcher.fetch("https://a.example/x")
    fetcher.fetch("https://b.example/y")
    assert site.log == [
        (1000.0, "a.example/robots.txt"),
        (1002.0, "a.example/x"),
        (1002.0, "b.example/robots.txt"),
        (1004.0, "b.example/y"),
    ]


def test_robots_crawl_delay_slows_us_down_further() -> None:
    fetcher, site, _ = make(
        rps=0.5, robots={"example.org": robots_txt("User-agent: *\nCrawl-delay: 5\n")}
    )
    fetcher.fetch("https://example.org/a")
    fetcher.fetch("https://example.org/b")
    assert site.times() == [1000.0, 1005.0, 1010.0]


# --- robots.txt ---------------------------------------------------------------------------


def test_disallowed_path_is_never_requested() -> None:
    fetcher, site, _ = make(
        robots={"example.org": robots_txt("User-agent: *\nDisallow: /private\n")}
    )
    with pytest.raises(RobotsDisallowed, match="/private"):
        fetcher.fetch("https://example.org/private/page")
    assert fetcher.fetch("https://example.org/public") == "ok"
    assert site.paths() == ["example.org/robots.txt", "example.org/public"]


def test_rules_for_our_agent_name_apply() -> None:
    fetcher, site, _ = make(
        robots={
            "example.org": robots_txt(
                "User-agent: WebScrapper\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
            )
        }
    )
    with pytest.raises(RobotsDisallowed):
        fetcher.fetch("https://example.org/")
    assert site.paths() == ["example.org/robots.txt"]


def test_robots_is_fetched_once_per_domain() -> None:
    fetcher, site, _ = make()
    for n in range(3):
        fetcher.fetch(f"https://example.org/{n}")
    assert site.paths().count("example.org/robots.txt") == 1


@pytest.mark.parametrize("status", [404, 410, 401])
def test_robots_4xx_means_no_rules(status: int) -> None:
    fetcher, _, _ = make(robots={"example.org": lambda r: httpx.Response(status)})
    assert fetcher.fetch("https://example.org/") == "ok"


@pytest.mark.parametrize(
    "robots",
    [
        lambda r: httpx.Response(503),
        lambda r: httpx.Response(429),
        responses(httpx.ConnectError("down")),
    ],
    ids=["5xx", "429", "network-error"],
)
def test_unreachable_robots_means_stay_away(robots: Handler) -> None:
    fetcher, site, _ = make(robots={"example.org": robots})
    with pytest.raises(RobotsDisallowed, match="robots.txt"):
        fetcher.fetch("https://example.org/")
    assert site.paths() == ["example.org/robots.txt"]


# --- Retries and backoff ------------------------------------------------------------------


def test_429_with_retry_after_waits_then_succeeds() -> None:
    fetcher, site, _ = make(
        rps=100,
        handler=responses(
            httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, text="ok")
        ),
    )
    assert fetcher.fetch("https://example.org/") == "ok"
    first, second = site.times()[1:]
    assert second - first == pytest.approx(7.0)


def test_retry_after_in_the_past_falls_back_to_backoff() -> None:
    fetcher, site, _ = make(
        rps=100,
        random=1.0,
        handler=responses(
            httpx.Response(503, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}),
            httpx.Response(200, text="ok"),
        ),
    )
    assert fetcher.fetch("https://example.org/") == "ok"
    first, second = site.times()[1:]
    assert second - first == pytest.approx(1.0)


@pytest.mark.parametrize(("random", "waits"), [(1.0, [1.0, 2.0, 4.0]), (0.0, [0.5, 1.0, 2.0])])
def test_5xx_backs_off_exponentially_with_jitter_then_gives_up(
    random: float, waits: list[float]
) -> None:
    fetcher, site, _ = make(rps=100, random=random, handler=lambda r: httpx.Response(503))
    with pytest.raises(RetriesExhausted, match="HTTP 503"):
        fetcher.fetch("https://example.org/")
    times = site.times()[1:]
    assert len(times) == MAX_RETRIES + 1
    assert [b - a for a, b in zip(times, times[1:], strict=False)] == pytest.approx(waits)


def test_retries_exhausted_is_a_typed_fetch_error() -> None:
    assert issubclass(RetriesExhausted, FetchError)
    assert issubclass(BlockedError, FetchError)
    assert issubclass(RobotsDisallowed, FetchError)


@pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
def test_network_errors_are_retried(error: Exception) -> None:
    fetcher, _, _ = make(rps=100, handler=responses(error, httpx.Response(200, text="ok")))
    assert fetcher.fetch("https://example.org/") == "ok"


def test_overlong_retry_after_gives_up_without_waiting() -> None:
    fetcher, _, clock = make(
        rps=100, handler=lambda r: httpx.Response(503, headers={"Retry-After": "3600"})
    )
    with pytest.raises(RetriesExhausted, match="3600"):
        fetcher.fetch("https://example.org/")
    assert max(clock.sleeps, default=0) < 3600


@pytest.mark.parametrize("status", [404, 400, 410])
def test_other_client_errors_fail_at_once(status: int) -> None:
    fetcher, site, _ = make(handler=lambda r: httpx.Response(status))
    with pytest.raises(FetchError, match=str(status)) as err:
        fetcher.fetch("https://example.org/missing")
    assert type(err.value) is FetchError
    assert site.paths().count("example.org/missing") == 1


# --- Blocks -------------------------------------------------------------------------------


def test_403_is_not_retried_and_stops_requests_to_that_site() -> None:
    fetcher, site, _ = make(handler=lambda r: httpx.Response(403))
    with pytest.raises(BlockedError, match="403"):
        fetcher.fetch("https://example.org/a")
    with pytest.raises(BlockedError, match="403"):
        fetcher.fetch("https://example.org/b")
    assert site.paths() == ["example.org/robots.txt", "example.org/a"]


def test_a_block_on_one_site_leaves_others_alone() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403 if request.url.host == "bad.example" else 200, text="ok")

    fetcher, _, _ = make(handler=handler)
    with pytest.raises(BlockedError):
        fetcher.fetch("https://bad.example/")
    assert fetcher.fetch("https://good.example/") == "ok"


def test_repeated_429_counts_as_a_block() -> None:
    fetcher, site, _ = make(rps=100, handler=lambda r: httpx.Response(429))
    with pytest.raises(BlockedError, match="429"):
        fetcher.fetch("https://example.org/a")
    with pytest.raises(BlockedError):
        fetcher.fetch("https://example.org/b")
    assert site.paths().count("example.org/b") == 0


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, headers={"cf-mitigated": "challenge"}, text="<html></html>"),
        httpx.Response(200, text="<html><head><title>Just a moment...</title></head></html>"),
        httpx.Response(
            200, text="<script src='/cdn-cgi/challenge-platform/h/b/orchestrate'></script>"
        ),
        httpx.Response(200, text="<html><title>Please solve this CAPTCHA</title></html>"),
    ],
    ids=["cf-header", "just-a-moment", "challenge-script", "captcha-title"],
)
def test_challenge_page_is_a_block_and_not_retried(response: httpx.Response) -> None:
    fetcher, site, _ = make(handler=lambda r: response)
    with pytest.raises(BlockedError, match="challenge"):
        fetcher.fetch("https://example.org/")
    assert site.paths().count("example.org/") == 1


def test_ordinary_page_mentioning_captcha_in_body_is_fine() -> None:
    fetcher, _, _ = make(handler=lambda r: httpx.Response(200, text="<p>How CAPTCHAs work</p>"))
    assert fetcher.fetch("https://example.org/") == "<p>How CAPTCHAs work</p>"


def test_fetcher_reports_what_it_does() -> None:
    lines: list[str] = []
    clock = FakeClock()
    transport = httpx.MockTransport(
        responses(httpx.Response(404), httpx.Response(503), httpx.Response(200, text="ok"))
    )
    with Fetcher(
        CONTACT, 100, transport=transport, clock=clock.now, sleep=clock.sleep, log=lines.append
    ) as fetcher:
        fetcher.fetch("https://example.org/")
    assert lines[0] == "robots.txt for example.org: HTTP 404, no rules"
    assert lines[1] == "fetching https://example.org/"
    assert lines[2].startswith("retry 1/3 for https://example.org/ after HTTP 503; waiting ")


def test_rate_limit_waits_are_logged() -> None:
    """v1 check 3: rate limiting is visible in the logs."""
    lines: list[str] = []
    clock = FakeClock()
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text="ok"))
    with Fetcher(
        CONTACT, 0.5, transport=transport, clock=clock.now, sleep=clock.sleep, log=lines.append
    ) as fetcher:
        fetcher.fetch("https://example.org/")
    assert lines == [
        "robots.txt for example.org: HTTP 200, rules loaded",
        "rate limit: waiting 2.0s before the next request to example.org",
        "fetching https://example.org/",
    ]
