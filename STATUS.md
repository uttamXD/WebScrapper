# STATUS

**Updated:** 2026-12-08

## Where we are

- Last milestone completed: M3 Storage and metadata
- Current milestone: M4 Politeness and resilience
- State: not started; waiting for the user's "continue"

## Next action

Write a failing test, with a fake clock, that requests to one domain are spaced per `rate_limit.per_domain_rps`; then replace the fixed wait in `extract.fetch_pages` with a per-domain token bucket. Then robots.txt, backoff with `Retry-After`, and the retry cap, all against `httpx.MockTransport`.

## Open questions for the user

none (M4 has no pre-registered decisions)

## Half-done work

none

## Known issues

- uv's install folder (`%APPDATA%\Python\Python314\Scripts`) is not on PATH; use `python -m uv` until it is added.
- The `claude` CLI is not on PATH on this machine (sessions run from the VS Code extension), so `--add-dir` could not be checked. See the guide's `07 - Build Flow\Repo Location.md`.
- The three workflow skills were copied to the guide folder's `.claude/skills/`. Sessions started from this repo may not list them; read them from there if needed.
- books.toscrape.com listing titles are truncated; full titles need `get: attr` (in the guide's Backlog After v1).
- `data/` holds the output of the 2026-12-08 manual runs (100 records); it is git-ignored and safe to delete.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 77 passed | 2026-12-08 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-08 |
| Types | `uv run mypy src` | no issues in 8 files | 2026-12-08 |
| Live run | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | 100 records from 5 pages, 100 new, exit 0 | 2026-12-08 |
| Re-extract | `... --from-snapshots data/raw/books-toscrape/2026-12-08` | 100 records from 5 snapshots, 0 new, exit 0 | 2026-12-08 |
