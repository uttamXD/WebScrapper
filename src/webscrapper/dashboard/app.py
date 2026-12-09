"""The dashboard (M7, M8): server-rendered pages over the worker's SQLite database.

Pages open the database read-only (`mode=ro`). The one route that writes is the
run-now / pause / resume control on the Schedules page: it inserts a row into the
`requests` table through a connection whose SQLite authorizer refuses every other
write, and the worker carries the request out (T-023). Served on 127.0.0.1 only (D-008).
"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import tzinfo
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from tzlocal import get_localzone

from webscrapper.dashboard import analysis, queries
from webscrapper.db import latest_version, utc_now

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")

# URL action -> requests.action
ACTIONS = {"run-now": "run_now", "pause": "pause", "resume": "resume"}


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open the database so that any write fails ("attempt to write a readonly database")."""
    return sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)


def _insert_requests_only(
    action: int, arg1: str | None, arg2: str | None, db: str | None, trigger: str | None
) -> int:
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_INSERT and arg1 == "requests":
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA and arg1 == "user_version" and arg2 is None:
        return sqlite3.SQLITE_OK  # reading the schema version; setting it stays refused
    return sqlite3.SQLITE_DENY


def open_request_writer(db_path: Path) -> sqlite3.Connection:
    """A connection that can read, and insert into `requests`, and do nothing else.

    Any other statement fails with "not authorized". It never creates the database.
    """
    conn = sqlite3.connect(
        f"{db_path.resolve().as_uri()}?mode=rw", uri=True, timeout=5.0, isolation_level=None
    )
    conn.execute("PRAGMA foreign_keys = ON")
    conn.set_authorizer(_insert_requests_only)
    return conn


def create_app(
    data_dir: Path, now: Callable[[], str] = utc_now, timezone: tzinfo | None = None
) -> FastAPI:
    """timezone: the zone the worker reads cron schedules in; the machine's own by default."""
    db_path = data_dir / "scraper.db"
    tz = timezone or get_localzone()
    schema = latest_version()
    record_counts = queries.RecordCounts()
    keyword_cache = analysis.KeywordCache()
    app = FastAPI(title="WebScrapper", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    # Export files, for the Data by topic page's links. The folder may not exist yet.
    app.mount(
        "/exports", StaticFiles(directory=data_dir / "exports", check_dir=False), name="exports"
    )

    def no_database(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "no_database.html", {"db_path": db_path}, status_code=503
        )

    def old_database(request: Request, version: int) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "old_database.html",
            {"db_path": db_path, "version": version, "latest": schema},
            status_code=503,
        )

    def page(
        request: Request,
        name: str,
        context: Callable[[sqlite3.Connection], dict[str, Any]],
        refresh: bool = True,
    ) -> HTMLResponse:
        if not db_path.is_file():
            return no_database(request)
        with closing(open_readonly(db_path)) as conn:
            # The dashboard cannot migrate a read-only database; the worker does at startup.
            (version,) = conn.execute("PRAGMA user_version").fetchone()
            if version < schema:
                return old_database(request, version)
            values = context(conn)
            # Every page carries the failed/degraded banner (D-012).
            values["alerts"] = queries.alerts(conn)
        # htmx refreshes ask for the page body only (with the banner, so it updates too).
        partial = request.headers.get("HX-Request") == "true"
        return templates.TemplateResponse(
            request,
            "_partial.html" if partial else name,
            {"now": queries.show_time(now()), "refresh": refresh, "body": f"_{name}", **values},
        )

    @app.get("/", response_class=HTMLResponse)
    def jobs_and_logs(request: Request) -> HTMLResponse:
        def context(conn: sqlite3.Connection) -> dict[str, Any]:
            runs = queries.recent_runs(conn, now())
            counts = {s: sum(1 for r in runs if r.status == s) for s in ("failed", "degraded")}
            return {"runs": runs, "counts": counts, "logs": queries.log_tail(conn)}

        return page(request, "jobs.html", context)

    @app.get("/data", response_class=HTMLResponse)
    def data_by_topic(request: Request, topic: str | None = None) -> HTMLResponse:
        def context(conn: sqlite3.Connection) -> dict[str, Any]:
            sources = queries.source_data(conn, data_dir, record_counts, topic)
            totals: dict[str, list[int]] = {}
            for s in sources:
                total = totals.setdefault(s.topic, [0, 0])
                total[0] += 1
                total[1] += s.records
            return {
                "topics": queries.topics(conn),
                "topic": topic,
                "totals": totals,
                "sources": sources,
                "records": queries.recent_records(conn, topic),
            }

        return page(request, "data.html", context, refresh=False)

    @app.get("/trends", response_class=HTMLResponse)
    def trends(request: Request, topic: str | None = None) -> HTMLResponse:
        def context(conn: sqlite3.Connection) -> dict[str, Any]:
            all_topics = queries.topics(conn)
            days = analysis.daily(conn, now(), topic)
            shown = [topic] if topic is not None else all_topics
            return {
                "topics": all_topics,
                "topic": topic,
                "days": days,
                "active": [d for d in reversed(days) if d.stored or d.new or d.duplicate],
                "chart": analysis.bar_chart(days),
                "keywords": {t: keyword_cache.get(conn, now(), t) for t in shown},
                "window": analysis.WINDOW_DAYS,
                "sample": analysis.KEYWORD_SAMPLE,
            }

        return page(request, "trends.html", context, refresh=False)

    @app.get("/schedules", response_class=HTMLResponse)
    def schedules(request: Request) -> HTMLResponse:
        def context(conn: sqlite3.Connection) -> dict[str, Any]:
            return {
                "rows": queries.schedule_rows(conn, now(), tz),
                "requests": queries.recent_requests(conn),
                "tz": str(tz),
            }

        return page(request, "schedules.html", context)

    @app.post("/schedules/{name}/{action}", response_model=None)
    def request_action(request: Request, name: str, action: str) -> Response:
        """Ask the worker to run a source now, pause it or resume it."""
        if action not in ACTIONS:
            raise HTTPException(404, f"unknown action {action!r}")
        # A page on another site must not be able to press these buttons for you.
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("cross-site request refused", status_code=403)
        if not db_path.is_file():
            return no_database(request)
        with closing(open_request_writer(db_path)) as conn:
            (version,) = conn.execute("PRAGMA user_version").fetchone()
            if version < schema:
                return old_database(request, version)
            row = conn.execute("SELECT id FROM sources WHERE name = ?", (name,)).fetchone()
            if row is None:
                raise HTTPException(404, f"no source named {name!r}")
            already = conn.execute(
                "SELECT 1 FROM requests WHERE source_id = ? AND action = ? AND handled_at IS NULL",
                (row[0], ACTIONS[action]),
            ).fetchone()
            if not already:
                conn.execute(
                    "INSERT INTO requests (source_id, action, requested_at) VALUES (?, ?, ?)",
                    (row[0], ACTIONS[action], now()),
                )
        return RedirectResponse("/schedules", status_code=303)

    @app.get("/status", response_class=HTMLResponse)
    def system_status(request: Request) -> HTMLResponse:
        def context(conn: sqlite3.Connection) -> dict[str, Any]:
            return {
                "worker": queries.worker_status(conn, now()),
                "queue": queries.queue_depth(conn),
                "db_path": db_path,
                "db_size": queries.human_bytes(queries.database_size(db_path)),
                "disk_free": queries.human_bytes(queries.disk_free(data_dir)),
            }

        return page(request, "status.html", context)

    return app
