# WebScrapper

A self-hosted service that scrapes topic-specific data from websites you approve, on a schedule, using small YAML recipes. It stores records with metadata in SQLite, writes readable JSONL and CSV exports, runs basic analysis, and serves a minimal dashboard.

**Status:** M1 done (project skeleton and database schema), M2 next.

## Quickstart

Only commands that have been run successfully are listed here.

Prerequisites: Python 3.12 or newer, git, and [uv](https://docs.astral.sh/uv/). uv was installed with `python -m pip install --user uv`; if `uv` is not recognized, add `%APPDATA%\Python\Python314\Scripts` to your PATH or use `python -m uv` instead.

```powershell
# install (creates .venv with the dev tools)
uv sync

# run the tests, lint and type check
uv run pytest
uv run ruff check .
uv run mypy src

# run the worker (scheduler and fetcher)
not yet (M5)

# run the dashboard
not yet (M7)
```

## How it works

Two processes share one SQLite database. The worker schedules jobs, fetches pages politely, extracts fields, validates them and stores records. The dashboard reads the database and shows jobs, data, trends, schedules and system status. See `docs/ARCHITECTURE.md`.

## Add a source

1. Check the site's terms of service and robots.txt, and prefer an official API or feed if one exists.
2. Create `recipes/<name>.yaml` (start URLs, item selector, fields, required fields, schedule, rate limit). An example will be added at M2.
3. Save a page as a fixture under `tests/fixtures/<name>/` and add a test.
4. The worker picks up the recipe on its next start.

## Responsible use

This tool sends requests to other people's websites. Only scrape sources you are allowed to, respect robots.txt and terms of service, keep rates low, identify the crawler with a real contact address, and stop if a site blocks you.

## Project layout

```text
WebScrapper/
  README.md        this file
  CLAUDE.md        guidance for Claude Code sessions in this repo
  STATUS.md        where the build stands
  .gitignore
  .env.example     names of environment variables (no values)
  pyproject.toml   package metadata and tool settings (pytest, ruff, mypy)
  uv.lock          pinned dependency versions
  docs/
    ARCHITECTURE.md
    DECISIONS.md
  src/webscrapper/
    db.py          open SQLite in WAL mode; apply migrations
    migrations/    numbered SQL files (0001_init.sql, ...), applied in order
  tests/
```

The database schema is changed only by adding a new numbered file to `src/webscrapper/migrations/`. The applied version is kept in SQLite's `PRAGMA user_version`.

## Docs

- `docs/ARCHITECTURE.md`: how the system is put together
- `docs/DECISIONS.md`: why things are the way they are
- `STATUS.md`: where the build stands

The plan and build instructions live in the guide folder: `G:\My Drive\Obsidian\16 - Personal Projects\WebScrapper`.
