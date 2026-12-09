# STATUS

**Updated:** 2026-12-09

## Where we are

- Last milestone completed: M7 Dashboard v0
- Current milestone: M8 Remaining pages and basic analysis
- State: in progress. Code and tests done (219 passed, lint, format and mypy clean); all pages within D-009. Docs, guide ticks and the live run-now check remain

## Next action

Finish M8. The code is committed and pushed ("M8: three remaining pages, analysis, run-now and pause (in progress)"). Left to do:
1. Migrate the real `data/scraper.db` (still schema 2; the dashboard shows a "start the worker once" page until then). Starting the worker does it.
2. Run `uv run python scripts/measure_dashboard.py --data-dir data` on the real database.
3. Live check: start the worker and the dashboard, press Run now for books-toscrape, and see the run in Jobs and logs.
4. Write T-022 to T-024 in `docs/DECISIONS.md` (below), the README dashboard section and layout, the guide's Data Model note (`runs.records_kept`, `requests`), then tick Build Order and write the Project Log.

Decisions taken this session without asking, because the user said to go ahead without questions. Log them:
- T-022: Trends uses plain SQL, not DuckDB. DuckDB's SQLite reader downloads an extension from duckdb.org on first use (a network call to a host that is not a package registry, plus a ~20 MB dependency). DuckDB was not installed or tried.
- T-023: migration `0003_requests.sql` adds `runs.records_kept` (duplicates = kept - saved; NULL before M8), a `requests` table (run_now, pause, resume), and an index on `records.fetched_at`. The dashboard's one write route is `POST /schedules/{name}/{run-now|pause|resume}`. It writes through a connection whose SQLite authorizer allows reads, inserts into `requests` and reading `user_version`, and nothing else. It refuses a cross-site `Origin` and does not add a second request while one is pending. The worker carries out requests at the start of each loop and logs them (`jobs.handle_requests`). Pause and resume use `sources.enabled`, the same flag a block sets. Added `tzlocal` (already installed with APScheduler) for next-run times.
- T-024: measured before optimising. Data by topic was at 709 ms p95 and Trends at 236 ms. Now record counts per (topic, source) are kept up to date by counting only new ids (records are insert-only; recount if the highest id drops). Keyword counts per topic are cached until records change or the day changes. The text comes from SQLite `json_each`. After that the worst p95 is 39 ms (/trends); all six pages are within D-009 (see Last verified). Trends window: 30 days UTC; keywords use the newest 1000 records per topic, 3+ letter words, a small stop-word list, and skip URL values. Pages with no htmx refresh: Data by topic and Trends. A dashboard on an older schema shows a 503 asking to start the worker once.

## Open questions for the user

none. The DuckDB choice (T-022) and the dashboard writing request rows (T-023) were taken without asking, at the user's request; the user can review them.

## Half-done work

M8: see Next action, items 1 to 4. Possibly a dashboard process left listening on port 8790 from a check (`Get-NetTCPConnection -LocalPort 8790`); stop it if so.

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
| Tests | `uv run pytest` | 219 passed | 2026-12-09 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-09 |
| Types | `uv run mypy src` | no issues in 16 files | 2026-12-09 |
| Dashboard budget | `uv run python scripts/measure_dashboard.py` (seeded year) | all six pages within D-009; worst p95 39.4 ms (/trends), largest page 27.2 KB (/) | 2026-12-09 |
| Live run | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | 5 pages, run ok, fill rate 100%, exit 0 | 2026-12-08 |
