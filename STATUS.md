# STATUS

**Updated:** 2026-12-08

## Where we are

- Last milestone completed: M4 Politeness and resilience
- Current milestone: M5 Queue, scheduler and worker
- State: not started; user is testing M1 to M4 by hand; waiting for "continue"

## Next action

Write a failing test for atomic job claiming from the `jobs` table (`BEGIN IMMEDIATE`, queued and due, oldest first); then sources sync from `recipes/`, APScheduler enqueueing, and the worker loop with heartbeat and stuck-job recovery.

## Open questions for the user

none (M5 has no pre-registered decisions). APScheduler is a new dependency already named in the stack list.

## Half-done work

none

## Known issues

- uv's install folder (`%APPDATA%\Python\Python314\Scripts`) is not on PATH; use `python -m uv` until it is added.
- The `claude` CLI is not on PATH on this machine (sessions run from the VS Code extension), so `--add-dir` could not be checked. See the guide's `07 - Build Flow\Repo Location.md`.
- The three workflow skills were copied to the guide folder's `.claude/skills/`. Sessions started from this repo may not list them; read them from there if needed.
- books.toscrape.com listing titles are truncated; full titles need `get: attr` (in the guide's Backlog After v1).
- A run that fails part-way (block, retries exhausted, robots.txt) keeps no records or snapshots from pages it had already fetched.
- `data/` holds the output of the 2026-12-08 manual runs (100 records, 3 runs); it is git-ignored and safe to delete.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 108 passed | 2026-12-08 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-08 |
| Types | `uv run mypy src` | no issues in 8 files | 2026-12-08 |
| Live run | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | robots.txt 404 (no rules), 100 records from 5 pages, 11.7 s, exit 0 | 2026-12-08 |
