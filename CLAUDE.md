# WebScrapper (code repo)

## Mission

Build and maintain v1 of WebScrapper: a self-hosted Python service that scrapes user-approved sources when the user starts a run (manual runs, D-011) using per-source YAML recipes, stores records with metadata in SQLite plus readable JSONL/CSV exports, runs basic analysis, and serves a minimal, fast dashboard. Nothing else.

## The guide is the source of truth

Guide folder: `G:\My Drive\Obsidian\16 - Personal Projects\WebScrapper`

Before any work:
1. Read `STATUS.md` in this repo.
2. Read `G:\My Drive\Obsidian\16 - Personal Projects\WebScrapper\07 - Build Flow\Session Protocol.md` and `Drift Guard.md`.
3. Read the current milestone in `G:\My Drive\Obsidian\16 - Personal Projects\WebScrapper\07 - Build Flow\Milestone Specs.md`.
4. Tell the user where things stand and what you will do next.

## Commands

Fill in each only after running it successfully. uv is installed per-user; if `uv` is not on PATH, use `python -m uv`.

| Task | Command |
| --- | --- |
| Install | `uv sync` |
| Test | `uv run pytest` |
| Lint | `uv run ruff check .` and `uv run ruff format --check .` |
| Type check | `uv run mypy src` |
| Install headless Chromium (for `render: browser`) | `uv run playwright install chromium --only-shell` |
| Run one recipe once (live, saves to `data/`) | `uv run python -m webscrapper.run recipes/<name>.yaml` |
| Re-extract from snapshots (offline) | `uv run python -m webscrapper.run recipes/<name>.yaml --from-snapshots data/raw/<name>/<date>` |
| Worker | `uv run python -m webscrapper.worker` (Ctrl+C or Ctrl+Break to stop; `--enable NAME` resumes a paused source) |
| Dashboard | `uv run python -m webscrapper.dashboard` (http://127.0.0.1:8765; reads only, except run-now/pause request rows; `--port`, `--data-dir`) |
| Start worker + dashboard together (D-011) | `uv run python -m webscrapper.start` (Ctrl+C stops both; `--port`, `--data-dir`, `--recipes`) |
| Back up the database | `uv run python -m webscrapper.backup` (writes and checks `data/backups/scraper-<time>.db`; `--to`) |
| Dashboard budget check (D-009) | `uv run python scripts/measure_dashboard.py` (add `--data-dir data` for the real database) |

## Rules

- One milestone at a time. Stop at each boundary, summarize, wait for "continue".
- Ask before deciding anything the guide's Decision Protocol marks Tier A. If unsure, ask.
- Stay in scope. Out-of-scope ideas go to the guide's `05 - Build Plan\Backlog After v1.md`, not into the code.
- Responsible scraping: approved sources only, robots.txt and terms respected, real contact in the User-Agent, rate limits on. A block means stop. No CAPTCHA solving, proxy rotation or fingerprint spoofing.
- Tests use saved fixtures, not live requests.
- Never commit secrets. Credentials live in `.env`.
- Ask before installing system-wide software, large downloads, or deleting files outside this repo.
- Do not claim something works without running it.
- Git (D-003, D-015): remote `origin` is https://github.com/uttamXD/WebScrapper.git. Ask the user before every commit and push.

## Keep these true

`README.md` commands, `STATUS.md`, and `docs/DECISIONS.md`. After each milestone also tick the guide's `Build Order.md` and append to its `06 - Logs\Project Log.md`.
