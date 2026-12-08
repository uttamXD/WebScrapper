"""The dashboard (M7): server-rendered pages that only read SQLite.

The worker is the only writer of scraped data; this app opens the database read-only
(`mode=ro`), has GET routes only, and is served on 127.0.0.1 only (D-008).
"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from webscrapper.dashboard import queries
from webscrapper.db import utc_now

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open the database so that any write fails ("attempt to write a readonly database")."""
    return sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)


def create_app(data_dir: Path, now: Callable[[], str] = utc_now) -> FastAPI:
    db_path = data_dir / "scraper.db"
    app = FastAPI(title="WebScrapper", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    def page(
        request: Request, name: str, context: Callable[[sqlite3.Connection], dict[str, Any]]
    ) -> HTMLResponse:
        if not db_path.is_file():
            return templates.TemplateResponse(
                request, "no_database.html", {"db_path": db_path}, status_code=503
            )
        with closing(open_readonly(db_path)) as conn:
            values = context(conn)
        # htmx refreshes ask for the page body only.
        partial = request.headers.get("HX-Request") == "true"
        return templates.TemplateResponse(
            request, f"_{name}" if partial else name, {"now": queries.show_time(now()), **values}
        )

    @app.get("/", response_class=HTMLResponse)
    def jobs_and_logs(request: Request) -> HTMLResponse:
        def context(conn: sqlite3.Connection) -> dict[str, Any]:
            runs = queries.recent_runs(conn, now())
            counts = {s: sum(1 for r in runs if r.status == s) for s in ("failed", "degraded")}
            return {"runs": runs, "counts": counts, "logs": queries.log_tail(conn)}

        return page(request, "jobs.html", context)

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
