# STATUS

**Updated:** 2026-12-08

## Where we are

- Last milestone completed: M1 Project skeleton
- Current milestone: M2 Recipe loader and one static source
- State: not started; waiting for the user's "continue"

## Next action

Ask D-005 (the first static source) and D-006 (contact for the User-Agent), check that source's robots.txt and terms by hand, then write the Pydantic recipe model test-first.

## Open questions for the user

- D-005: first source (due at M2)
- D-006: crawler contact for the User-Agent (due at M2)

## Half-done work

none

## Known issues

- uv's install folder (`%APPDATA%\Python\Python314\Scripts`) is not on PATH; use `python -m uv` until it is added.
- The `claude` CLI is not on PATH on this machine (sessions run from the VS Code extension), so `--add-dir` could not be checked. See the guide's `07 - Build Flow\Repo Location.md`.
- The three workflow skills were copied to the guide folder's `.claude/skills/`. Sessions started from this repo may not list them; read them from there if needed.

## Last verified

| Check | Command | Result | Date |
| --- | --- | --- | --- |
| Tests | `uv run pytest` | 13 passed | 2026-12-08 |
| Lint | `uv run ruff check .`, `uv run ruff format --check .` | clean | 2026-12-08 |
| Types | `uv run mypy src` | no issues in 2 files | 2026-12-08 |
