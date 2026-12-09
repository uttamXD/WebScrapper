-- 0003 (M8, T-023): what the Trends and Schedules pages need.

-- Records a run kept after validation; kept - saved = duplicates of records already stored.
-- NULL for runs from before M8 and for failed runs.
ALTER TABLE runs ADD COLUMN records_kept INTEGER;

-- Trends counts records per fetch day over all topics (T-024).
CREATE INDEX records_fetched_at ON records (fetched_at);

-- Run-now, pause and resume requests from the dashboard. The dashboard may insert here
-- and nowhere else; the worker carries them out and fills in handled_at and result.
CREATE TABLE requests (
    id           INTEGER PRIMARY KEY,
    source_id    INTEGER NOT NULL REFERENCES sources (id),
    action       TEXT    NOT NULL CHECK (action IN ('run_now', 'pause', 'resume')),
    requested_at TEXT    NOT NULL,
    handled_at   TEXT,
    result       TEXT
);
