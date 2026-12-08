# STATUS

**Updated:** 2026-12-08

## Where we are

- Last milestone completed: M2 Recipe loader and one static source
- Current milestone: M3 Storage and metadata
- State: not started; waiting for the user's "continue"

## Next action

Write a failing test that a run's records go into `records` with source URL, fetched-at, topic, run ID, content hash and fields JSON, and that a second run adds zero rows; then implement storage on top of `db.py` and `extract.crawl`.

## Open questions for the user

none (M3 has no pre-registered decisions)

## Half-done work

none

## Known issues

- uv's install folder (`%APPDATA%\Python\Python314\Scripts`) is not on PATH; use `python -m uv` until it is added.
- The `claude` CLI is not on PATH on this machine (sessions run from the VS Code extension), so `--add-dir` could not be checked. See the guide's `07 - Build Flow\Repo Location.md`.
- The three workflow skills were copied to the guide folder's `.claude/skills/`. Sessions started from this repo may not list them; read them from there if needed.
- books.toscrape.com listing titles are truncated; full titles need `get: attr` (in the guide's Backlog After v1).

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 56 passed | 2026-12-08 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-08 |
| Types | `uv run mypy src` | no issues in 6 files | 2026-12-08 |
| Live run | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | 100 records from 5 pages, exit 0 | 2026-12-08 |
