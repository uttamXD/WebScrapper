# Architecture

WebScrapper runs as two processes that share one SQLite database (WAL mode). The **worker** is the only process that fetches pages and writes scraped data: a scheduler enqueues jobs from each source recipe's schedule, the queue (a SQLite table) handles retries, backoff and dead-lettering, the fetcher uses httpx (Playwright only for JavaScript sources) with per-domain rate limits and robots.txt checks, and extraction, validation and deduplication turn pages into records. Raw HTML snapshots and JSONL/CSV exports are written to disk next to the database.

The **dashboard** (FastAPI, Jinja2, htmx) reads SQLite and shows five pages: Jobs and logs, Data by topic, Trends, Schedules and quotas, and System status. For actions such as run-now or pause it writes a request row that the worker picks up; it never writes scraped data.

The design is owned by the guide folder (`G:\My Drive\Obsidian\16 - Personal Projects\WebScrapper\03 - Architecture`), which is the source of truth. This file summarizes the running system and is updated only when its shape changes.

```mermaid
flowchart TD
    REC["Source recipes (YAML files)"]

    subgraph WORKER["Worker process"]
        direction LR
        SCH["Scheduler (APScheduler)"] --> QUE["Job queue (SQLite table)"]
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

    REC -->|schedule| SCH
    REC -->|fields and selectors| EXTR
    FET -->|raw HTML| RAW
    VAL -->|records| DB
    DB --> EXP
    DB -->|reads| ANA
    ANA --> PAGES
```

## Current state (M7)

Built: the worker process (`python -m webscrapper.worker`) with scheduler, queue and job loop, and the path from recipe to validated, stored records, which can also be run by hand with `python -m webscrapper.run`. Each run ends `ok`, `degraded` or `failed`, with `runs.fill_rate` set and a summary line in `logs`. The dashboard process (`python -m webscrapper.dashboard`, 127.0.0.1:8765) has two of its five pages, Jobs and logs and System status; it opens SQLite read-only (`mode=ro`) on each request and has GET routes only. Run-now and pause (M8) are not built yet.

| Module | Job |
| --- | --- |
| `recipe.py` | Load and validate `recipes/*.yaml` |
| `fetch.py` | `Fetcher`: contact User-Agent, robots.txt, per-host rate limit, retries with backoff and `Retry-After`, blocks (403, challenge page, repeated 429) stop that host |
| `extract.py` | `fetch_pages` (follow links, page cap) and `extract_records` |
| `storage.py` | Records with deduplication by content hash, raw snapshots with `.json` sidecars, JSONL/CSV exports |
| `validate.py` | Drops records missing a `require` field; fill rate; ok or degraded against global thresholds (`.env`) or the recipe's `validate:` override, with a plain-language reason |
| `pipeline.py` | One run: `run_recipe` (fetch) or `reextract` (from snapshots), then validate, store, export; a `jobs` and `runs` row each |
| `jobs.py` | The queue in the `jobs` table: enqueue, atomic claim, retry or dead, pause on block, stuck-job recovery, heartbeat |
| `worker.py` | Worker process: syncs sources from `recipes/`, APScheduler cron jobs that enqueue, loop that runs one job at a time and logs to `logs` |
| `db.py` | WAL connection, transactions, numbered SQL migrations |
| `dashboard/app.py` | FastAPI app: `/` Jobs and logs, `/status` System status, `/static` (vendored htmx); read-only connection; htmx requests get the page body only |
| `dashboard/queries.py` | The read queries behind the pages (recent runs, log tail, worker heartbeat, queue depth, sizes) and display formatting |

Data directory (git-ignored, default `data/`):

```text
data/scraper.db
data/raw/<source>/<date>/<sha256>.html      page as fetched
data/raw/<source>/<date>/<sha256>.json      url, fetched_at, run_id, seq
data/exports/<topic>/<source>-<date>.jsonl  records first saved on <date> (UTC), one JSON object each
data/exports/<topic>/<source>-<date>.csv    same records, fields as columns, UTF-8 with BOM
```
