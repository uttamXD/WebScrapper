# STATUS

**Updated:** 2026-12-10

## Where we are

- Last milestone completed: v1 acceptance check (2026-12-10). v1 is done: M0 to M10 and all five v1 checks passed.
- Check 4 (D-009 budget), re-measured on mains power: seeded year of use worst p95 24.4 ms (`/trends`), largest page 27.4 KB; real database worst p95 5.0 ms. The earlier 55 to 75 ms `/trends` reading came from the battery-powered, busy laptop.
- The v1 check's changes (T-031, T-032, `wikipedia-nepal-mountains`) are uncommitted until the user approves the commit; `9d85980` is local, not pushed.

## Next action

Commit and push the v1 check work (user's approval), then pick the first item from the guide's `Backlog After v1.md` with the user.

## Open questions for the user

- What to republish from the NTB pages (footer "All rights reserved", no terms page) stays the user's call; live runs were approved 2026-12-09.
- Still open for review from M8: T-022 (Trends in plain SQL, no DuckDB) and T-023 (the dashboard inserts run-now/pause/resume request rows).
- The guide's Dashboard Pages note and Build Order step 8 still say Trends uses DuckDB; changing them is the user's call.

## Half-done work

None. Department of Tourism (`tourismdepartment.gov.np/pages/trekking-routes/`) was a candidate source; its robots.txt request timed out on connect (2026-12-09), so it was not retried or checked.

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
- The database in `data/` still lists books-toscrape and quotes-js (they left `recipes/`). Run now on them makes a dead job ("recipe ... is no longer in recipes") and a notification. Their data stays.
- Stopping with `webscrapper.start` can take up to 5 s (the worker's poll) or the length of a fetch in progress; after 30 s a child is killed.
- The worker reads recipes only at startup; restart it after changing `recipes/`. Its heartbeat is not updated during a job, so the dashboard shows "busy" rather than "alive" during a long job.
- The dashboard has not been looked at in a real browser by Claude (pages, the SVG chart and the buttons are checked through HTTP only); the htmx 10 s refresh is tested only by its server side (`HX-Request` returns the page body).
- The first Data by topic view after the dashboard starts counts every record (about 210 ms on a year of data); later views count only new records. If the database is replaced by one with the same or a higher highest record id (an unusual restore), restart the dashboard so the counts and keyword cache start over.
- Runs from before M8 have no `records_kept`; Trends lists them as uncounted runs.
- Buttons on Schedules and quotas are carried out only while the worker runs, and only between jobs.
- Tests print one warning: Starlette deprecates `httpx` for its TestClient in favour of `httpx2`. Harmless for now.
- Text extraction joins element boundaries with a space, so a link followed by punctuation reads "Khumbu , Nepal ."; changing it would change the content hash of existing records.
- Trends' word counts read only text values; list values (`all: true`) are not counted.
- Only `detail` links are kept to the start URLs' hosts; `follow` (next-page) links are not checked that way.
- `data/` holds the output of the 2026-12-08 and 2026-12-09 runs (schema version 3) and `data/backups/`; it is git-ignored.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 284 passed (real-Chromium tests included) | 2026-12-10 |
| Dashboard budget, mains power (v1 check 4) | `uv run python scripts/measure_dashboard.py` (and `--data-dir data`) | all within D-009: worst p95 24.4 ms seeded, 5.0 ms real | 2026-12-10 |
| Start command | `webscrapper.start` started by a harness, stopped with Ctrl+Break | dashboard 200, worker logged "worker stopped", exit 0 in 2.3 s, no process left | 2026-12-09 |
| v1 check 1 and 3: new recipe from Run now | `webscrapper.start` + Run now for `wikipedia-nepal-mountains`, 4 runs | runs 16 to 19 ok, 129 records then 0 new, fill 96%; `rate limit: waiting 1.6s ...` in logs | 2026-12-09 |
| Dashboard budget, real data (v1 check) | `uv run python scripts/measure_dashboard.py --data-dir data` | all within D-009 after T-032: worst p95 32.1 ms | 2026-12-09 |
| Live runs, NTB and Wikipedia (M10) | `webscrapper.start` + Run now, twice each | runs 10 to 15 all ok, 1 page each: permits 15 rows, park fees 20, peaks 21 (fill 88%); second round 0 new | 2026-12-09 |
| Live runs, Wikivoyage (M10) | `webscrapper.start` + Run now, twice | runs 8 and 9 ok: 13 pages, 12 treks, fill 88%; 12 then 0 new | 2026-12-09 |
| Restart (M10) | machine restarted, `python -m webscrapper.start` | 4 sources synced; dashboard showed runs 14 and 15 (user's screenshot) | 2026-12-09 |
| Forced degraded run | scratch recipe with a broken `name` selector, Run now | run degraded, banner on `/` with the reason; toast sent; the user confirmed it appeared | 2026-12-09 |
| Backup and restore | `webscrapper.backup`, copy to scratch, `PRAGMA integrity_check` | ok; 150 records and 7 runs, same as the original | 2026-12-09 |
| Dashboard budget after the banner | `uv run python scripts/measure_dashboard.py` | worst p95 15.9 ms (/trends), all within D-009 | 2026-12-09 |
| Re-extract old snapshots (M9b) | `webscrapper.run recipes/books-toscrape.yaml --from-snapshots data/raw/books-toscrape/2026-12-08 --data-dir <scratch>` | run ok, 100 records from 5 snapshots, fill 100% | 2026-12-09 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-10 |
| Types | `uv run mypy src` | no issues in 20 files | 2026-12-10 |
| Dashboard budget | `uv run python scripts/measure_dashboard.py` (and `--data-dir data`) | all within D-009 at M8: worst p95 39.4 ms seeded, 8.4 ms real | 2026-12-09 |
| Live browser run | worker + Run now for quotes-js | 5 pages rendered, ok, 50 new quotes, fill 100% | 2026-12-09 |
| No leftover browser | `tasklist /FI "IMAGENAME eq chrome-headless-shell.exe"` | 3 while the worker ran, 0 after Ctrl+Break | 2026-12-09 |
| Live run (static) | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | 5 pages, run ok, fill rate 100%, exit 0 | 2026-12-08 |
