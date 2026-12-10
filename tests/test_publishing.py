import sqlite3
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from phantom.models import IntelligenceEvent, Location, SourceReference, SourceStatus
from phantom.publishing import PublicationError, migrate, open_store
from phantom.web import create_app


class PublishingTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).resolve().parents[1] / ".scratch"
        scratch.mkdir(exist_ok=True)
        self.directory = scratch / f"publishing-{uuid4().hex}"
        self.directory.mkdir()
        self.addCleanup(self.clean_directory)
        self.dbfile = self.directory / "publication test.sqlite3"
        self.dsn = f"sqlite:///{self.dbfile.as_posix()}"
        migrate(self.dsn)
        self.writer = open_store(self.dsn, writable=True)
        self.reader = open_store(self.dsn)
        self.now = datetime.now(UTC) - timedelta(minutes=1)

    def clean_directory(self):
        for file in self.directory.iterdir():
            file.unlink()
        self.directory.rmdir()

    def event(self, event_id="record-1", *, published_at=None, significance=82, **changes):
        published_at = published_at or self.now - timedelta(hours=2)
        return IntelligenceEvent(
            id=event_id,
            headline=changes.pop("headline", "Test bulletin"),
            summary="A synthetic record used only inside this test.",
            category=changes.pop("category", "science"),
            sources=[SourceReference(
                source_id="source",
                external_id=event_id,
                name="Test source",
                url="https://example.test/bulletin",
                published_at=published_at,
            )],
            published_at=published_at,
            collected_at=self.now,
            updated_at=changes.pop("updated_at", self.now),
            significance=significance,
            evidence_quality="single-primary",
            **changes,
        )

    def source(self, last_success_at, source_id="source"):
        return SourceStatus(source_id=source_id, name="Test source", last_success_at=last_success_at)

    def test_migration_and_publication_are_idempotent(self):
        migrate(self.dsn)
        original = self.event()
        updated = self.event(headline="Revised bulletin", updated_at=self.now + timedelta(seconds=20))
        newest = self.source(self.now)
        older = self.source(self.now - timedelta(days=1))

        self.writer.publish([original], [older])
        self.writer.publish([updated], [newest])
        self.writer.publish([original, updated], [older])

        self.assertEqual(self.reader.list_events(), ([updated], [newest]))
        self.assertEqual(self.reader.get_event(updated.id), updated)
        self.assertIsNone(self.reader.get_event("missing"))
        with self.assertRaises(PublicationError):
            self.reader.publish([original], [])

    def test_write_failure_rolls_back_earlier_events(self):
        with closing(sqlite3.connect(self.dbfile)) as connection, connection:
            connection.execute("""
                CREATE TRIGGER refuse_sources BEFORE INSERT ON sources
                BEGIN
                    SELECT RAISE(ABORT, 'test transaction failure');
                END
            """)
        with self.assertRaises(PublicationError):
            self.writer.publish([self.event()], [self.source(self.now)])
        self.assertEqual(self.reader.list_events(), ([], []))

    def test_missing_database_does_not_get_created_by_reader(self):
        missing = self.directory / "missing.sqlite3"
        reader = open_store(f"sqlite:///{missing.as_posix()}")
        with self.assertRaises(PublicationError):
            reader.check()
        self.assertFalse(missing.exists())

    def test_postgres_publisher_requires_hostname_verification(self):
        dsn = "postgresql://writer@database.example.test/phantom"
        with self.assertRaisesRegex(ValueError, "sslmode=verify-full"):
            open_store(dsn + "?sslmode=require", writable=True)
        with self.assertRaisesRegex(ValueError, "require TLS"):
            open_store(dsn + "?sslmode=prefer")
        open_store(dsn + "?sslmode=verify-full", writable=True)

    def test_public_filtering_detail_and_stale_retention(self):
        old = self.event("old", published_at=self.now - timedelta(days=3), significance=99)
        one = self.event("one", significance=90)
        two = self.event("two", significance=80)
        government = self.event("gov", category="government")
        ancient = self.source(self.now - timedelta(hours=8))
        self.writer.publish([old, one, two, government], [ancient])
        client = TestClient(create_app(
            database_url=self.dsn, assets=self.directory, expected_sources=["source", "pending"]
        ))

        self.assertEqual(client.get("/healthz").json(), {"status": "ok"})
        query = {"category": "science", "hours": 24, "min_significance": 80, "limit": 1}
        first = client.get("/api/events", params=query)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["cache-control"], "no-store")
        data = first.json()
        self.assertEqual([event["id"] for event in data["events"]], ["one"])
        self.assertEqual(data["next_offset"], 1)
        self.assertEqual(data["freshness"]["state"], "stale")
        self.assertEqual(
            {source["source_id"]: source["state"] for source in data["freshness"]["sources"]},
            {"source": "stale", "pending": "unavailable"},
        )

        second = client.get("/api/events", params={**query, "offset": data["next_offset"]})
        self.assertEqual([event["id"] for event in second.json()["events"]], ["two"])
        self.assertIsNone(second.json()["next_offset"])
        self.assertEqual(client.get("/api/events/old").json()["id"], "old")
        self.assertEqual(client.get("/api/events/missing").status_code, 404)
        self.assertEqual(client.get("/api/events", params={"category": "invalid"}).status_code, 422)
        self.assertEqual(client.post("/api/events", json={}).status_code, 405)

    def test_freshness_accounts_for_empty_collections_and_missing_sources(self):
        client = TestClient(create_app(
            database_url=self.dsn, assets=self.directory, expected_sources=["source", "pending"]
        ))
        self.assertEqual(client.get("/api/events").json()["freshness"]["state"], "unavailable")
        self.writer.publish([], [self.source(self.now)])
        self.assertEqual(client.get("/api/events").json()["freshness"]["state"], "stale")
        self.writer.publish([], [self.source(self.now, "pending")])
        data = client.get("/api/events").json()
        self.assertEqual(data["freshness"]["state"], "fresh")
        self.assertEqual(data["events"], [])

    def test_mapped_feed_excludes_unlocated_events_before_pagination(self):
        missing = self.event("unlocated", significance=99)
        located = self.event("located", significance=75, location=Location(
            label="Source point", precision="exact", latitude=0, longitude=0,
        ))
        self.writer.publish([missing, located], [])
        client = TestClient(create_app(database_url=self.dsn, assets=self.directory))
        result = client.get("/api/events", params={"mapped_only": True, "limit": 1}).json()
        self.assertEqual([event["id"] for event in result["events"]], ["located"])
        self.assertIsNone(result["next_offset"])

    def test_missing_database_returns_503_and_static_still_serves(self):
        (self.directory / "index.html").write_text("<h1>Dashboard</h1>", encoding="utf-8")
        missing_dsn = f"sqlite:///{(self.directory / 'missing.sqlite3').as_posix()}"
        client = TestClient(create_app(database_url=missing_dsn, assets=self.directory))
        self.assertEqual(client.get("/").status_code, 200)
        self.assertIn("<h1>Dashboard</h1>", client.get("/").text)
        self.assertEqual(client.get("/healthz").status_code, 503)
        self.assertEqual(client.get("/api/events").status_code, 503)


if __name__ == "__main__":
    unittest.main()
