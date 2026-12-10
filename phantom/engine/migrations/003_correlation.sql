ALTER TABLE observations ADD COLUMN canonical_id TEXT;
CREATE INDEX observation_group ON observations (COALESCE(canonical_id, id));

CREATE TABLE dirty_events (id TEXT PRIMARY KEY);
INSERT INTO dirty_events SELECT id FROM observations;

CREATE TABLE unified_events (
    id TEXT PRIMARY KEY,
    event_version INTEGER NOT NULL,
    event_payload TEXT NOT NULL,
    published_at TEXT NOT NULL
);
CREATE TABLE unified_receipts (
    target TEXT NOT NULL,
    event_id TEXT NOT NULL REFERENCES unified_events(id),
    event_version INTEGER NOT NULL,
    PRIMARY KEY (target, event_id)
);

CREATE TABLE observation_links (
    event_id TEXT NOT NULL REFERENCES observations(id),
    url TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('reference', 'citation')),
    PRIMARY KEY (event_id, url, role)
);
CREATE INDEX observation_links_url ON observation_links (url, role);
INSERT OR IGNORE INTO observation_links
SELECT id, json_extract(raw_payload, '$.draft.sources[0].url'), 'reference' FROM observations;

CREATE TABLE scoring_state (id INTEGER PRIMARY KEY CHECK (id = 1), policy TEXT NOT NULL);

CREATE TRIGGER schedule_event_revision AFTER UPDATE OF event_version ON observations
WHEN NEW.event_version <> OLD.event_version
BEGIN
    INSERT OR IGNORE INTO dirty_events VALUES (COALESCE(NEW.canonical_id, NEW.id));
END;

PRAGMA user_version = 3;
