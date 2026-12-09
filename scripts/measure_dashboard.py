"""Measure each dashboard page against the D-009 budget, on a real uvicorn process.

Usage:
    uv run python scripts/measure_dashboard.py                  seeded year-of-use database
    uv run python scripts/measure_dashboard.py --data-dir data  your own database

Budget (D-009): per page, HTML <= 50 KB and server response <= 50 ms p95 on localhost;
the only script is the vendored htmx file (<= 60 KB), loaded once and cached.
"""

import argparse
import json
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from webscrapper.db import connect, migrate, shift

PAGES = ["/", "/data", "/trends", "/trends?topic=topic-1", "/schedules", "/status"]
MAX_HTML_BYTES = 50 * 1024
MAX_P95_MS = 50.0
MAX_SCRIPT_BYTES = 60 * 1024
REQUESTS = 50


def seed(data_dir: Path) -> None:
    """A year of use: 5 sources, 2 runs a day each, 10 log lines a run, 200k records."""
    conn = connect(data_dir / "scraper.db")
    migrate(conn)
    rnd = random.Random(1)
    t0 = "2025-12-08T06:00:00Z"
    conn.execute("BEGIN")
    for s in range(1, 6):
        conn.execute(
            "INSERT INTO sources (id, name, topic, recipe_path, schedule) VALUES (?, ?, ?, ?, ?)",
            (s, f"source-{s}", f"topic-{s % 3}", f"recipes/source-{s}.yaml", "0 6,18 * * *"),
        )
    run_id = 0
    for day in range(365):
        for half in range(2):
            for s in range(1, 6):
                run_id += 1
                start = shift(t0, day * 86400 + half * 43200 + s * 60)
                status = rnd.choices(["ok", "degraded", "failed"], [90, 6, 4])[0]
                error = "https://x.example/ answered HTTP 503" if status == "failed" else None
                conn.execute(
                    "INSERT INTO jobs (id, source_id, run_after, status, attempts, last_error)"
                    " VALUES (?, ?, ?, ?, 1, ?)",
                    (run_id, s, start, "failed" if status == "failed" else "done", error),
                )
                fill = None if status == "failed" else rnd.uniform(0.7, 1)
                saved = 0 if status == "failed" else rnd.randint(0, 40)
                kept = None if status == "failed" else saved + rnd.randint(0, 40)
                conn.execute(
                    "INSERT INTO runs (id, job_id, started_at, finished_at, pages_fetched,"
                    " records_saved, records_kept, fill_rate, status)"
                    " VALUES (?, ?, ?, ?, 5, ?, ?, ?, ?)",
                    (
                        run_id,
                        run_id,
                        start,
                        shift(start, rnd.randint(8, 60)),
                        saved,
                        kept,
                        fill,
                        status,
                    ),
                )
                for i in range(10):
                    conn.execute(
                        "INSERT INTO logs (run_id, ts, level, message) VALUES (?, ?, 'info', ?)",
                        (run_id, shift(start, i), f"fetching https://s{s}.example/page-{i}.html"),
                    )
    words = "python data river market budget energy climate garden travel music".split()
    for i in range(200_000):
        s = i % 5 + 1
        title = " ".join(rnd.choices(words, k=6)) + f" item {i}"
        fields = {"title": title, "url": f"https://e.example/{i}", "price": "1"}
        conn.execute(
            "INSERT INTO records (run_id, source_id, topic, source_url, fetched_at,"
            " content_hash, fields) VALUES (?, ?, ?, 'https://e.example/', ?, ?, ?)",
            # Spread over the year, so the Trends window holds about a month of records.
            (i % run_id + 1, s, f"topic-{s % 3}", shift(t0, i * 157), f"h{i}", json.dumps(fields)),
        )
    for s in range(1, 6):
        conn.execute(
            "INSERT INTO requests (source_id, action, requested_at, handled_at, result)"
            " VALUES (?, 'run_now', ?, ?, 'queued as job 1')",
            (s, t0, t0),
        )
    conn.execute("INSERT INTO worker VALUES (1, 4242, ?, ?)", (t0, shift(t0, 365 * 86400)))
    conn.execute("COMMIT")
    conn.close()


def measure(data_dir: Path, port: int) -> bool:
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "webscrapper.dashboard",
            "--data-dir",
            str(data_dir),
            "--port",
            str(port),
        ],
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    ok = True
    try:
        with httpx.Client() as client:
            for _ in range(100):
                try:
                    client.get(base + "/status")
                    break
                except httpx.ConnectError:
                    time.sleep(0.1)
            script = len(client.get(base + "/static/htmx.min.js").content)
            within = script <= MAX_SCRIPT_BYTES
            ok &= within
            print(f"/static/htmx.min.js  {script / 1024:5.1f} KB  {'ok' if within else 'OVER'}")
            for path in PAGES:
                for _ in range(5):
                    client.get(base + path)
                times, size = [], 0
                for _ in range(REQUESTS):
                    start = time.perf_counter()
                    response = client.get(base + path)
                    times.append((time.perf_counter() - start) * 1000)
                    size = len(response.content)
                    response.raise_for_status()
                times.sort()
                p95 = times[int(0.95 * REQUESTS) - 1]
                within = size <= MAX_HTML_BYTES and p95 <= MAX_P95_MS
                ok &= within
                print(
                    f"{path:20} {size / 1024:5.1f} KB  median {statistics.median(times):5.1f} ms"
                    f"  p95 {p95:5.1f} ms  {'ok' if within else 'OVER BUDGET'}"
                )
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, help="measure this database instead")
    parser.add_argument("--port", type=int, default=8799)
    args = parser.parse_args()
    if args.data_dir:
        return 0 if measure(args.data_dir, args.port) else 1
    with tempfile.TemporaryDirectory() as tmp:
        print("seeding a year-of-use database...")
        seed(Path(tmp))
        ok = measure(Path(tmp), args.port)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
