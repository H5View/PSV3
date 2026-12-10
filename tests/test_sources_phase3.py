"""Comprehensive unit tests for Phase III adapters, migrations, briefings, and operational metrics."""

import json
import sqlite3
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient

from phantom.briefings import briefing
from phantom.config import load_settings
from phantom.engine import Engine
from phantom.engine.catalog import (
    ARCHIVE_SOURCES, ROLLING_FEEDS, SOURCE_NAMES, SOURCES, active_sources, supports_archive,
)
from phantom.engine.expansion_documents import (
    EiaTodayEnergy, FederalReserveMonetary, GovInfoLaws, NasaResearch, NoaaSpaceWeather, SecDisclosures,
    SmithsonianVolcanoes, UnitedKingdomDiplomacy, UsaSpendingContracts, UsgsPublications,
)
from phantom.engine.expansion_series import (
    BankOfCanadaRates, ComtradeExports, EiaPetroleum, GlobalTemperature, TreasuryAuctions, UsDroughtMonitor,
    WorldBankIndicators,
)
from phantom.engine.geography import source_countries
from phantom.engine.http import FetchError
from phantom.engine.public_sources import BureauOfLaborStatistics, Gdacs, NasaEonet, NewsFeed, TreasuryMarkets, TreasurySpending
from phantom.engine.queue import Queue
from phantom.models import IntelligenceEvent, SourceReference
from phantom.publishing import migrate, open_store
from phantom.web import create_app


class CatalogAndConfigTests(unittest.TestCase):
    def test_catalog_counts_unique_ids_and_archive_classification(self):
        self.assertEqual(len(SOURCES), 30)
        self.assertEqual(len(SOURCE_NAMES), 31)
        self.assertEqual(len({source.id for source in SOURCES}), 30)
        self.assertEqual(len(active_sources("ops@example.com")), 31)
        self.assertIn("sec-corporate-filings", ARCHIVE_SOURCES)
        self.assertIn("eia-today", ARCHIVE_SOURCES)
        self.assertIn("fed-monetary", ARCHIVE_SOURCES)
        self.assertNotIn("un-news", ARCHIVE_SOURCES)
        self.assertIn("un-news", ROLLING_FEEDS)
        self.assertTrue(supports_archive(EiaTodayEnergy()))
        self.assertFalse(supports_archive(NewsFeed("un-news", "UN News", "global-affairs", "https://news.un.org/rss.xml")))

    def test_source_countries_translates_iso3_and_ignores_unknown_tokens(self):
        self.assertEqual(source_countries("USA, vut; invalid, USA"), ("US", "VU"))
        self.assertEqual(source_countries(None), ())

    def test_sec_requires_contact_email_in_settings(self):
        with unittest.mock.patch.dict("os.environ", {"PS_SOURCES": "sec-corporate-filings"}, clear=False):
            with unittest.mock.patch("phantom.config.os.environ", {"PS_SOURCES": "sec-corporate-filings"}):
                with self.assertRaisesRegex(ValueError, "PS_SEC_CONTACT"):
                    load_settings()


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 11, 1, tzinfo=UTC)
        self.end = datetime(2026, 11, 30, 23, 59, tzinfo=UTC)

    def test_news_feed_handles_empty_description_and_extracts_citations(self):
        feed = NewsFeed("gao-reports", "GAO", "government", "https://www.gao.gov/rss/reports.xml")
        xml = (
            b"<rss version='2.0' xmlns:content='http://purl.org/rss/1.0/modules/content/'>"
            b"<channel><item>"
            b"<title>Audit Report</title>"
            b"<link>http://www.gao.gov/products/gao-26-100</link>"
            b"<guid>gao-26-100</guid>"
            b"<pubDate>Tue, 10 Nov 2026 12:00:00 +0000</pubDate>"
            b"<description/>"
            b"<content:encoded>&lt;p&gt;See &lt;a href='https://www.congress.gov/bill/119th/1'&gt;bill&lt;/a&gt;&lt;/p&gt;</content:encoded>"
            b"</item></channel></rss>"
        )
        client = Mock()
        client.request_bytes.return_value = xml
        items = feed.fetch(client, self.start, self.end)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].draft.sources[0].url, "https://www.gao.gov/products/gao-26-100")
        self.assertEqual(items[0].citation_urls, ("https://www.congress.gov/bill/119th/1",))

    def test_treasury_spending_bls_cpi_and_treasury_markets(self):
        client = Mock()
        client.request.side_effect = None
        client.request.return_value = {
            "data": [
                {"record_type_cd": "SL", "data_type_cd": "S", "classification_desc": "FY 2027"},
                {"record_type_cd": "MTH", "classification_desc": "November", "current_month_gross_outly_amt": "539677165722.83"},
            ],
            "meta": {"total-pages": 1},
        }
        spending = TreasurySpending().fetch(client, self.start, self.end)
        self.assertEqual(len(spending), 1)
        self.assertEqual(spending[0].draft.published_precision, "observation-date")
        self.assertIn("$539,677,165,722.83", spending[0].draft.summary)

        client.request.side_effect = None
        client.request.return_value = {
            "status": "REQUEST_SUCCEEDED",
            "Results": {"series": [{"seriesID": "CUUR0000SA0", "data": [{"year": "2026", "period": "M11", "value": "336.040"}]}]},
        }
        cpi = BureauOfLaborStatistics().fetch(client, self.start, self.end)
        self.assertEqual(len(cpi), 1)
        self.assertIn("336.040", cpi[0].draft.summary)

        client.request_bytes.return_value = (
            b"<feed xmlns='http://www.w3.org/2005/Atom' xmlns:m='http://schemas.microsoft.com/ado/2007/08/dataservices/metadata' "
            b"xmlns:d='http://schemas.microsoft.com/ado/2007/08/dataservices'>"
            b"<entry><content><m:properties>"
            b"<d:NEW_DATE>2026-11-12T00:00:00</d:NEW_DATE>"
            b"<d:BC_2YEAR>4.10</d:BC_2YEAR><d:BC_10YEAR>4.45</d:BC_10YEAR><d:BC_30YEAR>4.65</d:BC_30YEAR>"
            b"</m:properties></content></entry></feed>"
        )
        yields = TreasuryMarkets().fetch(client, self.start, self.end)
        self.assertEqual(len(yields), 1)
        self.assertIn("10-year 4.45%", yields[0].draft.summary)

    def test_gdacs_and_eonet_shared_identifier_mapping(self):
        client = Mock()
        client.request_bytes.return_value = (
            b"<rss version='2.0' xmlns:gdacs='http://www.gdacs.org' xmlns:georss='http://www.georss.org/georss'>"
            b"<channel><item>"
            b"<title>Wildfire in Australia</title>"
            b"<link>https://www.gdacs.org/report.aspx?eventtype=WF&amp;eventid=1034334</link>"
            b"<pubDate>Tue, 10 Nov 2026 10:00:00 +0000</pubDate>"
            b"<description/>"
            b"<gdacs:eventtype>WF</gdacs:eventtype><gdacs:eventid>1034334</gdacs:eventid>"
            b"<gdacs:alertlevel>Green</gdacs:alertlevel><gdacs:iso3>AUS</gdacs:iso3>"
            b"<georss:point>-33.8 151.2</georss:point>"
            b"</item></channel></rss>"
        )
        gdacs_obs = Gdacs().fetch(client, self.start, self.end)
        self.assertEqual(len(gdacs_obs), 1)
        self.assertEqual(gdacs_obs[0].draft.countries, ["AU"])

        client.request.side_effect = None
        client.request.return_value = {
            "events": [{
                "id": "EONET_26969",
                "title": "Australia Fire",
                "link": "https://eonet.gsfc.nasa.gov/api/v3/events/EONET_26969",
                "categories": [{"title": "Wildfires"}],
                "sources": [{"url": "https://www.gdacs.org/report.aspx?eventtype=WF&eventid=1034334"}],
                "geometry": [{"date": "2026-11-10T10:00:00Z", "type": "Point", "coordinates": [151.2, -33.8]}],
            }]
        }
        eonet_obs = NasaEonet().fetch(client, self.start, self.end)
        self.assertEqual(eonet_obs[0].canonical_id, gdacs_obs[0].draft.id)

    def test_govinfo_uk_fcdo_and_sec_disclosures(self):
        client = Mock()
        client.request_bytes.side_effect = [
            b"<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>"
            b"<url><loc>https://www.govinfo.gov/app/details/PLAW-119publ42</loc><lastmod>2026-11-12T00:00:00Z</lastmod></url>"
            b"</urlset>",
            b"<mods xmlns='http://www.loc.gov/mods/v3'>"
            b"<originInfo><dateIssued>2026-11-12</dateIssued></originInfo>"
            b"<titleInfo type='alternative'><title>Example Public Law</title></titleInfo>"
            b"<bill congress='119' type='HR' number='123'/>"
            b"</mods>",
        ]
        laws = GovInfoLaws().fetch(client, self.start, self.end)
        self.assertEqual(len(laws), 1)
        self.assertEqual(laws[0].draft.countries, ["US"])
        self.assertEqual(len(laws[0].draft.entities), 2)

        client.request.side_effect = None
        client.request.return_value = {
            "total": 1,
            "results": [{
                "link": "/government/news/uk-statement",
                "title": "UK Foreign Office statement",
                "description": "Diplomatic update.",
                "public_timestamp": "2026-11-15T09:00:00Z",
                "world_locations": [{"iso2": "GB"}, {"iso2": "FR"}],
            }],
        }
        uk = UnitedKingdomDiplomacy().fetch(client, self.start, self.end)
        self.assertEqual(uk[0].draft.countries, ["GB", "FR"])

        client.request.side_effect = [
            {
                "name": "Example Corp",
                "filings": {
                    "recent": {
                        "accessionNumber": ["0000320193-26-000010", "0000320193-26-000011"],
                        "form": ["10-K", "4"],
                        "filingDate": ["2026-11-05", "2026-11-05"],
                        "primaryDocument": ["form10k.htm", "form4.xml"],
                        "primaryDocDescription": ["Annual report", "Form 4"],
                    },
                    "files": [],
                },
            },
            *(({"name": "Other", "filings": {"recent": {
                "accessionNumber": [], "form": [], "filingDate": [], "primaryDocument": [], "primaryDocDescription": [],
            }, "files": []}}) for _ in range(5)),
        ]
        sec = SecDisclosures("ops@example.com").fetch(client, self.start, self.end)
        self.assertEqual(len(sec), 1)
        self.assertEqual(sec[0].draft.entities[0].kind, "company")

    def test_usaspending_fed_monetary_and_eia_today_archive(self):
        client = Mock()
        client.request.side_effect = None
        client.request.return_value = {
            "page_metadata": {"hasNext": False},
            "results": [{
                "internal_id": 991,
                "generated_internal_id": "CONT_AWD_991",
                "Award ID": "FA8650-26-C-0001",
                "Recipient Name": "Example Aerospace",
                "Transaction Amount": 15_000_000,
                "Awarding Agency": "Department of Defense",
                "Action Date": "2026-11-08",
                "awarding_agency_id": 12,
                "recipient_id": "rec-9",
            }],
        }
        contracts = UsaSpendingContracts().fetch(client, self.start, self.end)
        self.assertEqual(len(contracts), 1)
        self.assertEqual({e.kind for e in contracts[0].draft.entities}, {"contract", "agency", "company"})

        client.request_bytes.side_effect = [
            b"<rss version='2.0'><channel></channel></rss>",
            b"<a href='/newsevents/pressreleases/monetary20261105a.htm'>Statement</a>",
        ]
        fed = FederalReserveMonetary().fetch(client, self.start, self.end)
        self.assertEqual(len(fed), 1)
        self.assertEqual(fed[0].draft.countries, ["US"])

        client.request_bytes.side_effect = [
            b"<rss version='2.0'><channel></channel></rss>",
            b"<div><span class='date'>November 14, 2026</span><a href='detail.php?id=68610'>Grid capacity note</a></div>",
        ]
        eia = EiaTodayEnergy().fetch(client, self.start, self.end)
        self.assertEqual(len(eia), 1)
        self.assertEqual(eia[0].draft.headline, "Grid capacity note")

    def test_usgs_pubs_nasa_ntrs_smithsonian_and_space_weather(self):
        client = Mock()
        client.request.side_effect = None
        client.request.return_value = {
            "records": [{
                "id": 7001,
                "indexId": "sir20261001",
                "title": "Aquifer study",
                "docAbstract": "<p>Groundwater levels.</p>",
                "displayToPublicDate": "2026-11-11T00:00:00Z",
            }]
        }
        self.assertEqual(len(UsgsPublications().fetch(client, self.start, self.end)), 1)

        client.request.side_effect = None
        client.request.return_value = {
            "results": [{
                "id": 2026001,
                "title": "Propulsion report",
                "distribution": "PUBLIC",
                "stiType": "TECHNICAL_MEMORANDUM",
                "created": "2026-11-12T00:00:00Z",
                "abstract": "Test firing results.",
            }]
        }
        self.assertEqual(len(NasaResearch().fetch(client, self.start, self.end)), 1)

        client.request_bytes.return_value = (
            b"<rss version='2.0' xmlns:georss='http://www.georss.org/georss'><channel><item>"
            b"<title>Etna (Italy) - Report for 11 November-17 November 2026</title>"
            b"<guid>https://volcano.si.edu/volcano.cfm?vn=211060#20261118</guid>"
            b"<pubDate>Wed, 18 Nov 2026 12:00:00 +0000</pubDate>"
            b"<description>Ash plume reported.</description>"
            b"<georss:point>37.748 14.999</georss:point>"
            b"</item></channel></rss>"
        )
        volcanoes = SmithsonianVolcanoes().fetch(client, self.start, self.end)
        self.assertEqual(len(volcanoes), 1)
        self.assertEqual(volcanoes[0].draft.countries, ["IT"])

        client.json.return_value = [
            {"time_tag": "2026-11-15T00:00:00Z", "Kp": 3.33},
            {"time_tag": "2026-11-15T03:00:00Z", "Kp": 5.0},
        ]
        kp = NoaaSpaceWeather().fetch(client, self.start, self.end)
        self.assertEqual(len(kp), 1)
        self.assertIn("reached 5", kp[0].draft.headline)

    def test_economic_and_climate_series_adapters(self):
        client = Mock()
        start_y = datetime(2025, 1, 1, tzinfo=UTC)
        end_y = datetime(2025, 12, 31, tzinfo=UTC)

        client.json.side_effect = [
            [{"pages": 1, "lastupdated": "2026-07-01"},
             [{"country": {"id": "US", "value": "United States"}, "date": "2025", "value": 2.4}]],
            [{"pages": 1}, None],
        ]
        wb = WorldBankIndicators().fetch(client, start_y, end_y)
        self.assertEqual(len(wb), 1)
        self.assertEqual(wb[0].draft.countries, ["US"])

        client.request.side_effect = [
            {"data": [{"cmdCode": "TOTAL", "partnerCode": 0, "flowCode": "X", "primaryValue": 2_000_000_000_000}]},
            {"data": []},
            {"data": []},
        ]
        comtrade = ComtradeExports().fetch(client, start_y, end_y)
        self.assertEqual(len(comtrade), 1)
        self.assertEqual(comtrade[0].draft.countries, ["US"])

        client.request.side_effect = None
        client.request.return_value = {
            "observations": [
                {"d": "2026-11-01", "V39079": {"v": "2.50"}},
                {"d": "2026-11-05", "V39079": {"v": "2.25"}},
                {"d": "2026-11-06", "V39079": {"v": "2.25"}},
            ]
        }
        boc = BankOfCanadaRates().fetch(client, self.start, self.end)
        self.assertEqual(len(boc), 1)
        self.assertEqual(boc[0].draft.countries, ["CA"])

        eia_html = (
            "<table><tr><td class='B6'>2026-11</td>"
            "<td class='B5'>11/06</td><td class='B3'>13,400</td>"
            "<td class='B5'>11/13</td><td class='B3'>NA</td>"
            "</tr></table>"
        ).encode("latin-1")
        client.request_bytes.return_value = eia_html
        pet = EiaPetroleum().fetch(client, self.start, self.end)
        self.assertEqual(len(pet), 2)

        client.request_bytes.return_value = (
            b"MapDate,AreaOfInterest,D3,D4\n"
            b"20261110,CONUS,4.50,1.20\n"
            b"20261110,AK,0.00,0.00\n"
        )
        drought = UsDroughtMonitor().fetch(client, self.start, self.end)
        self.assertEqual(len(drought), 1)
        self.assertIn("4.50%", drought[0].draft.summary)

        client.request.side_effect = None
        client.request.return_value = {
            "description": {"base_period": "1901-2000"},
            "data": {"2026": {"departure": "1.18"}},
        }
        temp = GlobalTemperature().fetch(client, self.start, self.end)
        self.assertEqual(len(temp), 1)
        self.assertIn("+1.18", temp[0].draft.summary)

        client.request.side_effect = None
        client.request.return_value = {
            "meta": {"total-pages": 1},
            "data": [{
                "cusip": "912828ZT0",
                "security_type": "Note",
                "security_term": "10-Year",
                "auction_date": "2026-11-12",
                "total_accepted": "42000000000",
            }],
        }
        auctions = TreasuryAuctions().fetch(client, self.start, self.end)
        self.assertEqual(len(auctions), 1)
        self.assertEqual(auctions[0].draft.countries, ["US"])


class MigrationAndOperationalMetricsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1] / ".scratch" / f"ops-test-{uuid4().hex}"
        self.root.mkdir(parents=True)
        self.addCleanup(self.clean)
        self.dsn = f"sqlite:///{(self.root / 'published.sqlite3').as_posix()}"
        migrate(self.dsn)

    def clean(self):
        for path in self.root.iterdir():
            path.unlink()
        self.root.rmdir()

    def test_queue_upgrade_from_v1_preserves_observations_and_reprojects(self):
        queue_path = self.root / "engine.sqlite3"
        v1_sql = (Path(__file__).resolve().parents[1] / "phantom" / "engine" / "migrations" / "001_initial.sql").read_text()
        with closing(sqlite3.connect(queue_path)) as db, db:
            db.executescript(v1_sql)
            now = datetime.now(UTC).isoformat()
            db.execute("INSERT INTO source_state VALUES ('usgs-earthquakes', 'USGS', ?, ?, NULL, NULL)", (now, now))
            raw_obs = json.dumps({
                "draft": {
                    "id": "legacy-event-1",
                    "headline": "Legacy quake",
                    "summary": "USGS recorded a magnitude 5.1 earthquake.",
                    "category": "environment",
                    "sources": [{"source_id": "usgs-earthquakes", "external_id": "legacy-1", "name": "USGS",
                                 "url": "https://earthquake.usgs.gov/earthquakes/eventpage/legacy-1",
                                 "published_at": now, "published_precision": "event-time"}],
                    "published_at": now, "collected_at": now, "updated_at": now,
                    "significance": 50, "evidence_quality": "single-primary",
                },
                "evidence": "USGS recorded a magnitude 5.1 earthquake.",
                "context": "earthquake",
                "raw": {"properties": {"mag": 5.1}},
                "source_modified_at": now,
            })
            db.execute(
                "INSERT INTO observations (id, source_id, source_modified_at, fingerprint, raw_payload, collected_at, published_at, significance) "
                "VALUES ('legacy-event-1', 'usgs-earthquakes', ?, 'fp1', ?, ?, ?, 50)",
                (now, raw_obs, now, now),
            )
        engine = Engine(queue_path=queue_path, publish_dsn=self.dsn, sources=[])
        engine.normalize()
        engine.publish()
        self.assertEqual(open_store(self.dsn).get_event("legacy-event-1").headline, "Legacy quake")

    def test_publish_lag_destination_alerts_and_briefing_source_cap(self):
        now = datetime(2026, 11, 10, 18, 0, tzinfo=UTC)
        writer = open_store(self.dsn, writable=True)
        events = []
        for idx in range(4):
            events.append(IntelligenceEvent(
                id=f"ev-{idx}",
                headline=f"Headline {idx}",
                summary="Summary",
                category="science" if idx < 3 else "markets",
                sources=[SourceReference(
                    source_id="src-a" if idx < 3 else "src-b",
                    external_id=f"ext-{idx}",
                    name="Source",
                    url=f"https://example.test/{idx}",
                    published_at=now - timedelta(hours=idx),
                )],
                published_at=now - timedelta(hours=idx, minutes=1),
                collected_at=now,
                updated_at=now,
                significance=90 - idx,
                evidence_quality="single-primary",
            ))
        writer.publish(events, [])
        result = briefing(open_store(self.dsn), "daily", now.date(), now)
        self.assertEqual(len(result["developments"]), 3)
        self.assertEqual([item["id"] for item in result["developments"]], ["ev-0", "ev-1", "ev-3"])

        client = TestClient(create_app(database_url=self.dsn, assets=self.root, expected_sources=["un-news", "eia-today"]))
        fresh = client.get("/api/events").json()["freshness"]["sources"]
        by_id = {item["source_id"]: item for item in fresh}
        self.assertTrue(by_id["un-news"]["rolling_feed"])
        self.assertFalse(by_id["un-news"]["archive_supported"])
        self.assertTrue(by_id["eia-today"]["archive_supported"])

        from test_engine import earthquake
        source = Mock(spec=["id", "name", "overlap", "fetch"])
        source.id = "usgs-earthquakes"
        source.name = "U.S. Geological Survey"
        source.overlap = timedelta(days=1)
        source.fetch.side_effect = [[earthquake()], FetchError("upstream error")]
        engine = Engine(queue_path=self.root / "queue.sqlite3", publish_dsn=self.dsn,
                        cloud_dsn="postgresql://missing.invalid/phantom?sslmode=verify-full",
                        sources=[source], backfill_days=2)
        engine.collect()
        engine.normalize()
        engine.publish()
        status = engine.status()
        self.assertIn("destinations", status["operations"])
        self.assertEqual(status["operations"]["destinations"]["local"]["pending_events"], 0)
        self.assertEqual(status["operations"]["destinations"]["cloud"]["pending_events"], 1)
        self.assertIsNotNone(status["operations"]["destinations"]["cloud"]["publish_lag_seconds"])
        self.assertEqual(status["operations"]["destinations"]["cloud"]["state"], "failed")
        alert_kinds = {alert["kind"] for alert in status["operations"]["alerts"]}
        self.assertEqual(alert_kinds, {"source", "destination"})


if __name__ == "__main__":
    unittest.main()
