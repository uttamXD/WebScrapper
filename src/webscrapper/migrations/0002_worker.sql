-- 0002: the worker's heartbeat (D-016). One row; the dashboard reads it to show
-- whether the worker is alive.

CREATE TABLE worker (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    pid          INTEGER NOT NULL,
    started_at   TEXT    NOT NULL,
    heartbeat_at TEXT    NOT NULL
);
