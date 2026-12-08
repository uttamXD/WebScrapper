# Decisions

| ID | Date | Milestone | Decision | Why | Alternatives considered | Decided by |
| --- | --- | --- | --- | --- | --- | --- |
| D-001 | 2026-12-08 | M0 | Repo lives at `d:\Personal\Projects\WebScrapper` | Outside Google Drive, so the SQLite WAL database and Python env are not synced | Subfolder of the guide folder in Google Drive | User-decided |
| D-002 | 2026-12-08 | M0 | Use uv for Python tooling; installed per-user with `python -m pip install --user uv` (uv 0.13.13) | Guide commands assume uv; it was not installed before | pip + venv | User-decided |
| D-003 | 2026-12-08 | M0 | Local git repo, no remote; ask the user before every commit | User's preference | Auto-commit at the end of each milestone; no git | User-decided |
| D-004 | 2026-12-08 | M1 | Schema migrations are plain numbered SQL files in `src/webscrapper/migrations/`, applied by a small runner in `db.py`; applied version kept in `PRAGMA user_version`; each file runs in one transaction | Fewer dependencies for five tables | Alembic | User-decided |
| D-014 | 2026-12-08 | M1 | Installed `test-driven-development`, `systematic-debugging`, `verification-before-completion` from github.com/obra/superpowers at commit 22f0b463e7a5e579904dd6211a520321035526f7 (MIT) into the guide's `.claude/skills/`, unedited; provenance in its `SOURCE.md` | Small instruction files; user saw the review before the copy | Skip | User-decided |
| T-001 | 2026-12-08 | M1 | Timestamps stored as ISO-8601 UTC text (`2026-12-08T09:30:00Z`); `records.fields` must be valid JSON (CHECK); foreign keys enforced; `runs.status` and `logs.run_id` nullable (run in progress, worker-level messages) | SQLite has no datetime type; text sorts correctly and reads plainly in exports | Unix epoch integers | Claude (Tier B) |
| T-002 | 2026-12-08 | M1 | `connect()` opens in autocommit mode (`isolation_level=None`), WAL, `synchronous=NORMAL`, foreign keys on, 10 s busy timeout; callers open transactions explicitly | The M5 worker needs `BEGIN IMMEDIATE` for atomic job claiming, which needs explicit transaction control | Python's default implicit transactions | Claude (Tier B) |
| T-003 | 2026-12-08 | M1 | No `.python-version` pin; `requires-python >=3.12`, runs on the installed Python 3.14 | Pinning 3.12 would make uv download another Python | Pin 3.12 | Claude (Tier B) |
| D-015 | 2026-12-08 | M0 | Remote added: `origin` = https://github.com/uttamXD/WebScrapper.git (user's personal repo); `main` pushed. Still ask before every commit | User wants the code in their personal GitHub repo | No remote (D-003 original) | User-decided |

Use `D-nnn` for pre-registered decisions from the guide and `T-nnn` for Tier B choices Claude makes and logs. Decisions made on the spot that are not pre-registered but were asked of the user get the next free `D-nnn`.
