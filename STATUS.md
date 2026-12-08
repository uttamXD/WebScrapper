# STATUS

**Updated:** 2026-12-08

## Where we are

- Last milestone completed: M6 Validation and degraded runs
- Current milestone: M7 Dashboard v0
- State: not started; waiting for the user's "continue" (M6 is not committed yet; ask first)

## Next action

Ask D-008 (dashboard access; default localhost only, no login), then build the FastAPI Jobs and logs and System status pages test-first, and measure them before proposing D-009.

## Open questions for the user

- D-008: dashboard access (due at M7)
- Optional: add a line on the recipe `validate:` block to the guide's `Source Recipes Guide` (plan note, needs the user's say-so)

## Half-done work

none

## Known issues

- uv's install folder (`%APPDATA%\Python\Python314\Scripts`) is not on PATH; use `python -m uv` until it is added. In VS Code's terminal with `.venv` activated, run tools directly (`pytest`, `python -m webscrapper.worker`).
- The `claude` CLI is not on PATH on this machine (sessions run from the VS Code extension), so `--add-dir` could not be checked. See the guide's `07 - Build Flow\Repo Location.md`.
- The three workflow skills were copied to the guide folder's `.claude/skills/`. Sessions started from this repo may not list them; read them from there if needed.
- books.toscrape.com listing titles are truncated; full titles need `get: attr` (in the guide's Backlog After v1).
- A run that fails part-way (block, retries exhausted, robots.txt) keeps no records or snapshots from pages it had already fetched.
- Records saved before M6 by a run with a broken selector stay in the database; from M6 on, records missing a required field are not saved, but a broken optional field still saves records with that field empty (the run is flagged degraded).
- Runs from before M6 have no `fill_rate` (NULL).
- The worker reads recipes only at startup; restart it after changing `recipes/`. Its heartbeat is not updated during a job (a job takes about 15 s for 5 pages, longer with retries).
- `data/` holds the output of the 2026-12-08 manual runs; it is git-ignored and safe to delete.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 170 passed | 2026-12-08 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-08 |
| Types | `uv run mypy src` | no issues in 11 files | 2026-12-08 |
| Live run | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | 5 pages, run ok, fill rate 100%, exit 0 | 2026-12-08 |
| Degraded demo | re-extract real snapshots with a recipe whose price and availability selectors are broken | run degraded, fill 50%, 100 records dropped, reason in `logs`, exit 5 | 2026-12-08 |
