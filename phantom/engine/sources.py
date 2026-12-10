"""Source adapters normalize primary evidence without making contextual claims."""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, Protocol
from urllib.parse import urlencode, urlsplit
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel

from phantom.models import IntelligenceEvent, Location, RecordId, SourceReference

from .http import FetchError, JsonClient, NoContent


class Observation(BaseModel):
    draft: IntelligenceEvent
    evidence: str
    context: Literal["earthquake", "rule", "proposed-rule", "presidential-document", "report"]
    raw: dict
    source_modified_at: datetime
    docket_keys: tuple[str, ...] = ()
    canonical_id: RecordId | None = None
    citation_urls: tuple[str, ...] = ()


class Adapter(Protocol):
    id: str
    name: str
    overlap: timedelta

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]: ...


def event_id(source: str, external_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"phantom-strike-v3:{source}:{external_id}"))


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    clean = " ".join(value.split())
    if len(clean) <= limit:
        return clean
    return clean[:limit].rsplit(" ", 1)[0] or clean[:limit]


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Expected a finite numeric source field")
    return float(value)


def _source_url(value: object, hosts: set[str]) -> str:
    if isinstance(value, str):
        parsed = urlsplit(value)
        if parsed.scheme == "https" and parsed.netloc in hosts:
            return value
    raise ValueError("Source item is missing a trusted primary link")


def _items(payload: dict, key: str) -> list[dict]:
    records = payload.get(key)
    if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
        raise FetchError(f"Source response was missing its {key} list")
    return records


class UsgsEarthquakes:
    id = "usgs-earthquakes"
    name = "U.S. Geological Survey"
    overlap = timedelta(days=2)
    endpoint = "https://earthquake.usgs.gov/fdsnws/event/1/query"

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]:
        limit = 500
        parameters = {
            "format": "geojson",
            "eventtype": "earthquake",
            "starttime": start.strftime("%Y-%m-%dT%H:%M:%S.%f"),
            "endtime": end.strftime("%Y-%m-%dT%H:%M:%S.%f"),
            "minmagnitude": 4.5,
            "orderby": "time-asc",
            "limit": limit,
        }
        observations = []
        for offset in range(1, 20_001, limit):
            query = urlencode({**parameters, "offset": offset})
            try:
                response = client.request(f"{self.endpoint}?{query}", spacing=0.5)
            except NoContent:
                return observations
            features = _items(response, "features")
            observations.extend(self.normalize(item) for item in features)
            if len(features) < limit:
                return observations
        raise FetchError("USGS pagination limit reached before the window was complete")

    def normalize(self, record: dict) -> Observation:
        external_id = _text(record.get("id"), 100)
        if not external_id:
            raise ValueError("USGS record is missing an event ID")
        properties = record["properties"]
        if not isinstance(properties, dict):
            raise ValueError("USGS record is missing event properties")
        url = _source_url(properties.get("url"), {"earthquake.usgs.gov"})
        occurred = datetime.fromtimestamp(_number(properties["time"]) / 1000, UTC)
        revision = datetime.fromtimestamp(_number(properties["updated"]) / 1000, UTC)
        magnitude = _number(properties["mag"])
        place = _text(properties.get("place"), 200)
        current = datetime.now(UTC)
        headline = _text(properties.get("title"), 200) or f"Magnitude {magnitude:g} earthquake"
        summary = f"USGS recorded a magnitude {magnitude:g} earthquake"
        summary += f" at the location described as {place}." if place else "."
        location = Location(label=place, precision="regional") if place else None
        geometry = record.get("geometry")
        if isinstance(geometry, dict) and geometry.get("type") == "Point":
            coordinates = geometry.get("coordinates")
            if isinstance(coordinates, list) and len(coordinates) >= 2:
                longitude, latitude = map(_number, coordinates[:2])
                location = Location(
                    label=place or "USGS-reported epicenter",
                    precision="exact",
                    latitude=latitude,
                    longitude=longitude,
                )

        draft = IntelligenceEvent(
            id=event_id(self.id, external_id),
            headline=headline,
            summary=summary,
            category="environment",
            location=location,
            sources=[SourceReference(
                source_id=self.id, external_id=external_id, name=self.name, url=url,
                published_at=occurred, published_precision="event-time",
            )],
            published_at=occurred,
            published_precision="event-time",
            collected_at=current,
            updated_at=current,
            significance=max(0, min(100, round(40 + (magnitude - 4.5) * 17))),
            evidence_quality="single-primary",
            organizations=[self.name],
        )
        return Observation(draft=draft, evidence=summary, context="earthquake", raw=record, source_modified_at=revision)


class FederalRegister:
    id = "federal-register"
    name = "Federal Register"
    overlap = timedelta(days=2)
    endpoint = "https://www.federalregister.gov/api/v1/documents.json"
    fields = (
        "title", "abstract", "type", "document_number", "publication_date", "html_url", "pdf_url", "agencies",
        "docket_ids",
    )
    query_types = ("RULE", "PRORULE", "PRESDOCU")
    labels = {
        "Rule": ("rule", "a rule", 54),
        "Proposed Rule": ("proposed-rule", "a proposed rule", 46),
        "Presidential Document": ("presidential-document", "a presidential document", 63),
    }
    docket_number = re.compile(
        r"(?:DOCKET(?:\s+(?:NO\.?|ID|NUMBER))?[\s:#]+)?"
        r"([A-Z][A-Z0-9]{1,12}(?:-[A-Z][A-Z0-9]{1,12})?-\d{4}-[A-Z0-9]{2,16})"
    )

    def fetch(self, client: JsonClient, start: datetime, end: datetime) -> list[Observation]:
        per_page = 100
        parameters = [
            ("per_page", per_page),
            ("order", "oldest"),
            ("conditions[publication_date][gte]", start.date().isoformat()),
            ("conditions[publication_date][lte]", end.date().isoformat()),
            *(("conditions[type][]", kind) for kind in self.query_types),
            *(("fields[]", field) for field in self.fields),
        ]
        observations = []
        url = f"{self.endpoint}?{urlencode(parameters)}"
        seen = set()
        for page in range(1, 21):
            if url in seen:
                raise FetchError("Federal Register pagination repeated a page")
            seen.add(url)
            response = client.request(url, spacing=1.0)
            if page == 1 and type(response.get("count")) is int and response["count"] == 0 and "results" not in response:
                return []
            records = _items(response, "results")
            observations.extend(self.normalize(item) for item in records)
            next_url = response.get("next_page_url")
            if not next_url:
                if int(response.get("total_pages", page)) > page:
                    raise FetchError("Federal Register pagination ended unexpectedly")
                return observations
            url = _source_url(next_url, {"www.federalregister.gov"})
            if urlsplit(url).path not in {"/api/v1/documents", "/api/v1/documents.json"}:
                raise FetchError("Federal Register paginated to an unexpected endpoint")
        raise FetchError("Federal Register pagination limit reached before the window was complete")

    def normalize(self, record: dict) -> Observation:
        external_id = _text(record.get("document_number"), 100)
        headline = _text(record.get("title"), 200)
        if not external_id or not headline:
            raise ValueError("Federal Register record is missing an identifier or title")
        kind, article, significance = self.labels[record["type"]]
        date_only = date.fromisoformat(record["publication_date"])
        published = datetime.combine(date_only, time.min, tzinfo=UTC)
        abstract = _text(record.get("abstract"), 500)
        summary = f"The Federal Register published {article}."
        if abstract:
            summary += f" {abstract}"
        agencies = []
        for agency in record.get("agencies") or []:
            if isinstance(agency, dict) and (name := _text(agency.get("name") or agency.get("raw_name"), 180)):
                agencies.append(name)
        agencies = list(dict.fromkeys(agencies))[:10]
        if record.get("pdf_url"):
            url = _source_url(record["pdf_url"], {"www.govinfo.gov", "www.gpo.gov", "www.federalregister.gov"})
        else:
            url = _source_url(record.get("html_url"), {"www.federalregister.gov"})
        current = datetime.now(UTC)
        draft = IntelligenceEvent(
            id=event_id(self.id, external_id),
            headline=headline,
            summary=summary,
            category="government",
            location=Location(label="United States federal jurisdiction", precision="country"),
            sources=[SourceReference(
                source_id=self.id, external_id=external_id, name=self.name, url=url,
                published_at=published, published_precision="date",
            )],
            published_at=published,
            published_precision="date",
            collected_at=current,
            updated_at=current,
            significance=significance,
            evidence_quality="single-primary",
            organizations=agencies,
            countries=["US"],
        )
        docket_keys = set()
        for docket in record.get("docket_ids") or []:
            found = self.docket_number.fullmatch(_text(docket, 100).strip("[]").upper())
            if found:
                docket_keys.add(f"federal-register-docket:{found[1]}")
        return Observation(
            draft=draft, evidence=f"{headline}\n{abstract or summary}", context=kind,
            raw=record, source_modified_at=published, docket_keys=tuple(sorted(docket_keys)),
        )
