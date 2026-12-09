"""Run one recipe once: fetch, store, export, and print its records as JSON lines.

Exit codes: 0 ok, 2 bad input (recipe, contact, threshold, snapshot folder), 3 blocked by
the site, 4 fetch failed (retries exhausted, robots.txt disallows, other HTTP error),
5 degraded (the run finished but failed validation; the reason is printed and logged).

Usage:
    uv run python -m webscrapper.run recipes/books-toscrape.yaml
    uv run python -m webscrapper.run recipes/books-toscrape.yaml --from-snapshots DIR
where DIR is a snapshot folder such as data/raw/books-toscrape/2026-12-08.
"""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import ExitStack
from pathlib import Path

from webscrapper.browser import BrowserPool, BrowserUnavailable
from webscrapper.db import connect, migrate, utc_now
from webscrapper.fetch import BlockedError, Fetcher, FetchError, user_agent
from webscrapper.pipeline import RunResult, reextract, run_recipe, summary
from webscrapper.recipe import RecipeError, load_recipe
from webscrapper.storage import add_log
from webscrapper.validate import global_thresholds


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


def _finish(conn: sqlite3.Connection, result: RunResult, unit: str) -> int:
    """Print the records and the run's summary, log the summary; exit 0 if ok, 5 if degraded."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    for r in result.records:
        print(json.dumps({"page_url": r.page_url, **r.fields}, ensure_ascii=False))
    level, message = summary(result, unit)
    add_log(conn, result.run_id, level, message, utc_now())
    print(f"{message} (run {result.run_id})", file=sys.stderr)
    for path in result.exports:
        print(f"export: {path}", file=sys.stderr)
    return 0 if result.validation.status == "ok" else 5


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="webscrapper.run", description="Run one recipe once.")
    parser.add_argument("recipe", type=Path, help="path to a recipe YAML file")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="where scraper.db, raw/ and exports/ live",
    )
    parser.add_argument(
        "--from-snapshots",
        type=Path,
        metavar="DIR",
        help="re-extract from saved snapshots in DIR instead of fetching",
    )
    args = parser.parse_args(argv)

    try:
        recipe = load_recipe(args.recipe)
    except RecipeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    load_dotenv()
    try:
        thresholds = global_thresholds()
    except ValueError as e:
        print(f"error: {e} (see .env.example)", file=sys.stderr)
        return 2

    if args.from_snapshots is not None:
        if not any(args.from_snapshots.glob("*.json")):
            print(f"error: no snapshots in {args.from_snapshots}", file=sys.stderr)
            return 2
        conn = _open_db(args.data_dir)
        result = reextract(
            conn, recipe, args.recipe, args.data_dir, args.from_snapshots, utc_now, thresholds
        )
        return _finish(conn, result, "snapshots")

    contact = os.environ.get("WEBSCRAPPER_CONTACT", "").strip()
    if not contact:
        print("error: set WEBSCRAPPER_CONTACT in .env (see .env.example)", file=sys.stderr)
        return 2
    print(f"User-Agent: {user_agent(contact)}", file=sys.stderr)

    conn = _open_db(args.data_dir)
    try:
        with ExitStack() as stack:
            render = None
            if recipe.render == "browser":
                render = stack.enter_context(BrowserPool()).render
            fetcher = stack.enter_context(
                Fetcher(contact, recipe.rate_limit.per_domain_rps, log=_say, render=render)
            )
            result = run_recipe(
                conn,
                recipe,
                args.recipe,
                args.data_dir,
                fetcher.fetch,
                utc_now,
                thresholds=thresholds,
                log=_say,
            )
    except BlockedError as e:
        _say(f"blocked: {e}. Not retrying; check the source before running again.")
        return 3
    except (FetchError, BrowserUnavailable) as e:
        _say(f"failed: {e}. The run is recorded as failed.")
        return 4
    return _finish(conn, result, "pages")


def _say(message: str) -> None:
    print(message, file=sys.stderr)


def _open_db(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(data_dir / "scraper.db")
    migrate(conn)
    return conn


if __name__ == "__main__":
    sys.exit(main())
