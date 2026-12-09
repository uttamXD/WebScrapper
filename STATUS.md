# STATUS

**Updated:** 2026-12-09

## Where we are

- Last milestone completed: M9 JavaScript source support
- Current milestone: M10 Hardening
- State: not started; waiting for the user's "continue". M9 committed and pushed

## Next action

Start M10: ask D-011 (hosting and service model), D-012 (alert channel) and D-013 (three to five approved sources of different shapes) in one batch, then add each source with a recipe, fixture and guide note.

## Open questions for the user

- M10 needs D-011, D-012 and D-013.
- Still open for review from M8: T-022 (Trends in plain SQL, no DuckDB) and T-023 (the dashboard inserts run-now/pause/resume request rows).
- The guide's Dashboard Pages note and Build Order step 8 still say Trends uses DuckDB; changing them is the user's call.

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
- A browser page's own scripts and XHR requests are not checked against robots.txt or the rate limit; only the page loads are (T-025).
- Headless Chromium lives in `%LOCALAPPDATA%\ms-playwright` (287 MB); `uv sync` does not install it, `uv run playwright install chromium --only-shell` does. Without it, browser recipes fail with that command in the error. Two tests are skipped when it is missing.
- `recipes/quotes-js.yaml` is scheduled daily at 06:30 local time, so a running worker now scrapes quotes.toscrape.com/js too.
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
| Tests | `uv run pytest` | 235 passed (real-Chromium tests included) | 2026-12-09 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-09 |
| Types | `uv run mypy src` | no issues in 17 files | 2026-12-09 |
| Dashboard budget | `uv run python scripts/measure_dashboard.py` (and `--data-dir data`) | all within D-009 at M8: worst p95 39.4 ms seeded, 8.4 ms real | 2026-12-09 |
| Live browser run | worker + Run now for quotes-js | 5 pages rendered, ok, 50 new quotes, fill 100% | 2026-12-09 |
| No leftover browser | `tasklist /FI "IMAGENAME eq chrome-headless-shell.exe"` | 3 while the worker ran, 0 after Ctrl+Break | 2026-12-09 |
| Live run (static) | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | 5 pages, run ok, fill rate 100%, exit 0 | 2026-12-08 |
