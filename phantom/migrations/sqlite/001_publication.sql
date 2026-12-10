CREATE TABLE events (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    published_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    significance INTEGER NOT NULL CHECK (significance BETWEEN 0 AND 100),
    payload TEXT NOT NULL CHECK (json_valid(payload))
);

CREATE INDEX events_significance_idx ON events (significance DESC, published_at DESC, id);
CREATE INDEX events_category_idx ON events (category, significance DESC, published_at DESC, id);
CREATE INDEX events_published_at_idx ON events (published_at);

CREATE TABLE sources (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    last_success_at TEXT NOT NULL
);
