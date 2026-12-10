CREATE TABLE archive_state (
    source_id TEXT NOT NULL REFERENCES source_state(source_id),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    cursor_at TEXT NOT NULL,
    retry_at TEXT,
    last_error TEXT,
    PRIMARY KEY (source_id, start_at, end_at)
);

ALTER TABLE observations ADD COLUMN analysis_evidence TEXT;

PRAGMA user_version = 5;
