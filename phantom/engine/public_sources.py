"""Keyless official feeds and datasets used by the collection scheduler."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlsplit
from xml.etree import ElementTree as ET

from phantom.models import Category, EntityLink, IntelligenceEvent, LinkEvidence, Location, SourceReference, TimePrecision

from .geography import source_countries
from .http import FetchError, JsonClient
from .sources import FederalRegister, Observation, UsgsEarthquakes, _items, _number, _source_url, _text, event_id


def report(
    source, external_id: str, headline: str, summary: str, url: str, date_at: datetime, raw: dict, *,
    precision: TimePrecision = "instant", modified: datetime | None = None, location: Location | None = None,
    canonical_id: str | None = None, citations: tuple[str, ...] = (), references: list[SourceReference] | None = None,
    countries: tuple[str, ...] = (), entities: tuple[tuple[str, str, str, str, str], ...] = (),
) -> Observation:
    now = datetime.now(UTC)
    source_ref = SourceReference(
        source_id=source.id, external_id=external_id, name=source.name, url=url, published_at=date_at,
        published_precision=precision,
    )
    links = [
        EntityLink(id=entity_id(kind, key), kind=kind, label=_text(label, 240), role=role,
                   evidence=[LinkEvidence(source=source_ref, field=field, value=_text(key, 400))])
        for kind, key, label, role, field in entities if key and label
    ]
    draft = IntelligenceEvent(
        id=event_id(source.id, external_id), headline=_text(headline, 320), summary=summary, category=source.category,
        location=location, sources=[source_ref, *(references or [])], published_at=date_at, collected_at=now,
        updated_at=now, significance=45, evidence_quality="single-primary", published_precision=precision,
        countries=list(countries), entities=links,
    )
    return Observation(
        draft=draft, evidence=f"{draft.headline}\n{summary}", context="report", raw=raw,
        source_modified_at=modified or date_at, canonical_id=canonical_id, citation_urls=citations,
    )


def entity_id(kind: str, authority_key: str) -> str:
    return f"{kind}:{event_id('entity', authority_key.casefold())}"


class FeedMarkup(HTMLParser):
    def __init__(self, markup: str):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[str] = []
        self.feed(markup)
        self.close()

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a" and (url := dict(attrs).get("href")):
            self.links.append(url)


def _xml(payload: bytes, root_tag: str) -> ET.Element:
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", payload, re.IGNORECASE):
        raise FetchError("Document type declarations are disallowed in source XML")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError:
        raise FetchError("Malformed source XML") from None
    if root.tag.rsplit("}", 1)[-1] != root_tag:
        raise FetchError(f"Source XML did not contain its {root_tag} root")
    return root


def _instant(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _rss_date(value: str) -> datetime:
    parsed = parsedate_to_datetime(value)
    if parsed.tzinfo is None:
        raise ValueError("RSS publication time has no time zone")
    return parsed.astimezone(UTC)


def _month_ends(first: date, last: date):
    for index in range(first.year * 12 + first.month - 1, last.year * 12 + last.month):
        year, month0 = divmod(index, 12)
        month = month0 + 1
        end = date(year, month, calendar.monthrange(year, month)[1])
        if first <= end <= last:
            yield end


def _decimal(value: str) -> Decimal:
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError("Invalid value in official series") from None
    if not number.is_finite():
        raise ValueError("Non-finite value in official series")
    return number


@dataclass(frozen=True)
class NewsFeed:
    id: str
    name: str
    category: Category
    endpoint: str
    alternate_hosts: tuple[str, ...] = ()
    path_prefix: str | None = None
    seed_backfill: timedelta = timedelta(days=7)
    overlap = timedelta(days=2)
    latest_snapshot = True

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]:
        root = _xml(client.request_bytes(self.endpoint, spacing=0.5, cache_seconds=120), "rss")
        channel = root.find("channel")
        if channel is None:
            raise FetchError("RSS channel is missing")
        results = []
        for item in channel.findall("item"):
            published = _rss_date(item.findtext("pubDate", ""))
            if not start <= published <= end:
                continue
            host = urlsplit(self.endpoint).hostname
            link = item.findtext("link", "").replace("http://", "https://", 1)
            if self.id == "un-news":
                link = item.findtext("guid", link)
            allowed_hosts = {host, *self.alternate_hosts}
            if self.id == "nasa-news":
                allowed_hosts.add("science.nasa.gov")
            url = _source_url(link, allowed_hosts)
            if self.path_prefix and not urlsplit(url).path.startswith(self.path_prefix):
                continue
            title = item.findtext("title") or ""
            excerpt = FeedMarkup(item.findtext("description") or "")
            summary = _text(" ".join(excerpt.parts), 430) or f"{self.name} published this report."
            # Body links are evidence of a citation. The body itself is not stored.
            body = FeedMarkup(item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
            links = tuple(dict.fromkeys([*excerpt.links, *body.links]))[:100]
            external_id = item.findtext("guid") or link
            if len(external_id) > 192:
                external_id = event_id(self.id, external_id)
            raw = {"title": title, "summary": summary, "url": url, "links": links}
            results.append(report(self, external_id, title, summary, url, published, raw, citations=links))
        return results


class TreasurySpending:
    id = "treasury-spending"
    name = "U.S. Treasury Fiscal Data"
    category = "spending"
    overlap = timedelta(days=62)
    seed_backfill = overlap
    window = timedelta(days=31)
    endpoint = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/mts/mts_table_1"
    overview = "https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/"

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]:
        results = []
        for period in _month_ends(start.date(), end.date()):
            query = urlencode({"filter": f"record_date:eq:{period}", "sort": "print_order_nbr", "page[size]": 100})
            response = client.request(f"{self.endpoint}?{query}", spacing=0.5, cache_seconds=3600)
            rows = _items(response, "data")
            if int(response.get("meta", {}).get("total-pages", 1)) > 1:
                raise FetchError("Monthly Treasury Statement returned an incomplete table")
            fiscal_year = period.year + (period.month >= 10)
            in_fiscal_year = False
            for row in rows:
                if row.get("record_type_cd") == "SL" and row.get("data_type_cd") == "S":
                    in_fiscal_year = row.get("classification_desc") == f"FY {fiscal_year}"
                if not in_fiscal_year or row.get("record_type_cd") != "MTH":
                    continue
                if row.get("classification_desc") != calendar.month_name[period.month]:
                    continue
                amount = _decimal(row["current_month_gross_outly_amt"])
                label = period.strftime("%B %Y")
                results.append(report(
                    self, str(period), f"U.S. federal outlays for {label}",
                    f"The Monthly Treasury Statement reports U.S. federal outlays of ${amount:,.2f} for {label}.",
                    f"{self.endpoint}?{query}", _instant(str(period)), row, precision="observation-date",
                ))
                break
            else:
                if rows:
                    raise FetchError("Monthly Treasury Statement is missing its current fiscal-year outlay row")
        return results


class BureauOfLaborStatistics:
    id = "bls-cpi"
    name = "U.S. Bureau of Labor Statistics"
    category = "economics"
    overlap = timedelta(days=62)
    seed_backfill = overlap
    window = timedelta(days=31)
    endpoint = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
    overview = "https://data.bls.gov/timeseries/CUUR0000SA0"

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]:
        periods = set(_month_ends(start.date(), end.date()))
        results = []
        for year in sorted({period.year for period in periods}):
            payload = client.request(self.endpoint, data={
                "seriesid": ["CUUR0000SA0"], "startyear": str(year), "endyear": str(year),
            }, spacing=1, cache_seconds=21600)
            if payload.get("status") != "REQUEST_SUCCEEDED":
                raise FetchError("BLS did not return CPI observations")
            series = _items(payload.get("Results", {}), "series")
            if len(series) != 1 or series[0].get("seriesID") != "CUUR0000SA0":
                raise FetchError("BLS response was missing series CUUR0000SA0")
            for item in _items(series[0], "data"):
                month = int(item["period"][1:])
                if not 1 <= month <= 12:
                    continue
                item_year = int(item["year"])
                period = date(item_year, month, calendar.monthrange(item_year, month)[1])
                if period not in periods or item_year != year:
                    continue
                value = _decimal(item["value"])
                label = period.strftime("%B %Y")
                raw = {"period": str(period), "value": str(value), "series": "CUUR0000SA0"}
                results.append(report(
                    self, str(period), f"U.S. consumer price index for {label}",
                    f"The U.S. city average CPI-U, all items, was {value} index points in {label} "
                    "(1982–84 = 100, not seasonally adjusted).",
                    self.overview, _instant(str(period)), raw, precision="observation-date",
                ))
        return results


class TreasuryMarkets:
    id = "treasury-yields"
    name = "U.S. Treasury Interest Rate Statistics"
    category = "markets"
    overlap = timedelta(days=4)
    endpoint = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]:
        results = []
        months = {start.strftime("%Y%m"), end.strftime("%Y%m")}
        for month in sorted(months):
            query = urlencode({"data": "daily_treasury_yield_curve", "field_tdr_date_value_month": month})
            url = f"{self.endpoint}?{query}"
            root = _xml(client.request_bytes(url, spacing=0.5, cache_seconds=3600), "feed")
            for entry in root.findall("./{*}entry/{*}content/{*}properties"):
                period = _instant(entry.findtext("{*}NEW_DATE", ""))
                if not start.date() <= period.date() <= end.date():
                    continue
                values = {}
                for field, label in (("BC_2YEAR", "2-year"), ("BC_10YEAR", "10-year"), ("BC_30YEAR", "30-year")):
                    value = entry.findtext(f"{{*}}{field}")
                    if value:
                        values[label] = str(_decimal(value))
                if not values:
                    continue
                label = period.date().isoformat()
                yields = ", ".join(f"{tenor} {value}%" for tenor, value in values.items())
                results.append(report(
                    self, label, f"U.S. Treasury par yields for {label}",
                    f"U.S. Treasury published daily par yields of {yields}.", url, period, values,
                    precision="observation-date",
                ))
        return results


def _gdacs_key(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "www.gdacs.org" or parts.path.lower() != "/report.aspx":
        return None
    query = parse_qs(parts.query)
    kind = query.get("eventtype", [""])[0]
    identifier = query.get("eventid", [""])[0]
    return f"{kind}:{identifier}" if kind in Gdacs.hazards and re.fullmatch(r"[0-9]+", identifier) else None


def _point(title: str, geometry: dict, precision: str) -> Location | None:
    coords = geometry.get("coordinates")
    if geometry.get("type") != "Point" or not isinstance(coords, list) or len(coords) < 2:
        return None
    longitude, latitude = map(_number, coords[:2])
    return Location(label=_text(title, 240), precision=precision, latitude=latitude, longitude=longitude)


class Gdacs:
    id = "gdacs"
    name = "Global Disaster Alert and Coordination System"
    category = "environment"
    overlap = timedelta(days=2)
    latest_snapshot = True
    endpoint = "https://www.gdacs.org/xml/rss.xml"
    hazards = ("WF", "TC", "FL", "VO", "DR")

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]:
        root = _xml(client.request_bytes(self.endpoint, spacing=0.5, cache_seconds=120), "rss")
        channel = root.find("channel")
        if channel is None:
            raise FetchError("GDACS channel is missing")
        results = []
        for item in channel.findall("item"):
            kind = item.findtext("{http://www.gdacs.org}eventtype", "")
            if kind not in self.hazards:
                continue
            published = _rss_date(item.findtext("pubDate", ""))
            modified = _rss_date(item.findtext("{http://www.gdacs.org}datemodified", item.findtext("pubDate")))
            if published <= end and max(published, modified) >= start:
                results.append(self.normalize(item, kind, published, modified))
        return results

    def normalize(self, item: ET.Element, kind: str, published: datetime, modified: datetime) -> Observation:
        url = _source_url(item.findtext("link", "").replace("http://", "https://", 1), {"www.gdacs.org"})
        key = _gdacs_key(url)
        if key != f"{kind}:{item.findtext('{http://www.gdacs.org}eventid')}" or key is None:
            raise ValueError("GDACS report has inconsistent event identity")
        title = item.findtext("title") or ""
        summary = _text(" ".join(FeedMarkup(item.findtext("description") or title).parts), 480) or title
        if severity := _text(item.findtext("{http://www.gdacs.org}severity"), 140):
            summary += f" GDACS severity: {severity}."
        coords = item.findtext("{http://www.georss.org/georss}point", "").split()
        location = None
        if len(coords) == 2:
            latitude, longitude = map(float, coords)
            location = _point(title, {"type": "Point", "coordinates": [longitude, latitude]}, "regional")
        fields = {
            "event": key, "published": published.isoformat(), "alertlevel": item.findtext("{http://www.gdacs.org}alertlevel"),
            "summary": summary, "title": title, "point": coords, "url": url,
        }
        countries = source_countries(item.findtext("{http://www.gdacs.org}iso3"))
        if countries:
            fields["countries"] = countries
        return report(
            self, key, title, summary, url, published, fields, modified=modified, location=location,
            countries=countries,
        )


class NasaEonet:
    id = "nasa-eonet"
    name = "NASA Earth Observatory Natural Event Tracker"
    category = "environment"
    overlap = timedelta(days=2)
    endpoint = "https://eonet.gsfc.nasa.gov/api/v3/events"

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]:
        query = urlencode({"start": start.date(), "end": end.date(), "status": "all"})
        records = _items(client.request(f"{self.endpoint}?{query}", spacing=0.5), "events")
        return [self.normalize(item) for item in records]

    def normalize(self, item: dict) -> Observation:
        geometry = sorted(_items(item, "geometry"), key=lambda point: _instant(point["date"]))
        if not geometry:
            raise ValueError("EONET event is missing its observation date")
        url = _source_url(item["link"], {"eonet.gsfc.nasa.gov"})
        external_id = item["id"]
        title = item["title"]
        date_at = _instant(geometry[0]["date"])
        latest = _instant(geometry[-1]["date"])
        location = _point(title, geometry[-1], "regional")
        kind = ", ".join(category["title"] for category in _items(item, "categories"))
        summary = f"NASA EONET lists this event under {kind}."
        if description := _text(item.get("description"), 320):
            summary += f" {description}"
        citations = tuple(dict.fromkeys(source["url"] for source in _items(item, "sources")))[:20]
        keys = {key for cite in citations if (key := _gdacs_key(cite))}
        canonical_id = event_id(Gdacs.id, next(iter(keys))) if len(keys) == 1 else None
        references = []
        for cite in citations:
            try:
                references.append(SourceReference(
                    source_id=f"upstream-{event_id('provider', urlsplit(cite).hostname or '')}",
                    external_id=event_id("citation", cite), name=urlsplit(cite).hostname or "Upstream source",
                    url=cite, published_at=date_at, published_precision="event-time",
                ))
            except ValueError:
                continue
        return report(
            self, external_id, title, summary, url, date_at, item, precision="event-time",
            modified=max(latest, _instant(item["closed"])) if item.get("closed") else latest,
            location=location, canonical_id=canonical_id, citations=citations, references=references,
        )


SOURCES = (
    UsgsEarthquakes(), FederalRegister(),
    NewsFeed("un-news", "UN News", "global-affairs", "https://news.un.org/feed/subscribe/en/news/all/rss.xml"),
    TreasurySpending(), BureauOfLaborStatistics(),
    NewsFeed("eia-today", "U.S. Energy Information Administration", "infrastructure",
             "https://www.eia.gov/rss/todayinenergy.xml"),
    NewsFeed("nasa-news", "NASA News", "science", "https://www.nasa.gov/news-release/feed/"),
    NasaEonet(), Gdacs(), TreasuryMarkets(),
)
SOURCE_NAMES = {source.id: source.name for source in SOURCES}
