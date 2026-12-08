"""Run the dashboard on http://127.0.0.1:8765 (D-008: this computer only, no login).

Usage:
    uv run python -m webscrapper.dashboard [--port 8765] [--data-dir data]
"""

import argparse
import sys
from pathlib import Path

import uvicorn

from webscrapper.dashboard.app import create_app

HOST = "127.0.0.1"  # never another interface: there is no login (D-008)
PORT = 8765


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="webscrapper.dashboard", description="Serve the dashboard on 127.0.0.1."
    )
    parser.add_argument("--port", type=int, default=PORT, help=f"port (default {PORT})")
    parser.add_argument(
        "--data-dir", type=Path, default=Path("data"), help="folder holding scraper.db"
    )
    args = parser.parse_args(argv)
    print(f"dashboard: http://{HOST}:{args.port}/  (Ctrl+C to stop)", file=sys.stderr)
    uvicorn.run(create_app(args.data_dir), host=HOST, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
