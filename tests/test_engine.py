import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from urllib.error import HTTPError
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

from phantom.engine import Engine
from phantom.engine.correlation import Scoring
from phantom.engine.http import FetchError, JsonClient, NoContent
from phantom.engine.ollama import InvalidAnalysis, Ollama
from phantom.engine.sources import FederalRegister, UsgsEarthquakes
from phantom.publishing import migrate, open_store


def earthquake():
    raw = {
        "id": "source-fixture",
        "properties": {
            "mag": 5.4, "place": "Test location", "time": 1_789_500_000_000, "updated": 1_789_500_000_100,
            "url": "https://earthquake.usgs.gov/earthquakes/eventpage/source-fixture",
        },
        "geometry": {"type": "Point", "coordinates": [168.0, -17.0, 30]},
    }
    return UsgsEarthquakes().normalize(raw)


def rule(record_id, docket):
    return FederalRegister().normalize({
        "document_number": record_id,
        "title": f"Test rule {record_id}",
        "type": "Rule",
        "publication_date": "2026-09-16",
        "pdf_url": f"https://www.govinfo.gov/content/pkg/FR-2026-09-16/pdf/{record_id}.pdf",
        "docket_ids": [docket] if docket else [],
        "regulation_id_numbers": ["2120-AA64"],
    })


class SourceTests(unittest.TestCase):
    def test_empty_usgs_window_is_successful(self):
        end = datetime.now(UTC)
        client = Mock()
        client.request.side_effect = NoContent("HTTP 204 from earthquake.usgs.gov")
        self.assertEqual(UsgsEarthquakes().fetch(client, end - timedelta(hours=1), end), [])

    def test_federal_register_accepts_its_weekend_response(self):
        end = datetime.now(UTC)
        client = Mock()
        client.request.return_value = {"description": "Documents published over the weekend", "count": 0}
        self.assertEqual(FederalRegister().fetch(client, end - timedelta(days=2), end), [])
        client.request.return_value = {"count": 1}
        with self.assertRaises(FetchError):
            FederalRegister().fetch(client, end - timedelta(days=2), end)

    def test_ollama_rejects_quotes_absent_from_source(self):
        observation = earthquake()
        client = Mock()
        model = Ollama(client, "http://127.0.0.1:11434", "test-model")
        client.request.return_value = {"message": {"content": '{"quote":"A statement that was made up","angle":"scope"}'}}
        with self.assertRaises(InvalidAnalysis):
            model.analyze(observation)
        client.request.return_value = {"message": {"content": '{"quote":"USGS recorded a magnitude 5.4 earthquake","angle":"follow-up"}'}}
        why, excerpt = model.analyze(observation)
        self.assertIn("Subsequent USGS revisions", why)
        self.assertIn("USGS recorded a magnitude 5.4 earthquake", excerpt)


class QueueTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).resolve().parents[1] / ".scratch"
        scratch.mkdir(exist_ok=True)
        self.directory = scratch / f"engine-{uuid4().hex}"
        self.directory.mkdir()
        self.addCleanup(self.clean_directory)
        self.dsn = f"sqlite:///{(self.directory / 'published.sqlite3').as_posix()}"
        self.queue_path = self.directory / "engine.sqlite3"
        migrate(self.dsn)

    def clean_directory(self):
        for file in self.directory.iterdir():
            file.unlink()
        self.directory.rmdir()

    def engine(self, source, **kwargs):
        return Engine(queue_path=self.queue_path, publish_dsn=self.dsn, sources=[source], **kwargs)

    def test_checkpoint_restart_and_publication_are_idempotent(self):
        source = UsgsEarthquakes()
        item = earthquake()
        source.fetch = Mock(side_effect=[[item], FetchError("offline")])
        engine = self.engine(source, backfill_days=2)
        self.assertEqual(engine.collect()[source.id]["state"], "failed")
        checkpoint = engine.status()["sources"][0]
        self.assertIsNone(checkpoint["last_success_at"])
        self.assertEqual(engine.status()["observations"], 1)

        source.fetch = Mock(return_value=[item])
        engine = self.engine(source, backfill_days=2)
        self.assertEqual(engine.collect()[source.id]["state"], "complete")
        self.assertEqual(source.fetch.call_args_list[0].args[1], datetime.fromisoformat(checkpoint["cursor_at"]))
        self.assertEqual(engine.process()["normalized"], 1)
        self.assertEqual(engine.publish()["local"]["events"], 1)
        self.assertEqual(engine.publish()["local"]["events"], 0)
        accepted = open_store(self.dsn).get_event(item.draft.id)
        self.assertEqual(accepted.location.latitude, -17.0)
        self.assertEqual(accepted.published_precision, "event-time")

    def test_pending_cloud_delivery_replays_after_failure(self):
        source = UsgsEarthquakes()
        item = earthquake()
        source.fetch = Mock(return_value=[item])
        cloud_dsn = "postgresql://test.example/phantom?sslmode=verify-full"
        engine = self.engine(source, backfill_days=1, cloud_dsn=cloud_dsn)
        engine.collect()
        engine.process()
        cloud = Mock()
        cloud.publish.side_effect = [RuntimeError("interrupted after remote acceptance"), None, None]
        with patch("phantom.engine.open_store", side_effect=lambda dsn, **kw: cloud if dsn == cloud_dsn else open_store(dsn, **kw)):
            self.assertEqual(engine.publish()["local"]["events"], 1)
            self.assertEqual(engine.publish()["cloud"]["events"], 1)
            self.assertEqual(engine.publish()["cloud"]["events"], 0)
        submissions = [call.args[0] for call in cloud.publish.call_args_list if call.args[0]]
        self.assertEqual(submissions[0], submissions[1])
        self.assertEqual(submissions[1][0].id, item.draft.id)

    def test_docket_evidence_links_records_and_removes_revised_links(self):
        source = FederalRegister()
        adopted = rule("2026-11111", "Docket No. FAA-2026-1111")
        proposed = rule("2026-11112", "Docket ID: FAA-2026-1111")
        unrelated = rule("2026-11113", "Docket No. FAA-2026-9999")
        source.fetch = Mock(return_value=[adopted, proposed, unrelated])
        engine = self.engine(source, backfill_days=1)
        self.assertEqual(engine.collect()[source.id]["changed"], 3)
        self.assertEqual(engine.process()["linked"], 2)
        engine.publish()
        reader = open_store(self.dsn)
        self.assertEqual(reader.get_event(adopted.draft.id).related_event_ids, [proposed.draft.id])
        self.assertEqual(reader.get_event(proposed.draft.id).related_event_ids, [adopted.draft.id])
        self.assertEqual(reader.get_event(unrelated.draft.id).related_event_ids, [])

        source.fetch.return_value = [rule("2026-11112", None)]
        self.assertEqual(engine.collect()[source.id]["changed"], 1)
        engine.process()
        engine.publish()
        self.assertEqual(reader.get_event(adopted.draft.id).related_event_ids, [])
        self.assertEqual(reader.get_event(proposed.draft.id).related_event_ids, [])

    def test_corroborating_records_can_merge_and_split_without_duplicate_feed_rows(self):
        primary = UsgsEarthquakes()
        secondary = FederalRegister()
        left = earthquake()
        right = rule("2026-22222", None)
        primary.fetch = Mock(return_value=[left])
        secondary.fetch = Mock(return_value=[right])
        engine = Engine(queue_path=self.queue_path, publish_dsn=self.dsn, sources=[primary, secondary],
                        backfill_days=1, scoring=Scoring(shared_identifier_bonus=7))
        reader = open_store(self.dsn)
        engine.cycle()
        self.assertEqual(len(reader.list_events()[0]), 2)

        # A new explicit reference to the primary event arrives.
        revision = right.model_copy(update={"canonical_id": left.draft.id})
        secondary.fetch.return_value = [revision]
        engine.cycle()
        merged = reader.get_event(left.draft.id)
        self.assertEqual(len(reader.list_events()[0]), 1)
        self.assertEqual(reader.get_event(right.draft.id).id, merged.id)
        self.assertEqual(len(merged.sources), 2)
        self.assertEqual(merged.evidence_quality, "shared-primary")
        self.assertIn(7, [factor.points for factor in merged.score_factors])

        # A correction removes the evidence of shared identity.
        secondary.fetch.return_value = [right]
        engine.cycle()
        self.assertEqual(len(reader.list_events()[0]), 2)
        self.assertEqual(reader.get_event(right.draft.id).id, right.draft.id)
        self.assertEqual(len(reader.get_event(left.draft.id).sources), 1)
        self.assertEqual(engine.publish()["local"]["events"], 0)

    def test_exact_citation_connects_separate_categories(self):
        primary = UsgsEarthquakes()
        secondary = FederalRegister()
        left = earthquake()
        right = rule("2026-33333", None).model_copy(update={"citation_urls": (left.draft.sources[0].url,)})
        primary.fetch = Mock(return_value=[left])
        secondary.fetch = Mock(return_value=[right])
        engine = Engine(queue_path=self.queue_path, publish_dsn=self.dsn,
                        sources=[primary, secondary], backfill_days=1)
        engine.cycle()
        reader = open_store(self.dsn)
        self.assertEqual(len(reader.list_events()[0]), 2)
        self.assertEqual(reader.get_event(left.draft.id).relationships[0].event_id, right.draft.id)
        self.assertEqual(reader.get_event(right.draft.id).relationships[0].event_id, left.draft.id)
        self.assertIn("directly cites", reader.get_event(right.draft.id).relationships[0].basis)

        secondary.fetch.return_value = [right.model_copy(update={"citation_urls": ()})]
        engine.cycle()
        self.assertEqual(reader.get_event(left.draft.id).relationships, [])
        self.assertEqual(reader.get_event(right.draft.id).relationships, [])

    def test_invalid_ai_keeps_source_facts_and_schedules_a_delayed_retry(self):
        source = UsgsEarthquakes()
        item = earthquake()
        source.fetch = Mock(return_value=[item])
        model = Mock(model="test-model")
        model.check.return_value = "ready"
        model.analyze.side_effect = InvalidAnalysis("invalid response")
        engine = self.engine(source, backfill_days=1, model=model)
        result = engine.cycle()
        self.assertEqual(result["processing"]["rejected"], 1)
        self.assertIsNone(open_store(self.dsn).get_event(item.draft.id).analysis)
        self.assertEqual(engine.enrich()["rejected"], 0)
        self.assertEqual(model.analyze.call_count, 1)

    def test_rate_limit_defers_source_without_advancing_cursor(self):
        source = UsgsEarthquakes()
        until = datetime.now(UTC) + timedelta(minutes=15)
        source.fetch = Mock(side_effect=FetchError("HTTP 429", retry_at=until))
        engine = self.engine(source, backfill_days=1)
        self.assertEqual(engine.collect()[source.id]["state"], "failed")
        prior = engine.queue.status()["sources"][0]
        self.assertEqual(self.engine(source, backfill_days=1).collect()[source.id]["state"], "rate-limited")
        self.assertEqual(engine.queue.status()["sources"][0], prior)
        self.assertEqual(source.fetch.call_count, 1)

    def test_http_cache_survives_restart_and_revalidates(self):
        path = self.directory / "cache.sqlite3"
        endpoint = "https://example.test/feed"
        first = JsonClient(Event(), cache_path=path)
        first.opener.open = MagicMock()
        response = first.opener.open.return_value.__enter__.return_value
        response.status = 200
        response.headers = {"ETag": '"feed-v1"'}
        response.read.return_value = b'{"items":[]}'
        with patch("phantom.engine.http.time.time", return_value=1000):
            self.assertEqual(first.request(endpoint, cache_seconds=60), {"items": []})

        restarted = JsonClient(Event(), cache_path=path)
        restarted.opener.open = Mock(side_effect=HTTPError(endpoint, 304, "Unchanged", {}, None))
        with patch("phantom.engine.http.time.time", return_value=1050):
            self.assertEqual(restarted.request(endpoint, cache_seconds=60), {"items": []})
        restarted.opener.open.assert_not_called()
        with patch("phantom.engine.http.time.time", return_value=1061):
            self.assertEqual(restarted.request(endpoint, cache_seconds=60), {"items": []})
        sent_request = restarted.opener.open.call_args.args[0]
        self.assertEqual(sent_request.get_header("If-none-match"), '"feed-v1"')
