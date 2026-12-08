import httpx
import pytest

from webscrapper.fetch import BlockedError, make_client, user_agent


def test_user_agent_carries_the_contact() -> None:
    ua = user_agent("https://github.com/uttamXD/WebScrapper")
    assert ua.startswith("WebScrapper/")
    assert "(+https://github.com/uttamXD/WebScrapper)" in ua


@pytest.mark.parametrize("contact", ["", "   "])
def test_empty_contact_is_refused(contact: str) -> None:
    with pytest.raises(ValueError, match="WEBSCRAPPER_CONTACT"):
        user_agent(contact)


def test_client_sends_user_agent_and_returns_page_text() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["User-Agent"])
        return httpx.Response(200, text="<html>ok</html>")

    with make_client("mailto:me@example.org", transport=httpx.MockTransport(handler)) as fetch:
        assert fetch("https://example.org/") == "<html>ok</html>"
    assert seen == [user_agent("mailto:me@example.org")]


@pytest.mark.parametrize("status", [403, 429])
def test_block_statuses_raise_blocked_error(status: int) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(status))
    with make_client("mailto:me@example.org", transport=transport) as fetch:
        with pytest.raises(BlockedError, match=str(status)):
            fetch("https://example.org/")


def test_other_http_errors_raise() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(500))
    with make_client("mailto:me@example.org", transport=transport) as fetch:
        with pytest.raises(httpx.HTTPStatusError):
            fetch("https://example.org/")
