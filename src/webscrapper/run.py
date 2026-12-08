"""Run one recipe once and print its records as JSON lines (M2; no storage yet).

Usage: uv run python -m webscrapper.run recipes/books-toscrape.yaml
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from webscrapper.extract import MAX_PAGES, crawl
from webscrapper.fetch import BlockedError, make_client, user_agent
from webscrapper.recipe import RecipeError, load_recipe


def load_dotenv(path: Path = Path(".env")) -> None:
    """Set KEY=VALUE lines from .env into os.environ, without overriding what is already set."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="webscrapper.run", description=__doc__.splitlines()[0])
    parser.add_argument("recipe", type=Path, help="path to a recipe YAML file")
    args = parser.parse_args(argv)

    load_dotenv()
    contact = os.environ.get("WEBSCRAPPER_CONTACT", "").strip()
    if not contact:
        print("error: set WEBSCRAPPER_CONTACT in .env (see .env.example)", file=sys.stderr)
        return 2
    try:
        recipe = load_recipe(args.recipe)
    except RecipeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    print(f"User-Agent: {user_agent(contact)}", file=sys.stderr)
    pages = 0
    try:
        with make_client(contact) as fetch:

            def counting_fetch(url: str) -> str:
                nonlocal pages
                pages += 1
                print(f"fetching {url}", file=sys.stderr)
                return fetch(url)

            records = crawl(recipe, counting_fetch, max_pages=MAX_PAGES, sleep=time.sleep)
    except BlockedError as e:
        print(
            f"blocked: {e}. Not retrying; check the source before running again.", file=sys.stderr
        )
        return 3

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    for record in records:
        print(json.dumps({"page_url": record.page_url, **record.fields}, ensure_ascii=False))
    print(f"{len(records)} records from {pages} pages", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
