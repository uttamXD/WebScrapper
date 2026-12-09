"""D-011: one command starts the worker and the dashboard and stops both."""

import sys
import time
from pathlib import Path

from webscrapper import start

# A stand-in process: says it is ready, then on Ctrl+Break / SIGTERM writes "stopped" and exits.
CHILD = """
import signal, sys, time
path = sys.argv[1]
def stop(*_):
    open(path, "w").write("stopped")
    sys.exit(0)
for name in ("SIGBREAK", "SIGTERM"):
    if hasattr(signal, name):
        signal.signal(getattr(signal, name), stop)
open(path + ".ready", "w").close()
# Short sleeps, like the worker's poll loop: on Windows a long sleep would delay the handler.
end = time.monotonic() + float(sys.argv[2])
while time.monotonic() < end:
    time.sleep(0.1)
"""


def child(tmp_path: Path, name: str, lifetime: float = 60) -> list[str]:
    return [sys.executable, "-c", CHILD, str(tmp_path / name), str(lifetime)]


def wait_ready(tmp_path: Path, *names: str) -> None:
    deadline = time.monotonic() + 20
    while not all((tmp_path / f"{n}.ready").exists() for n in names):
        assert time.monotonic() < deadline, "children did not start"
        time.sleep(0.05)


def test_stop_asks_both_processes_to_stop_cleanly(tmp_path: Path) -> None:
    pair = start.Pair([child(tmp_path, "a"), child(tmp_path, "b")], say=lambda _: None)
    pair.start()
    wait_ready(tmp_path, "a", "b")
    pair.stop()
    assert (tmp_path / "a").read_text() == "stopped"
    assert (tmp_path / "b").read_text() == "stopped"
    assert all(p.poll() is not None for p in pair.procs)


def test_when_one_process_exits_the_other_is_stopped(tmp_path: Path) -> None:
    said: list[str] = []
    pair = start.Pair([child(tmp_path, "a", lifetime=0.5), child(tmp_path, "b")], say=said.append)
    pair.start()
    wait_ready(tmp_path, "b")
    assert pair.wait_for_exit() == 0
    pair.stop()
    assert (tmp_path / "b").read_text() == "stopped"
    assert any("exited with code 0" in line for line in said)


def test_a_process_that_ignores_the_request_is_killed(tmp_path: Path) -> None:
    stubborn = [
        sys.executable,
        "-c",
        "import signal, time\n"
        "for n in ('SIGBREAK', 'SIGTERM'):\n"
        "    hasattr(signal, n) and signal.signal(getattr(signal, n), signal.SIG_IGN)\n"
        "time.sleep(60)",
    ]
    said: list[str] = []
    pair = start.Pair([stubborn], say=said.append, stop_timeout=1.0)
    pair.start()
    time.sleep(1.0)  # let it install its handler
    pair.stop()
    assert pair.procs[0].poll() is not None
    assert any("killing" in line for line in said)


def test_commands_run_the_worker_and_the_dashboard_with_the_same_data_folder() -> None:
    worker, dashboard = start.commands(Path("d"), Path("r"), 9000)
    assert worker[1:] == ["-m", "webscrapper.worker", "--data-dir", "d", "--recipes", "r"]
    assert dashboard[1:] == ["-m", "webscrapper.dashboard", "--data-dir", "d", "--port", "9000"]
    assert worker[0] == dashboard[0] == sys.executable
