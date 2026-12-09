"""Basic analysis for the Trends page, in plain SQL over SQLite (T-022), and next-run times.

Records per day, new versus duplicate per day, and keyword frequency per topic, over the
last WINDOW_DAYS days (UTC) up to and including today.
"""

import re
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo

from apscheduler.triggers.cron import CronTrigger  # type: ignore[import-untyped]

WINDOW_DAYS = 30
KEYWORD_SAMPLE = 1000  # newest records per topic that keyword counts look at
TOP_KEYWORDS = 15

_TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# Runs of 3 or more letters (any alphabet); digits and punctuation split words.
_WORD = re.compile(r"[^\W\d_]{3,}")
STOP_WORDS = frozenset(
    """
    the and for with from that this are was were you your our not but all any can has have
    had its into out over more most new one two who what when where which why how than then
    them they their there these those will would should could also just about after before
    """.split()
)


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, _TS_FORMAT).replace(tzinfo=UTC)


def window_days(now: str) -> list[str]:
    """The window's days, oldest first, as YYYY-MM-DD."""
    today = _parse(now).date()
    return [str(today - timedelta(days=n)) for n in range(WINDOW_DAYS - 1, -1, -1)]


@dataclass
class Day:
    day: str  # YYYY-MM-DD (UTC)
    stored: int  # records in the database whose page was fetched that day
    new: int  # records saved by runs that started that day
    duplicate: int  # records those runs found that were already stored
    unknown: int  # finished runs that day that did not count duplicates (before M8)


def daily(conn: sqlite3.Connection, now: str, topic: str | None = None) -> list[Day]:
    """One Day per day of the window, zeros included."""
    days = window_days(now)
    start = days[0]
    records_sql = "SELECT substr(fetched_at, 1, 10), count(*) FROM records WHERE fetched_at >= ?"
    runs_sql = (
        "SELECT substr(r.started_at, 1, 10), sum(r.records_saved),"
        " sum(r.records_kept - r.records_saved), sum(r.records_kept IS NULL) FROM runs r"
    )
    if topic is None:
        records_params, run_params = [start], [start]
        runs_sql += " WHERE"
    else:
        records_params, run_params = [start, topic], [topic, start]
        records_sql += " AND topic = ?"
        runs_sql += (
            " JOIN jobs j ON j.id = r.job_id JOIN sources s ON s.id = j.source_id"
            " WHERE s.topic = ? AND"
        )
    runs_sql += " r.status IN ('ok', 'degraded') AND r.started_at >= ? GROUP BY 1"
    stored = dict(conn.execute(records_sql + " GROUP BY 1", records_params).fetchall())
    runs = {
        day: (new, dup or 0, unknown)
        for day, new, dup, unknown in conn.execute(runs_sql, run_params)
    }
    return [Day(d, stored.get(d, 0), *runs.get(d, (0, 0, 0))) for d in days]


def keywords(
    conn: sqlite3.Connection,
    now: str,
    topic: str,
    limit: int = TOP_KEYWORDS,
    sample: int = KEYWORD_SAMPLE,
) -> list[tuple[str, int]]:
    """Most frequent words in the text fields of the topic's newest records in the window.

    Lowercased words of 3+ letters, stop words dropped; values that are URLs are skipped.
    Ties are broken alphabetically.
    """
    # SQLite pulls the text values out of the JSON; that is several times faster than
    # json.loads per record in Python (T-024).
    (text,) = conn.execute(
        "SELECT group_concat(j.value, ' ') FROM"
        " (SELECT fields FROM records WHERE topic = ? AND fetched_at >= ?"
        "  ORDER BY fetched_at DESC LIMIT ?) r, json_each(r.fields) j"
        " WHERE j.type = 'text' AND j.value NOT LIKE 'http://%' AND j.value NOT LIKE 'https://%'",
        (topic, window_days(now)[0], sample),
    ).fetchone()
    counts = Counter(_WORD.findall((text or "").lower()))
    for word in STOP_WORDS & counts.keys():
        del counts[word]
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


class KeywordCache:
    """keywords() per topic, recomputed only when records were added or the day changed.

    Counting words takes about 15 ms per topic on a year of data (T-024); records arrive
    only with runs, a few times a day, so most page views reuse the last result.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._key: tuple[int, str] | None = None
        self._values: dict[str, list[tuple[str, int]]] = {}

    def get(self, conn: sqlite3.Connection, now: str, topic: str) -> list[tuple[str, int]]:
        (top,) = conn.execute("SELECT coalesce(max(id), 0) FROM records").fetchone()
        key = (top, window_days(now)[0])
        with self._lock:
            if key != self._key:
                self._key, self._values = key, {}
            if topic not in self._values:
                self._values[topic] = keywords(conn, now, topic)
            return self._values[topic]


def next_run(schedule: str | None, now: str, timezone: tzinfo) -> str:
    """When a cron schedule next fires after now, as UTC 'YYYY-MM-DD HH:MM'; '' if none.

    The worker reads schedules in the machine's local time (T-016), so pass that timezone.
    """
    if not schedule:
        return ""
    trigger = CronTrigger.from_crontab(schedule, timezone=timezone)
    fire: datetime | None = trigger.get_next_fire_time(None, _parse(now))
    return fire.astimezone(UTC).strftime("%Y-%m-%d %H:%M") if fire else ""


# --- The one chart: records stored per day, as inline SVG bars ---

CHART_WIDTH, CHART_HEIGHT = 600, 140
_LEFT, _RIGHT, _TOP, _BOTTOM = 36, 4, 8, 20
_GAP = 2  # px of surface between bars
_RADIUS = 4  # rounded data end; the baseline end stays square


@dataclass
class Bar:
    day: str
    count: int
    x: float  # left edge of the day's slot (the hover target spans the whole slot)
    slot: float
    path: str  # '' when the count is 0


@dataclass
class Chart:
    width: int
    height: int
    top: int
    baseline: int
    left: int
    right: int
    ymax: int
    bars: list[Bar]


def bar_chart(days: list[Day]) -> Chart:
    plot_w = CHART_WIDTH - _LEFT - _RIGHT
    baseline = CHART_HEIGHT - _BOTTOM
    plot_h = baseline - _TOP
    ymax = max((d.stored for d in days), default=0) or 1
    slot = plot_w / max(len(days), 1)
    bars = []
    for i, d in enumerate(days):
        x = _LEFT + i * slot
        path = ""
        if d.stored:
            w = slot - _GAP
            left = x + _GAP / 2
            top = baseline - d.stored / ymax * plot_h
            r = min(_RADIUS, w / 2, baseline - top)
            right = left + w
            path = (
                f"M{left:.1f},{baseline}V{top + r:.1f}"
                f"Q{left:.1f},{top:.1f} {left + r:.1f},{top:.1f}H{right - r:.1f}"
                f"Q{right:.1f},{top:.1f} {right:.1f},{top + r:.1f}V{baseline}Z"
            )
        bars.append(Bar(d.day, d.stored, round(x, 1), round(slot, 1), path))
    return Chart(CHART_WIDTH, CHART_HEIGHT, _TOP, baseline, _LEFT, CHART_WIDTH - _RIGHT, ymax, bars)
