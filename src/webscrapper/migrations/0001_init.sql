-- 0001: the five v1 tables from the guide's Data Model.
-- Timestamps are ISO-8601 UTC text, e.g. 2026-12-08T09:30:00Z (T-001).

CREATE TABLE sources (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL UNIQUE,
    topic       TEXT    NOT NULL,
    recipe_path TEXT    NOT NULL,
    schedule    TEXT,
    enabled     INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1))
);

CREATE TABLE jobs (
    id         INTEGER PRIMARY KEY,
    source_id  INTEGER NOT NULL REFERENCES sources (id),
    run_after  TEXT    NOT NULL,
    status     TEXT    NOT NULL DEFAULT 'queued'
               CHECK (status IN ('queued', 'running', 'done', 'failed', 'dead')),
    attempts   INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE INDEX jobs_status_run_after ON jobs (status, run_after);

CREATE TABLE runs (
    id            INTEGER PRIMARY KEY,
    job_id        INTEGER NOT NULL REFERENCES jobs (id),
    started_at    TEXT    NOT NULL,
    finished_at   TEXT,
    pages_fetched INTEGER NOT NULL DEFAULT 0,
    records_saved INTEGER NOT NULL DEFAULT 0,
    fill_rate     REAL,
    -- NULL while the run is in progress.
    status        TEXT    CHECK (status IN ('ok', 'degraded', 'failed'))
);
CREATE INDEX runs_job_id ON runs (job_id);

CREATE TABLE records (
    id           INTEGER PRIMARY KEY,
    run_id       INTEGER REFERENCES runs (id),
    source_id    INTEGER NOT NULL REFERENCES sources (id),
    topic        TEXT    NOT NULL,
    source_url   TEXT    NOT NULL,
    fetched_at   TEXT    NOT NULL,
    content_hash TEXT    NOT NULL,
    fields       TEXT    NOT NULL CHECK (json_valid(fields)),
    UNIQUE (source_id, content_hash)
);
CREATE INDEX records_topic_fetched_at ON records (topic, fetched_at);

CREATE TABLE logs (
    id      INTEGER PRIMARY KEY,
    -- NULL for worker messages that belong to no run.
    run_id  INTEGER REFERENCES runs (id),
    ts      TEXT    NOT NULL,
    level   TEXT    NOT NULL,
    message TEXT    NOT NULL
);
CREATE INDEX logs_run_id ON logs (run_id);
