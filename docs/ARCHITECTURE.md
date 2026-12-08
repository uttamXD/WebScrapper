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

Current state: nothing is built yet (M0). Code arrives from M1 onward.
