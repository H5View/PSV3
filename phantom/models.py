"""Validated data shared by the engine and the public read API."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

Category = Literal[
    "security", "global-affairs", "government", "spending", "economics",
    "infrastructure", "science", "environment", "markets", "legislation", "trade", "transportation",
]
TimePrecision = Literal["instant", "date", "event-time", "observation-date"]
RecordId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]*$")]


def as_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


UTCDateTime = Annotated[AwareDatetime, AfterValidator(as_utc)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SourceReference(Record):
    source_id: RecordId
    external_id: str = Field(min_length=1, max_length=192)
    name: str = Field(min_length=1, max_length=160)
    url: str = Field(max_length=2048)
    published_at: UTCDateTime
    published_precision: TimePrecision = "instant"

    @field_validator("url")
    @classmethod
    def validate_link(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
            raise ValueError("source URL must be an absolute HTTP(S) URL without credentials")
        return value


class Location(Record):
    label: str = Field(min_length=1, max_length=240)
    precision: Literal["exact", "regional", "country", "unknown"]
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def check_coordinates(self) -> "Location":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together")
        if self.latitude is not None and self.precision == "unknown":
            raise ValueError("coordinates require a known precision")
        return self


class ScoreFactor(Record):
    criterion: str = Field(min_length=1, max_length=160)
    points: int


class Relationship(Record):
    event_id: RecordId
    basis: str = Field(min_length=1, max_length=240)
    status: Literal["verified", "inferred"] = "verified"
    evidence: list["LinkEvidence"] = Field(default_factory=list, max_length=12)


class LinkEvidence(Record):
    source: SourceReference
    field: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=400)


class EntityLink(Record):
    id: RecordId
    kind: Literal["country", "organization", "agency", "company", "region", "indicator", "legislation", "contract"]
    label: str = Field(min_length=1, max_length=240)
    role: str = Field(min_length=1, max_length=80)
    status: Literal["verified", "inferred"] = "verified"
    evidence: list[LinkEvidence] = Field(min_length=1, max_length=12)


class IntelligenceEvent(Record):
    id: RecordId
    headline: str = Field(min_length=1, max_length=320)
    summary: str = Field(min_length=1, max_length=6000)
    analysis: str | None = Field(default=None, min_length=1, max_length=6000)
    why_it_matters: str | None = Field(default=None, min_length=1, max_length=2000)
    category: Category
    secondary_categories: list[Category] = Field(default_factory=list, max_length=5)
    location: Location | None = None
    sources: list[SourceReference] = Field(min_length=1, max_length=24)
    published_at: UTCDateTime
    collected_at: UTCDateTime
    updated_at: UTCDateTime
    significance: int = Field(ge=0, le=100, strict=True)
    score_factors: list[ScoreFactor] = Field(default_factory=list, max_length=12)
    related_event_ids: list[RecordId] = Field(default_factory=list, max_length=32)
    relationships: list[Relationship] = Field(default_factory=list, max_length=32)
    entities: list[EntityLink] = Field(default_factory=list, max_length=48)
    evidence_quality: Literal["single-primary", "multiple-primary", "shared-primary"]
    organizations: list[str] = Field(default_factory=list, max_length=40)
    countries: list[str] = Field(default_factory=list, max_length=40)
    published_precision: TimePrecision = "instant"
    analysis_model: str | None = Field(default=None, min_length=1, max_length=160)
    analysis_source_id: RecordId | None = None
    superseded_by: RecordId | None = None

    @model_validator(mode="after")
    def check_provenance(self) -> "IntelligenceEvent":
        if self.updated_at < self.collected_at:
            raise ValueError("updated_at must be at or after collected_at")
        if self.id in self.related_event_ids:
            raise ValueError("an event cannot relate to itself")
        independent_sources = {source.source_id for source in self.sources}
        if self.evidence_quality == "multiple-primary" and len(independent_sources) < 2:
            raise ValueError("multiple-primary evidence requires distinct source providers")
        if self.analysis is not None and self.analysis_model is None:
            raise ValueError("AI analysis requires its model attribution")
        return self


class SourceStatus(Record):
    source_id: RecordId
    name: str = Field(min_length=1, max_length=160)
    last_success_at: UTCDateTime

