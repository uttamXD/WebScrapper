import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from webscrapper import run
from webscrapper.fetch import Fetcher

REPO = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures" / "books-toscrape"
RECIPE = str(REPO / "tests" / "fixtures" / "books-toscrape" / "recipe.yaml")


@pytest.fixture(autouse=True)
def no_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Keep the developer's real .env out of the tests.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("WEBSCRAPPER_CONTACT", raising=False)
    monkeypatch.delenv("WEBSCRAPPER_MIN_FILL_RATE", raising=False)
    monkeypatch.delenv("WEBSCRAPPER_MIN_RECORDS", raising=False)


def serve_fixtures(monkeypatch: pytest.MonkeyPatch, seen_agents: list[str]) -> None:
    pages = {
        "/index.html": (FIXTURES / "index.html").read_text(encoding="utf-8"),
        "/catalogue/page-2.html": (FIXTURES / "page-2.html").read_text(encoding="utf-8"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen_agents.append(request.headers["User-Agent"])
        body = pages.get(request.url.path, "<html></html>")  # page 3 onward: no items, no next
        return httpx.Response(200, text=body)

    use_transport(monkeypatch, handler)


def use_transport(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> None:
    """Make run.main build its Fetcher on a fake network that never sleeps."""

    def factory(contact: str, per_domain_rps: float, **kwargs: Any) -> Fetcher:
        return Fetcher(
            contact,
            per_domain_rps,
            transport=httpx.MockTransport(handler),
            sleep=lambda _: None,
            **kwargs,
        )

    monkeypatch.setattr(run, "Fetcher", factory)


def test_prints_one_json_line_per_record(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    agents: list[str] = []
    serve_fixtures(monkeypatch, agents)

    assert run.main([RECIPE]) == 0

    out, err = capsys.readouterr()
    lines = [json.loads(line) for line in out.splitlines()]
    assert len(lines) == 40
    assert lines[0] == {
        "page_url": "https://books.toscrape.com/index.html",
        "title": "A Light in the ...",
        "url": "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html",
        "price": "£51.77",
        "availability": "In stock",
    }
    assert "40 records from 3 pages, 40 new" in err
    assert agents and all("(+https://example.org/contact)" in a for a in agents)


def test_stores_into_data_dir_and_reextracts_offline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    agents: list[str] = []
    serve_fixtures(monkeypatch, agents)
    assert run.main([RECIPE, "--data-dir", "store"]) == 0
    assert (tmp_path / "store" / "scraper.db").is_file()
    assert len(list((tmp_path / "store" / "exports" / "books").glob("books-toscrape-*.*"))) == 2
    [snapshot_dir] = (tmp_path / "store" / "raw" / "books-toscrape").iterdir()
    capsys.readouterr()

    requests_before = len(agents)
    monkeypatch.delenv("WEBSCRAPPER_CONTACT")
    code = run.main([RECIPE, "--data-dir", "store", "--from-snapshots", str(snapshot_dir)])
    assert code == 0
    assert len(agents) == requests_before
    out, err = capsys.readouterr()
    assert len(out.splitlines()) == 40
    assert "40 records from 3 snapshots, 0 new" in err


def test_degraded_run_exits_5_and_logs_the_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    redesign = (FIXTURES / "redesign.html").read_text(encoding="utf-8")
    use_transport(
        monkeypatch,
        lambda r: httpx.Response(
            404 if r.url.path == "/robots.txt" else 200,
            text=redesign if r.url.path == "/index.html" else "<html></html>",
        ),
    )
    assert run.main([RECIPE, "--data-dir", "store"]) == 5
    err = capsys.readouterr().err
    assert "run degraded: 20 of 20 records dropped for missing a required field (price: 20)" in err

    conn = sqlite3.connect(tmp_path / "store" / "scraper.db")
    assert conn.execute("SELECT status FROM runs").fetchone() == ("degraded",)
    (level, message) = conn.execute("SELECT level, message FROM logs").fetchone()
    assert level == "warning" and message.startswith("run degraded: 20 of 20 records dropped")
    conn.close()


def test_threshold_from_dotenv_applies_and_bad_value_stops_before_any_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    agents: list[str] = []
    serve_fixtures(monkeypatch, agents)

    (tmp_path / ".env").write_text("WEBSCRAPPER_MIN_RECORDS=41\n")
    assert run.main([RECIPE]) == 5
    assert "only 40 records kept, minimum 41" in capsys.readouterr().err

    monkeypatch.setenv("WEBSCRAPPER_MIN_RECORDS", "lots")
    requests_before = len(agents)
    assert run.main([RECIPE]) == 2
    assert len(agents) == requests_before
    assert "WEBSCRAPPER_MIN_RECORDS must be a whole number" in capsys.readouterr().err


def test_missing_snapshot_dir_is_a_readable_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main([RECIPE, "--from-snapshots", "no/such/dir"]) == 2
    assert "no snapshots" in capsys.readouterr().err


def test_contact_is_read_from_dotenv_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text('# comment\nWEBSCRAPPER_CONTACT="mailto:me@example.org"\n')
    agents: list[str] = []
    serve_fixtures(monkeypatch, agents)
    assert run.main([RECIPE]) == 0
    assert "(+mailto:me@example.org)" in agents[0]


def test_missing_contact_stops_before_any_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    agents: list[str] = []
    serve_fixtures(monkeypatch, agents)
    assert run.main([RECIPE]) == 2
    assert agents == []
    assert "WEBSCRAPPER_CONTACT" in capsys.readouterr().err


def test_invalid_recipe_exits_with_readable_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: bad\n")
    assert run.main([str(bad)]) == 2
    assert "bad.yaml: invalid recipe" in capsys.readouterr().err


def test_block_stops_the_run_and_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")

    use_transport(
        monkeypatch,
        lambda r: httpx.Response(404 if r.url.path == "/robots.txt" else 403),
    )
    assert run.main([RECIPE]) == 3
    assert "HTTP 403" in capsys.readouterr().err


def test_failed_fetch_exits_4_and_marks_the_run_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    use_transport(
        monkeypatch,
        lambda r: httpx.Response(404 if r.url.path == "/robots.txt" else 503),
    )
    assert run.main([RECIPE]) == 4
    err = capsys.readouterr().err
    assert "retry 3/3" in err
    assert "failed: " in err and "HTTP 503" in err


def test_robots_disallow_exits_4_without_fetching_the_page(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, text="User-agent: *\nDisallow: /\n")

    use_transport(monkeypatch, handler)
    assert run.main([RECIPE]) == 4
    assert paths == ["/robots.txt"]
    assert "robots.txt" in capsys.readouterr().err


class FakePool:
    """Stands in for browser.BrowserPool: serves the rendered quotes page, records closing."""

    instances: list["FakePool"] = []

    def __init__(self) -> None:
        self.rendered: list[tuple[str, str]] = []
        self.closed = False
        FakePool.instances.append(self)

    def render(self, url: str, user_agent: str) -> httpx.Response:
        self.rendered.append((url, user_agent))
        quotes = Path(__file__).parent / "fixtures" / "quotes-js" / "rendered.html"
        body = quotes.read_text(encoding="utf-8") if url.endswith("/js/") else "<html></html>"
        return httpx.Response(200, text=body)

    def __enter__(self) -> "FakePool":
        return self

    def __exit__(self, *args: object) -> None:
        self.closed = True


def test_browser_recipe_renders_pages_and_closes_the_browser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    FakePool.instances = []
    monkeypatch.setattr(run, "BrowserPool", FakePool)

    def robots_only(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/robots.txt", "pages must go through the browser"
        return httpx.Response(404)

    use_transport(monkeypatch, robots_only)
    assert run.main([str(REPO / "tests" / "fixtures" / "quotes-js" / "recipe.yaml")]) == 0
    (pool,) = FakePool.instances
    assert pool.closed
    assert pool.rendered[0] == (
        "https://quotes.toscrape.com/js/",
        "WebScrapper/0.1.0 (+https://example.org/contact)",
    )
    _, err = capsys.readouterr()
    assert "10 records from 2 pages, 10 new" in err


def test_static_recipe_never_starts_a_browser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEBSCRAPPER_CONTACT", "https://example.org/contact")
    FakePool.instances = []
    monkeypatch.setattr(run, "BrowserPool", FakePool)
    serve_fixtures(monkeypatch, [])
    assert run.main([RECIPE]) == 0
    assert FakePool.instances == []
