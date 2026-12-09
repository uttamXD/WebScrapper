# STATUS

**Updated:** 2026-12-09

## Where we are

- Last milestone completed: M9b Recipe features for detail pages (2026-12-09; committed and pushed as `c393031`)
- Current milestone: M10 Hardening
- State: in progress, uncommitted (the user commits with the rest later). Built and verified: D-011 (no recipe has a `schedule`; `python -m webscrapper.start` runs and stops both processes), D-012 (banner on every page; Windows toast from the worker), backup (`python -m webscrapper.backup`), README/ARCHITECTURE/DECISIONS (D-021, T-028 to T-030). Four sources are live in `recipes/` (Wikivoyage, NTB trekking permits, NTB park entry fees, Wikipedia trekking peaks), each with two `ok` Run-now runs. Only the restart check is left, and it needs the user.

## Next action

User: restart the machine, run `uv run python -m webscrapper.start`, and confirm the dashboard shows earlier data. Then close M10 (tick Build Order, Project Log entry, STATUS) and run the v1 acceptance check.

## Open questions for the user

- What to republish from the NTB pages (footer "All rights reserved", no terms page) stays the user's call; live runs were approved 2026-12-09.
- Confirm the Windows notification appeared for the forced degraded run (2026-12-09 10:21 UTC, "WebScrapper: wikivoyage-nepal-treks degraded"); Claude cannot see the screen.
- Restart acceptance: after a machine restart, run `uv run python -m webscrapper.start` and check the dashboard still shows earlier data (needs the user's restart).
- Still open for review from M8: T-022 (Trends in plain SQL, no DuckDB) and T-023 (the dashboard inserts run-now/pause/resume request rows).
- The guide's Dashboard Pages note and Build Order step 8 still say Trends uses DuckDB; changing them is the user's call.

## Half-done work

M10: only the restart acceptance check (needs the user). Department of Tourism (`tourismdepartment.gov.np/pages/trekking-routes/`) was also a candidate; its robots.txt request timed out on connect (2026-12-09), so it was not retried or checked.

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
| Tests | `uv run pytest` | 280 passed (real-Chromium tests included), after moving the three recipes to `recipes/` | 2026-12-09 |
| Start command | `webscrapper.start` started by a harness, stopped with Ctrl+Break | dashboard 200, worker logged "worker stopped", exit 0 in 2.3 s, no process left | 2026-12-09 |
| Live runs, NTB and Wikipedia (M10) | `webscrapper.start` + Run now, twice each | runs 10 to 15 all ok, 1 page each: permits 15 rows, park fees 20, peaks 21 (fill 88%); second round 0 new | 2026-12-09 |
| Live runs, Wikivoyage (M10) | `webscrapper.start` + Run now, twice | runs 8 and 9 ok: 13 pages, 12 treks, fill 88%; 12 then 0 new | 2026-12-09 |
| Forced degraded run | scratch recipe with a broken `name` selector, Run now | run degraded, banner on `/` with the reason; toast sent (user to confirm it was seen) | 2026-12-09 |
| Backup and restore | `webscrapper.backup`, copy to scratch, `PRAGMA integrity_check` | ok; 150 records and 7 runs, same as the original | 2026-12-09 |
| Dashboard budget after the banner | `uv run python scripts/measure_dashboard.py` | worst p95 15.9 ms (/trends), all within D-009 | 2026-12-09 |
| Re-extract old snapshots (M9b) | `webscrapper.run recipes/books-toscrape.yaml --from-snapshots data/raw/books-toscrape/2026-12-08 --data-dir <scratch>` | run ok, 100 records from 5 snapshots, fill 100% | 2026-12-09 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-09 |
| Types | `uv run mypy src` | no issues in 20 files | 2026-12-09 |
| Dashboard budget | `uv run python scripts/measure_dashboard.py` (and `--data-dir data`) | all within D-009 at M8: worst p95 39.4 ms seeded, 8.4 ms real | 2026-12-09 |
| Live browser run | worker + Run now for quotes-js | 5 pages rendered, ok, 50 new quotes, fill 100% | 2026-12-09 |
| No leftover browser | `tasklist /FI "IMAGENAME eq chrome-headless-shell.exe"` | 3 while the worker ran, 0 after Ctrl+Break | 2026-12-09 |
| Live run (static) | `uv run python -m webscrapper.run recipes/books-toscrape.yaml` | 5 pages, run ok, fill rate 100%, exit 0 | 2026-12-08 |
