# Decisions

| ID | Date | Milestone | Decision | Why | Alternatives considered | Decided by |
| --- | --- | --- | --- | --- | --- | --- |
| D-001 | 2026-12-08 | M0 | Repo lives at `d:\Personal\Projects\WebScrapper` | Outside Google Drive, so the SQLite WAL database and Python env are not synced | Subfolder of the guide folder in Google Drive | User-decided |
| D-002 | 2026-12-08 | M0 | Use uv for Python tooling; installed per-user with `python -m pip install --user uv` (uv 0.13.13) | Guide commands assume uv; it was not installed before | pip + venv | User-decided |
| D-003 | 2026-12-08 | M0 | Local git repo, no remote; ask the user before every commit | User's preference | Auto-commit at the end of each milestone; no git | User-decided |
| D-015 | 2026-12-08 | M0 | Remote added: `origin` = https://github.com/uttamXD/WebScrapper.git (user's personal repo); `main` pushed. Still ask before every commit | User wants the code in their personal GitHub repo | No remote (D-003 original) | User-decided |

Use `D-nnn` for pre-registered decisions from the guide and `T-nnn` for Tier B choices Claude makes and logs. Decisions made on the spot that are not pre-registered but were asked of the user get the next free `D-nnn`.
