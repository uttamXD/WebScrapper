# STATUS

**Updated:** 2026-12-08

## Where we are

- Last milestone completed: M5 Queue, scheduler and worker
- Current milestone: M6 Validation and degraded runs
- State: not started; waiting for the user's "continue"

## Next action

Show the user real fill rates from earlier runs (the `data/` runs and a broken-selector run), propose a fill-rate definition (logged Tier B), then ask D-007 (degraded-run thresholds) before writing the validation code test-first.

## Open questions for the user

- D-007: degraded-run thresholds (due at M6, after showing real fill rates)

## Half-done work

none

## Known issues

- uv's install folder (`%APPDATA%\Python\Python314\Scripts`) is not on PATH; use `python -m uv` until it is added. In VS Code's terminal with `.venv` activated, run tools directly (`pytest`, `python -m webscrapper.worker`).
- The `claude` CLI is not on PATH on this machine (sessions run from the VS Code extension), so `--add-dir` could not be checked. See the guide's `07 - Build Flow\Repo Location.md`.
- The three workflow skills were copied to the guide folder's `.claude/skills/`. Sessions started from this repo may not list them; read them from there if needed.
- books.toscrape.com listing titles are truncated; full titles need `get: attr` (in the guide's Backlog After v1).
- A run that fails part-way (block, retries exhausted, robots.txt) keeps no records or snapshots from pages it had already fetched.
- Records from a run with a broken selector stay in the database next to the corrected ones (different content hash). M6 flags such runs; nothing removes their records.
- The worker reads recipes only at startup; restart it after changing `recipes/`. Its heartbeat is not updated during a job (a job takes about 15 s for 5 pages, longer with retries).
- `data/` holds the output of the 2026-12-08 manual runs; it is git-ignored and safe to delete.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 142 passed | 2026-12-08 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-08 |
| Types | `uv run mypy src` | no issues in 10 files | 2026-12-08 |
| Worker demo | worker with a `* * * * *` recipe copy | 2 scheduled runs a minute apart, both ok; killed mid-run, restarted, job requeued and done on attempt 2; 100 records, no duplicates; no leftover processes | 2026-12-08 |
