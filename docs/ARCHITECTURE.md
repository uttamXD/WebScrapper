# Architecture

WebScrapper runs as two processes that share one SQLite database (WAL mode). `python -m webscrapper.start` starts and stops both together. The **worker** is the only process that fetches pages and writes scraped data: runs are started by the user with Run now on the dashboard (D-011), the queue (a SQLite table) handles retries, backoff and dead-lettering, the fetcher uses httpx (Playwright only for JavaScript sources) with per-domain rate limits and robots.txt checks, and extraction, validation and deduplication turn pages into records. Raw HTML snapshots and JSONL/CSV exports are written to disk next to the database.

The **dashboard** (FastAPI, Jinja2, htmx) reads SQLite and shows five pages: Jobs and logs, Data by topic, Trends, Schedules and quotas, and System status. For actions such as run-now or pause it writes a request row that the worker picks up; it never writes scraped data.

The design is owned by the guide folder (`G:\My Drive\Obsidian\16 - Personal Projects\WebScrapper\03 - Architecture`), which is the source of truth. This file summarizes the running system and is updated only when its shape changes.

```mermaid
flowchart TD
    REC["Source recipes (YAML files)"]

    subgraph WORKER["Worker process"]
        direction LR
        REQ["Run now requests"] --> QUE["Job queue (SQLite table)"]
        QUE --> FET["Fetch (httpx, Playwright for JS)"]
        FET --> EXTR["Extract (selectolax)"]
        EXTR --> VAL["Validate, dedupe, degraded flag"]
    end

    subgraph STORE["Storage on disk"]
        RAW["Raw HTML snapshots"]
        DB[("SQLite WAL")]
        EXP["JSONL and CSV exports"]
    end

    subgraph DASHP["Dashboard process: FastAPI, Jinja2, htmx"]
        ANA["Analysis queries"]
        PAGES["Five dashboard pages"]
    end

    PAGES -->|Run now, pause| REQ
    REC -->|fields and selectors| EXTR
    FET -->|raw HTML| RAW
    VAL -->|records| DB
    DB --> EXP
    DB -->|reads| ANA
    ANA --> PAGES
```

## Current state (M10, in progress)

Built: the worker process (`python -m webscrapper.worker`) with scheduler, queue and job loop, and the path from recipe to validated, stored records, which can also be run by hand with `python -m webscrapper.run`. Each run ends `ok`, `degraded` or `failed`, with `runs.fill_rate` and `runs.records_kept` set and a summary line in `logs`. The dashboard process (`python -m webscrapper.dashboard`, 127.0.0.1:8765) has all five pages. Pages open SQLite read-only (`mode=ro`) on each request. The one write is the run-now / pause / resume control: it inserts a row into `requests` through a connection that SQLite's authorizer limits to that insert, and the worker carries the request out between jobs. Recipes with `render: browser` load pages in one shared headless Chromium (Playwright), with the same robots.txt check, rate limit, User-Agent, retries and block handling as HTTP pages. Alerts (D-012): every page shows a banner for sources whose last finished run failed or was degraded, and the worker shows a Windows notification (`notify.py`) when a run is degraded or a job gives up or is blocked. `start.py` runs both processes from one command; `backup.py` writes a checked `VACUUM INTO` copy. The APScheduler code is still in the worker but no recipe has a `schedule`.

| Module | Job |
| --- | --- |
| `recipe.py` | Load and validate `recipes/*.yaml` |
| `fetch.py` | `Fetcher`: contact User-Agent, robots.txt, per-host rate limit, retries with backoff and `Retry-After`, blocks (403, challenge page, repeated 429) stop that host; with `render=`, pages are loaded by the browser instead of HTTP |
| `browser.py` | `BrowserPool`: one headless Chromium per process (Playwright async API on its own thread), started on first use, at most 1 page open, heavy resources skipped, closed on stop |
| `extract.py` | `fetch_pages` (next-page and detail links, the recipe's page limit) and `extract_records` (from detail pages only when the recipe has `detail`) |
| `storage.py` | Records with deduplication by content hash, raw snapshots with `.json` sidecars, JSONL/CSV exports |
| `validate.py` | Drops records missing a `require` field; fill rate; ok or degraded against global thresholds (`.env`) or the recipe's `validate:` override, with a plain-language reason |
| `pipeline.py` | One run: `run_recipe` (fetch) or `reextract` (from snapshots), then validate, store, export; a `jobs` and `runs` row each |
| `jobs.py` | The queue in the `jobs` table: enqueue, atomic claim, retry or dead, pause on block, stuck-job recovery, heartbeat, and the dashboard's run-now / pause / resume requests |
| `worker.py` | Worker process: syncs sources from `recipes/`, loop that handles requests then runs one job at a time, logs to `logs` and raises alerts; APScheduler cron jobs only for a recipe with a `schedule` (none, D-011) |
| `notify.py` | Windows toast through Windows PowerShell, text passed by environment variables (T-028) |
| `start.py` | Starts the worker and the dashboard, stops both on Ctrl+C or when one exits (T-029) |
| `backup.py` | `VACUUM INTO` backup plus `PRAGMA integrity_check` of the copy (T-030) |
| `db.py` | WAL connection, transactions, numbered SQL migrations |
| `dashboard/app.py` | FastAPI app: `/` Jobs and logs, `/data` Data by topic, `/trends` Trends, `/schedules` Schedules and quotas (plus `POST /schedules/{name}/{action}`), `/status` System status, `/static` (vendored htmx), `/exports` (export files); read-only connection per request; htmx requests get the page body only |
| `dashboard/queries.py` | Queries behind Jobs and logs, Data by topic, Schedules and System status, the alert banner, and display formatting |
| `dashboard/analysis.py` | Trends: records per day, new versus duplicate, keyword frequency per topic (plain SQL), the SVG bar chart's geometry, next-run times from cron |

Data directory (git-ignored, default `data/`):

```text
data/scraper.db
data/raw/<source>/<date>/<sha256>.html      page as fetched
data/raw/<source>/<date>/<sha256>.json      url, fetched_at, run_id, seq, kind (list or detail)
data/exports/<topic>/<source>-<date>.jsonl  records first saved on <date> (UTC), one JSON object each
data/exports/<topic>/<source>-<date>.csv    same records, fields as columns, UTF-8 with BOM
data/backups/scraper-<yyyymmdd-hhmmss>.db   checked backups from webscrapper.backup (UTC time)
```
