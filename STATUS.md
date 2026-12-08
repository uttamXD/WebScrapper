# STATUS

**Updated:** 2026-12-08

## Where we are

- Last milestone completed: M0
- Current milestone: M1 Project skeleton
- State: not started

## Next action

Ask D-004 (migrations: numbered SQL files or Alembic) and D-014 (install the three workflow skills), then create `pyproject.toml` with `uv init`.

## Open questions for the user

- D-004: schema migrations approach (due at M1)
- D-014: install the workflow skills into the guide's `.claude/skills/` (due at M1)

## Half-done work

none

## Known issues

- uv's install folder (`%APPDATA%\Python\Python314\Scripts`) is not on PATH; use `python -m uv` until it is added.
- The `claude` CLI is not on PATH on this machine (sessions run from the VS Code extension), so `--add-dir` could not be checked. See the guide's `07 - Build Flow\Repo Location.md`.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | not yet (M1) | n/a | 2026-12-08 |
