CREATE TABLE IF NOT EXISTS source_state (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    cursor_at TEXT NOT NULL,
    last_success_at TEXT,
    retry_at TEXT,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS observations (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES source_state(source_id),
    source_modified_at TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    raw_payload TEXT NOT NULL,
    raw_version INTEGER NOT NULL DEFAULT 1,
    collected_at TEXT NOT NULL,
    published_at TEXT NOT NULL,
    significance INTEGER NOT NULL,
    event_payload TEXT,
    event_version INTEGER NOT NULL DEFAULT 0,
    normalized_version INTEGER NOT NULL DEFAULT 0,
    analysis_model TEXT,
    attempt_model TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    analysis_retry_at TEXT
);

CREATE INDEX IF NOT EXISTS observations_source ON observations(source_id);

CREATE TABLE IF NOT EXISTS publication_receipts (
    target TEXT NOT NULL,
    event_id TEXT NOT NULL REFERENCES observations(id),
    event_version INTEGER NOT NULL,
    PRIMARY KEY (target, event_id)
);

CREATE TABLE IF NOT EXISTS checkpoint_receipts (
    target TEXT NOT NULL,
    source_id TEXT NOT NULL REFERENCES source_state(source_id),
    last_success_at TEXT NOT NULL,
    PRIMARY KEY (target, source_id)
);

PRAGMA user_version = 1;
