"""Evidence-bound grouping and explainable significance."""

from math import isfinite
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qsl, urlencode, urlsplit

from pydantic import Field, ValidationError

from phantom.models import Category, Record, ScoreFactor

from .sources import Observation

Points = Annotated[int, Field(ge=0, le=100, strict=True)]


class Scoring(Record):
    baseline: Points = 40
    earthquake_per_magnitude: Points = 17
    shared_identifier_bonus: Points = 3
    category_bonus: dict[Category, Points] = Field(default_factory=dict)
    source_bonus: dict[str, Points] = Field(default_factory=lambda: {
        "govinfo-public-laws": 18, "fed-monetary": 14, "boc-policy-rate": 14,
    })
    federal_actions: dict[str, Points] = Field(default_factory=lambda: {
        "rule": 14, "proposed-rule": 6, "presidential-document": 23,
    })
    gdacs_alerts: dict[str, Points] = Field(default_factory=lambda: {"Green": 0, "Orange": 22, "Red": 40})

    def factors(self, source: Observation, reporters: int) -> list[ScoreFactor]:
        factors = [ScoreFactor(criterion="Official source baseline", points=self.baseline)]
        if bonus := self.category_bonus.get(source.draft.category, 0):
            factors.append(ScoreFactor(criterion=f"Configured priority for {source.draft.category}", points=bonus))
        if bonus := self.source_bonus.get(source.draft.sources[0].source_id, 0):
            factors.append(ScoreFactor(criterion=f"Configured priority for {source.draft.sources[0].name}", points=bonus))
        if source.context == "earthquake":
            mag = source.raw["properties"]["mag"]
            if isfinite(mag):
                points = round(max(0, mag - 4.5) * self.earthquake_per_magnitude)
                factors.append(ScoreFactor(criterion=f"USGS magnitude {mag:g} above 4.5", points=points))
        if bonus := self.federal_actions.get(source.context, 0):
            factors.append(ScoreFactor(criterion=f"Federal Register publication type ({source.context})", points=bonus))
        if alert := source.raw.get("alertlevel") if source.draft.sources[0].source_id == "gdacs" else None:
            factors.append(ScoreFactor(criterion=f"GDACS {alert} alert", points=self.gdacs_alerts.get(alert, 0)))
        if reporters > 1:
            factors.append(ScoreFactor(criterion="Reports match an explicit source event identifier",
                                       points=self.shared_identifier_bonus))
        return factors


def load_scoring(path: Path | None) -> Scoring:
    if path is None:
        return Scoring()
    try:
        return Scoring.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValidationError) as error:
        raise ValueError("PS_SCORING_FILE must point to a readable, valid JSON scoring policy.") from error


def citation_key(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
            return None
        path = parts.path.rstrip("/")
        if not path or len(url) > 2048:
            return None
        query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_")))
        return f"{parts.netloc.lower()}{path}" + (f"?{query}" if query else "")
    except ValueError:
        return None
