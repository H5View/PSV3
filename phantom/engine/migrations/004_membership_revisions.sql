CREATE TABLE moved_events (
    from_id TEXT PRIMARY KEY,
    to_id TEXT NOT NULL
);

CREATE TRIGGER schedule_event_membership AFTER UPDATE OF canonical_id ON observations
WHEN COALESCE(NEW.canonical_id, NEW.id) <> COALESCE(OLD.canonical_id, OLD.id)
BEGIN
    INSERT OR REPLACE INTO moved_events VALUES (COALESCE(OLD.canonical_id, OLD.id), COALESCE(NEW.canonical_id, NEW.id));
    INSERT OR IGNORE INTO dirty_events VALUES (COALESCE(OLD.canonical_id, OLD.id));
    INSERT OR IGNORE INTO dirty_events SELECT DISTINCT COALESCE(o.canonical_id, o.id)
        FROM observation_links own JOIN observation_links other ON other.url = own.url AND other.role <> own.role
        JOIN observations o ON o.id = other.event_id WHERE own.event_id = NEW.id;
END;

DROP TABLE publication_receipts;
PRAGMA user_version = 4;
