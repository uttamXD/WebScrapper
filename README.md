# WebScrapper

A self-hosted service that scrapes topic-specific data from websites you approve, when you start a run, using small YAML recipes. It stores records with metadata in SQLite, writes readable JSONL and CSV exports, runs basic analysis, and serves a minimal dashboard.

**Status:** v1 built (M0 to M10 done); the v1 acceptance check is in progress.

## Quickstart

Only commands that have been run successfully are listed here.

Prerequisites: Python 3.12 or newer, git, and [uv](https://docs.astral.sh/uv/). uv was installed with `python -m pip install --user uv`; if `uv` is not recognized, add `%APPDATA%\Python\Python314\Scripts` to your PATH or use `python -m uv` instead.

```powershell
# get the code
git clone https://github.com/uttamXD/WebScrapper.git
cd WebScrapper

# install (creates .venv with the dev tools)
uv sync

# run the tests, lint and type check
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy src

# one-time setup for recipes with render: browser: download headless Chromium (~290 MB, per user)
uv run playwright install chromium --only-shell

# one-time setup: put your contact (URL or mailto:) in .env; it goes in the User-Agent
copy .env.example .env   # then fill in WEBSCRAPPER_CONTACT

# everyday use: start the worker and the dashboard together, open http://127.0.0.1:8765,
# and start runs with Run now on "Schedules and quotas". Ctrl+C stops both.
uv run python -m webscrapper.start

# back up the database (safe while the worker runs); the copy is checked before it is kept
uv run python -m webscrapper.backup

# run one recipe once, without the worker (live requests, up to its max_pages): saves to
# data/, prints records as JSON lines
uv run python -m webscrapper.run recipes/wikivoyage-nepal-treks.yaml

# re-extract from saved pages without fetching (e.g. after fixing a selector)
uv run python -m webscrapper.run recipes/wikivoyage-nepal-treks.yaml --from-snapshots data/raw/wikivoyage-nepal-treks/<date>

# the worker or the dashboard on its own (webscrapper.start runs both)
uv run python -m webscrapper.worker
uv run python -m webscrapper.dashboard

# a site blocked us and the source was paused: after checking the site, resume it
uv run python -m webscrapper.worker --enable wikivoyage-nepal-treks

# check the dashboard pages against the performance budget (D-009)
uv run python scripts/measure_dashboard.py
```

## How it works

Two processes share one SQLite database; `webscrapper.start` starts and stops them together. Runs start when you ask (Run now on the dashboard); nothing runs on a timer. The worker queues jobs, fetches pages politely, extracts fields, validates them and stores records. The dashboard reads the database and shows jobs, data, trends, schedules and system status. See `docs/ARCHITECTURE.md`.

### Where the data goes

Everything a run produces stays under `data/` (git-ignored):

- `data/scraper.db`: the SQLite database (sources, jobs, runs, records, logs). Each record has its source, topic, source URL, fetch time (UTC), run ID and content hash, plus the recipe's fields.
- `data/exports/<topic>/<source>-<date>.jsonl` and `.csv`: the records first saved that day, one file pair per source and day. CSV is UTF-8 with a BOM, so Excel opens it correctly.
- `data/raw/<source>/<date>/`: each fetched page as `.html` with a `.json` sidecar (URL, fetch time, run ID, page order), for re-extraction with `--from-snapshots`.
- `data/backups/`: database backups from `webscrapper.backup`.

### Sources in `recipes/`

All are Nepal trekking sources (D-013), each approved by the user, with a fixture and tests:

| Recipe | Page | Licence or terms |
| --- | --- | --- |
| `wikivoyage-nepal-treks` | Wikivoyage "Trekking in Nepal" and each trek it lists | CC BY-SA 4.0: credit and share alike |
| `wikipedia-nepal-trekking-peaks` | Wikipedia "Trekking peak", Nepal tables | CC BY-SA 4.0 |
| `wikipedia-nepal-mountains` | Wikipedia "List of mountains in Nepal" | CC BY-SA 4.0 |
| `ntb-trekking-permits` | Nepal Tourism Board, trekking permit fees | "All rights reserved", no terms page: facts only, republishing is your call |
| `ntb-park-entry-fees` | Nepal Tourism Board, park entry fees | as above |

`tests/fixtures/books-toscrape/` and `tests/fixtures/quotes-js/` hold two demo recipes used only by the tests.

## Add a source

1. Check the site's terms of service and robots.txt, and prefer an official API or feed if one exists.
2. Create `recipes/<name>.yaml` (start URLs, item selector, fields, required fields, rate limit). Copy `recipes/wikivoyage-nepal-treks.yaml` (a list page and the pages it links to) or `recipes/ntb-park-entry-fees.yaml` (rows of one table) as a starting point. Each field has a CSS selector and `get: text`, `href` (made absolute), `datetime` (ISO-8601) or `attr` with `attr: <name>` for any attribute, as written (for example `{ css: "h3 a", get: attr, attr: title }` for a full title the link text cuts short); a missing attribute is empty. Unknown keys are errors, so typos are caught. Field names may not reuse the metadata column names (`id`, `run_id`, `source`, `topic`, `source_url`, `fetched_at`, `content_hash`). List in `require` the fields every record must have: a record missing one is not saved. If the source's optional fields are often empty, or it can legitimately return nothing, relax the checks for it with `validate: { min_fill_rate: 0.6, min_records: 0 }` (either key may be left out).
   Pages: `follow` names the next-page link. When each item's data sits on its own page (a trek, a product), add `detail: { css: ... }` naming the links to those pages: each one is fetched, `item` and `fields` are applied there, and the list pages themselves give no records. Detail links to another site than the start URLs are skipped and logged. `max_pages` (default 5, at most 50) caps the pages per run, list and detail pages together. A field with `all: true` keeps every match in order as a list, for example itinerary stages; JSONL holds it as an array, CSV joins it with ` | `. See `recipes/wikivoyage-nepal-treks.yaml`.
   Set `render: browser` only if the data appears nowhere but the rendered page: first look in the page source and in the browser's Network tab (Fetch/XHR) for the data or a JSON endpoint. Browser recipes load each page in headless Chromium, one page at a time, with the same robots.txt check, rate limit and User-Agent; stylesheets, images and fonts are not downloaded. See `tests/fixtures/quotes-js/recipe.yaml`.
3. Save a page as a fixture under `tests/fixtures/<name>/` and add a test.
4. Try it once with `uv run python -m webscrapper.run recipes/<name>.yaml`.
5. Restart `webscrapper.start` (recipes are read at startup); the source appears on Schedules and quotas, ready for Run now. (A recipe may still carry a cron `schedule`, which the worker honours while it runs, but runs are manual by design, D-011.)

## What a run does

1. Reads robots.txt for each site once; if it forbids a URL (or cannot be read because of a server error), the run fails without requesting it.
2. Waits between requests to the same site according to `rate_limit.per_domain_rps` (or the site's `Crawl-delay`, if slower), and logs each wait (`rate limit: waiting 1.6s before the next request to ...`).
3. Retries server errors, timeouts and HTTP 429 up to 3 times, waiting longer each time and honouring `Retry-After`; each retry is logged (`retry 1/3 for ... after HTTP 503; waiting 2.3s`).
4. Stops requesting a site for the rest of the run on HTTP 403, a challenge page, or a 429 that will not go away. It never tries to get around a block.
5. Validates the records, so a layout change cannot pass as a success. The run ends `ok`, `degraded` or `failed` (fetch or other error). It is `degraded` when:
   - a record is missing a `require` field (that record is dropped, not saved or exported);
   - the fill rate is under the minimum (default 0.8). Fill rate is the share of non-empty values among all records' recipe fields, counting every record extracted, including duplicates and dropped ones;
   - fewer records than the minimum (default 1) were kept.

   The reason goes to the `logs` table in plain words, for example `run degraded: 20 of 20 records dropped for missing a required field (price: 20); ...`. Raw pages are still saved, so after fixing the recipe you can re-extract them with `--from-snapshots`. Set the global minimums with `WEBSCRAPPER_MIN_FILL_RATE` and `WEBSCRAPPER_MIN_RECORDS` in `.env`; a recipe's `validate:` block overrides them for that source.

### The worker

`python -m webscrapper.worker` loads every recipe in `recipes/` at startup and runs the jobs you queue with Run now, one at a time. Every step goes to the `logs` table and to the terminal. A failed job is retried after 5 and then 15 minutes, and is marked `dead` after the third failure. If a site blocks us, the job is `dead` and the source is paused until you resume it with `--enable`. Ctrl+Break (or a service manager's stop signal) stops it like Ctrl+C and closes the browser, if one was started. If the worker is killed mid-run, the job is picked up again after 10 minutes (`--stuck-after`) when the worker next runs, without duplicating records. A degraded run is not retried; its job is done and the reason is logged as a warning. Restart the worker after adding or changing a recipe.

Exit codes of `python -m webscrapper.run`: `0` ok, `2` bad input (recipe, contact, threshold, snapshot folder), `3` blocked by the site, `4` fetch failed (retries used up, robots.txt, other HTTP error), `5` degraded (the run finished but failed validation). Failed and degraded runs are recorded in the database with the reason.

## Read the dashboard

`python -m webscrapper.dashboard` serves the dashboard at http://127.0.0.1:8765 (`--port` to change the port, `--data-dir` if your data is not in `data/`). It is reachable from this computer only and has no login. It reads the database and never changes scraped data, so it is safe to leave open while the worker runs. Times are UTC. If it says the database is from an older version, start the worker once: the worker upgrades the database, the dashboard cannot.

- **Jobs and logs** (`/`): the last 50 runs, failed and degraded first, with status, start time, duration, pages, new records, fill rate and the run's last log line (for a degraded run, the reason). Below them, the last 50 log lines.
- **Data by topic** (`/data`): records per topic and per source, each source's newest record and last run, links to its latest JSONL and CSV exports, and the 20 newest records. Filter by topic with the links at the top.
- **Trends** (`/trends`): for the last 30 days, a bar chart of records stored per day (hover a bar for its number), a table of new versus duplicate records per day (duplicates are records a run found that were already stored), and the most frequent words per topic. Filter by topic.
- **Schedules and quotas** (`/schedules`): each source's schedule, next run, pending job, last run and rate limit, with **Run now**, **Pause** and **Resume** buttons. A button only leaves a request; the worker carries it out within a few seconds, between jobs, and it appears in the log. Pause is the same as the pause after a block: no scheduled or manual runs until you resume (here or with `--enable`). Run now does nothing for a paused source, or one with a run already queued; the page says why.
- **System status** (`/status`): whether the worker is alive (from its heartbeat; the heartbeat pauses while a job runs), the queue by status, the database size and the free disk space.

Jobs and logs, Schedules and System status refresh every 10 seconds; Data by topic and Trends do not.

### Alerts

Every page shows a red banner for each source whose last finished run failed or was degraded, with the reason and a link to the run; it goes away when that source's next run is `ok`. The worker also shows a Windows notification when a run is degraded, when a job gives up after its last retry, and when a site blocks a source. A failed attempt that will be retried shows in the banner only. Notifications go through Windows PowerShell, which comes with Windows; nothing leaves this computer (D-012).

## Back up and restore

`python -m webscrapper.backup` writes `data/backups/scraper-<UTC time>.db` with SQLite's `VACUUM INTO`, which is safe while the worker is writing (a plain file copy of a live database is not), then opens the copy and runs `PRAGMA integrity_check`; it exits with code 1 if the check fails. `--to <folder>` writes elsewhere, for example another drive. Raw pages and exports in `data/raw/` and `data/exports/` are plain files: copy them as they are.

To restore: stop `webscrapper.start`, copy the backup to `data/scraper.db`, delete `data/scraper.db-wal` and `data/scraper.db-shm` if they exist, and start again.

## Responsible use

This tool sends requests to other people's websites. Only scrape sources you are allowed to, respect robots.txt and terms of service, keep rates low, identify the crawler with a real contact address, and stop if a site blocks you.

## Project layout

```text
WebScrapper/
  README.md        this file
  CLAUDE.md        guidance for Claude Code sessions in this repo
  STATUS.md        where the build stands
  .gitignore
  .env.example     names of environment variables (no values)
  pyproject.toml   package metadata and tool settings (pytest, ruff, mypy)
  uv.lock          pinned dependency versions
  docs/
    ARCHITECTURE.md
    DECISIONS.md
  recipes/         one YAML file per source
  src/webscrapper/
    db.py          open SQLite in WAL mode; apply migrations
    migrations/    numbered SQL files (0001_init.sql, ...), applied in order
    recipe.py      recipe model and loader (Pydantic), with readable errors
    fetch.py       polite fetching: User-Agent, robots.txt, rate limit, retries, blocks
    browser.py     shared headless Chromium for render: browser recipes (Playwright)
    extract.py     item and field extraction (selectolax), next-page and detail-page following
    storage.py     records (deduplicated), raw snapshots, JSONL/CSV exports
    validate.py    required fields, fill rate and thresholds: is a run ok or degraded
    pipeline.py    one run: fetch or re-extract, validate, then store and export
    run.py         command line for one run
    jobs.py        the job queue: enqueue, claim, retry, dead, stuck-job recovery
    worker.py      the worker process: job loop, heartbeat and alerts (scheduler unused, D-011)
    notify.py      Windows notifications for failed and degraded runs (PowerShell)
    start.py       starts and stops the worker and the dashboard together
    backup.py      checked VACUUM INTO backup of the database
    dashboard/     the dashboard process: app.py (routes, read-only DB, request rows),
                   queries.py, analysis.py (Trends), templates/ (Jinja2), static/ (htmx)
  scripts/
    measure_dashboard.py   page weight and response time against the D-009 budget
  data/            git-ignored: scraper.db, raw/, exports/, backups/ (see docs/ARCHITECTURE.md)
  tests/
    fixtures/<source>/   saved pages (and recipes of test-only sources); tests never touch the network
```

The database schema is changed only by adding a new numbered file to `src/webscrapper/migrations/`. The applied version is kept in SQLite's `PRAGMA user_version`.

## Docs

- `docs/ARCHITECTURE.md`: how the system is put together
- `docs/DECISIONS.md`: why things are the way they are
- `STATUS.md`: where the build stands

The plan and build instructions live in the guide folder: `G:\My Drive\Obsidian\16 - Personal Projects\WebScrapper`.
