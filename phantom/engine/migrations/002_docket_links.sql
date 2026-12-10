CREATE TABLE IF NOT EXISTS observation_dockets (
    event_id TEXT NOT NULL REFERENCES observations(id),
    docket_key TEXT NOT NULL,
    PRIMARY KEY (event_id, docket_key)
);

CREATE INDEX IF NOT EXISTS observations_docket ON observation_dockets(docket_key);

CREATE TABLE IF NOT EXISTS relationship_queue (
    event_id TEXT PRIMARY KEY REFERENCES observations(id)
);

PRAGMA user_version = 2;
