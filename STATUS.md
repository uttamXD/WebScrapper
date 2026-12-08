# STATUS

**Updated:** 2026-12-08

## Where we are

- Last milestone completed: M7 Dashboard v0
- Current milestone: M8 Remaining pages and basic analysis
- State: not started; waiting for the user's "continue" (M7 is not committed yet; ask first)

## Next action

Build the Data by topic, Trends and Schedules and quotas pages test-first. Before Trends, check how DuckDB reads SQLite (its extension may download on first use) and fall back to plain SQL if that is a problem. Run-now and pause need a request table the dashboard may write (a migration). Re-measure with `scripts/measure_dashboard.py` against D-009.

## Open questions for the user

none yet. M8 has no pre-registered decision. Adding DuckDB (a dependency, plus a possible extension download) and letting the dashboard write request rows are worth confirming when M8 starts.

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
- The worker reads recipes only at startup; restart it after changing `recipes/`. Its heartbeat is not updated during a job, so the dashboard shows "busy" rather than "alive" during a long job.
- The dashboard has not been looked at in a real browser by Claude; the htmx 10 s refresh is tested only by its server side (`HX-Request` returns the page body).
- Tests print one warning: Starlette deprecates `httpx` for its TestClient in favour of `httpx2`. Harmless for now.
- `data/` holds the output of the 2026-12-08 manual runs; it is git-ignored and safe to delete.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 184 passed | 2026-12-08 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-08 |
| Types | `uv run mypy src` | no issues in 15 files | 2026-12-08 |
| Dashboard budget | `uv run python scripts/measure_dashboard.py` (and `--data-dir data`) | all pages within D-009; worst p95 10.4 ms, largest page 26.4 KB | 2026-12-08 |
| Live run | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | 5 pages, run ok, fill rate 100%, exit 0 | 2026-12-08 |
