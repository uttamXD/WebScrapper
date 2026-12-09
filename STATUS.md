# STATUS

**Updated:** 2026-12-09

## Where we are

- Last milestone completed: M8 Remaining pages and basic analysis
- Current milestone: M9 JavaScript source support
- State: not started; waiting for the user's "continue". M8 committed and pushed

## Next action

Start M9: ask D-010 (download Playwright's Chromium now or defer, and which approved JavaScript-rendered source to use) before installing anything, then build the Playwright fetcher behind `render: browser` test-first.

## Open questions for the user

- Review T-022 (Trends in plain SQL, no DuckDB) and T-023 (the dashboard inserts run-now/pause/resume request rows; schema migration 0003). Both were taken without asking, at the user's request.
- M9 needs D-010 answered before any browser download.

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
- The dashboard has not been looked at in a real browser by Claude (pages, the SVG chart and the buttons are checked through HTTP only); the htmx 10 s refresh is tested only by its server side (`HX-Request` returns the page body).
- The first Data by topic view after the dashboard starts counts every record (about 210 ms on a year of data); later views count only new records. If the database is replaced by one with the same or a higher highest record id (an unusual restore), restart the dashboard so the counts and keyword cache start over.
- Runs from before M8 have no `records_kept`; Trends lists them as uncounted runs.
- Buttons on Schedules and quotas are carried out only while the worker runs, and only between jobs.
- Tests print one warning: Starlette deprecates `httpx` for its TestClient in favour of `httpx2`. Harmless for now.
- `data/` holds the output of the 2026-12-08 and 2026-12-09 manual runs (schema now version 3); it is git-ignored and safe to delete.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 219 passed | 2026-12-09 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-09 |
| Types | `uv run mypy src` | no issues in 16 files | 2026-12-09 |
| Dashboard budget | `uv run python scripts/measure_dashboard.py` | seeded year: all six pages within D-009, worst p95 39.4 ms (/trends), largest 27.2 KB (/) | 2026-12-09 |
| Dashboard budget, real data | `uv run python scripts/measure_dashboard.py --data-dir data` | all within D-009, worst p95 8.4 ms (/schedules), largest 11.5 KB (/data) | 2026-12-09 |
| Live run-now | worker + dashboard, `POST /schedules/books-toscrape/run-now` | request handled in 4 s as job 6; 5 pages, ok, 100 kept, 0 new (all duplicates), fill 100% | 2026-12-09 |
