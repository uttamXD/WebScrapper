"""HTTP fetching with an honest User-Agent (D-006). Retries and politeness arrive in M4."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx

from webscrapper import __version__

# Treated as a block: stop requesting the site and tell the user (Drift Guard rule 3).
BLOCK_STATUSES = {403, 429}


class BlockedError(Exception):
    """The site refused us. Do not retry harder; stop and report."""


def user_agent(contact: str) -> str:
    if not contact.strip():
        raise ValueError("WEBSCRAPPER_CONTACT is empty: set a real contact URL or email in .env")
    return f"WebScrapper/{__version__} (+{contact.strip()})"


@contextmanager
def make_client(
    contact: str, transport: httpx.BaseTransport | None = None
) -> Iterator[Callable[[str], str]]:
    """Yield a fetch(url) -> html function backed by one httpx client."""
    with httpx.Client(
        headers={"User-Agent": user_agent(contact)},
        timeout=20.0,
        follow_redirects=True,
        transport=transport,
    ) as client:

        def fetch(url: str) -> str:
            response = client.get(url)
            if response.status_code in BLOCK_STATUSES:
                raise BlockedError(f"{url} answered HTTP {response.status_code}; stopping")
            response.raise_for_status()
            return response.text

        yield fetch
