"""Start the worker and the dashboard together; Ctrl+C stops both (D-011).

Usage:
    uv run python -m webscrapper.start [--port 8765] [--data-dir data] [--recipes recipes]

Each process runs in its own process group, so Ctrl+C reaches only this launcher, which
then sends each one Ctrl+Break (SIGTERM elsewhere). Both treat that like their own Ctrl+C:
the worker requeues an unfinished job and closes the browser (T-025); it notices between
polls (5 s) or when a fetch ends, so stopping can take that long. If either process
exits by itself, the other is stopped too and its exit code is returned.
"""

import argparse
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from webscrapper.dashboard.__main__ import HOST, PORT

STOP_TIMEOUT = 30.0  # the worker may be in a 20 s fetch when asked to stop
POLL_SECONDS = 0.5

_WINDOWS = sys.platform == "win32"


def _spawn(command: list[str]) -> subprocess.Popen[bytes]:
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if _WINDOWS else 0
    return subprocess.Popen(command, creationflags=flags, start_new_session=not _WINDOWS)


def _ask_to_stop(p: subprocess.Popen[bytes]) -> None:
    try:
        if _WINDOWS:
            os.kill(p.pid, signal.CTRL_BREAK_EVENT)
        else:
            p.send_signal(signal.SIGTERM)
    except OSError:
        pass  # already gone


class Pair:
    """Child processes started and stopped as one."""

    def __init__(
        self,
        commands: list[list[str]],
        say: Callable[[str], None],
        stop_timeout: float = STOP_TIMEOUT,
    ) -> None:
        self.commands = commands
        self.say = say
        self.stop_timeout = stop_timeout
        self.procs: list[subprocess.Popen[bytes]] = []

    def start(self) -> None:
        for command in self.commands:
            self.procs.append(_spawn(command))

    def wait_for_exit(self, should_stop: Callable[[], bool] = lambda: False) -> int:
        """Block until a process exits (returns its code) or should_stop() is true (returns 0)."""
        while not should_stop():
            for p in self.procs:
                code = p.poll()
                if code is not None:
                    self.say(f"start: process {p.pid} exited with code {code}; stopping the rest")
                    return code
            time.sleep(POLL_SECONDS)
        return 0

    def stop(self) -> None:
        """Ask every running process to stop; kill any still running after the timeout."""
        running = [p for p in self.procs if p.poll() is None]
        for p in running:
            _ask_to_stop(p)
        deadline = time.monotonic() + self.stop_timeout
        for p in running:
            try:
                p.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                self.say(f"start: process {p.pid} did not stop in time; killing it")
                p.kill()
                p.wait()


def commands(data_dir: Path, recipes: Path, port: int) -> list[list[str]]:
    python = sys.executable
    return [
        [
            python,
            "-m",
            "webscrapper.worker",
            "--data-dir",
            str(data_dir),
            "--recipes",
            str(recipes),
        ],
        [python, "-m", "webscrapper.dashboard", "--data-dir", str(data_dir), "--port", str(port)],
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="webscrapper.start",
        description="Start the worker and the dashboard; Ctrl+C stops both.",
    )
    parser.add_argument("--port", type=int, default=PORT, help=f"dashboard port (default {PORT})")
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="data folder")
    parser.add_argument("--recipes", type=Path, default=Path("recipes"), help="recipe folder")
    args = parser.parse_args(argv)

    def say(message: str) -> None:
        print(message, file=sys.stderr, flush=True)

    # Ctrl+Break or closing the window stops both, like Ctrl+C.
    def interrupt(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    for name in ("SIGBREAK", "SIGTERM"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupt)

    pair = Pair(commands(args.data_dir, args.recipes, args.port), say)
    say(
        f"start: worker and dashboard starting; open http://{HOST}:{args.port}/ (Ctrl+C stops both)"
    )
    code = 0
    try:
        pair.start()
        code = pair.wait_for_exit()
    except KeyboardInterrupt:
        say("start: stopping the worker and the dashboard...")
    finally:
        pair.stop()
    say("start: stopped")
    return code


if __name__ == "__main__":
    sys.exit(main())
