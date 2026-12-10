"""Public read-only API and the built dashboard."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Path as RoutePath, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .briefings import briefing
from .engine.catalog import ARCHIVE_SOURCES, ROLLING_FEEDS, SOURCE_INTERVALS, SOURCE_NAMES, SOURCES
from .models import Category, IntelligenceEvent, SourceStatus
from .publishing import PublicationError, open_store

_LOG = logging.getLogger(__name__)
_SOURCE_NAMES = SOURCE_NAMES
FreshnessState = Literal["fresh", "stale", "unavailable"]


class SourceFreshness(BaseModel):
    source_id: str
    name: str
    last_success_at: datetime | None
    state: FreshnessState
    rolling_feed: bool = False
    archive_supported: bool = True
    threshold_hours: float = 6


class Freshness(BaseModel):
    state: FreshnessState
    last_collection_at: datetime | None
    sources: list[SourceFreshness]
    threshold_hours: float


class EventsResponse(BaseModel):
    events: list[IntelligenceEvent]
    freshness: Freshness
    next_offset: int | None


def bounds(now: datetime, hours: int | None, start_date: date | None, end_date: date | None):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="Start date must precede end date")
    if end_date and end_date > now.date():
        raise HTTPException(status_code=422, detail="End date must be current or historical")
    since = datetime.combine(start_date, time.min, UTC) if start_date else None
    until = datetime.combine(end_date + timedelta(days=1), time.min, UTC) if end_date else None
    if since is None and hours is not None and end_date is None:
        since = now - timedelta(hours=hours)
    return since, until


CountryQuery = Annotated[str | None, Query(pattern=r"^[A-Z]{2}$")]


def _freshness(
    source_statuses: Sequence[SourceStatus],
    expected_sources: Sequence[str],
    now: datetime,
    threshold_hours: float,
) -> Freshness:
    by_id = {status.source_id: status for status in source_statuses}
    freshness = []
    successes = []

    for source_id in sorted(set(expected_sources) | by_id.keys()):
        source = by_id.get(source_id)
        allowance = max(threshold_hours, SOURCE_INTERVALS.get(source_id, timedelta()).total_seconds() / 1800)
        archive_supported = source_id in ARCHIVE_SOURCES if source_id in _SOURCE_NAMES else source_id not in ROLLING_FEEDS
        if source is None or source.last_success_at > now:
            freshness.append(SourceFreshness(
                source_id=source_id,
                name=source.name if source else _SOURCE_NAMES.get(source_id, source_id),
                last_success_at=None,
                state="unavailable",
                rolling_feed=source_id in ROLLING_FEEDS, archive_supported=archive_supported,
                threshold_hours=allowance,
            ))
            continue

        successes.append(source.last_success_at)
        freshness.append(SourceFreshness(
            source_id=source_id,
            name=source.name,
            last_success_at=source.last_success_at,
            state="fresh" if source.last_success_at >= now - timedelta(hours=allowance) else "stale",
            rolling_feed=source_id in ROLLING_FEEDS, archive_supported=archive_supported,
            threshold_hours=allowance,
        ))

    state: FreshnessState = "unavailable"
    if successes:
        state = "fresh" if all(source.state == "fresh" for source in freshness) else "stale"
    return Freshness(
        state=state,
        last_collection_at=max(successes, default=None),
        sources=freshness,
        threshold_hours=threshold_hours,
    )


def create_app(
    *,
    database_url: str | None = None,
    assets: Path | str | None = None,
    freshness_hours: float | None = None,
    expected_sources: Sequence[str] | None = None,
) -> FastAPI:
    database_url = database_url or os.environ.get("PS_PUBLIC_DATABASE_URL") or "sqlite:///data/published.sqlite3"
    asset_path = Path(assets or os.environ.get("PS_PUBLIC_ASSETS") or "frontend/dist")
    if freshness_hours is None:
        freshness_hours = float(os.environ.get("PS_FRESHNESS_HOURS") or "6")
    if not 0 < freshness_hours <= 8760:
        raise ValueError("PS_FRESHNESS_HOURS must be in (0, 8760]")
    if expected_sources is None:
        configured_sources = os.environ.get("PS_PUBLIC_EXPECTED_SOURCES")
        expected_sources = tuple(source.id for source in SOURCES) if configured_sources is None else tuple(
            source.strip() for source in configured_sources.split(",") if source.strip()
        )

    store = open_store(database_url)
    app = FastAPI(title="Phantom Strike V3", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def response_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    @app.exception_handler(PublicationError)
    async def publication_unavailable(_request: Request, _error: PublicationError) -> JSONResponse:
        _LOG.warning("Publication database unavailable")
        return JSONResponse(
            status_code=503,
            content={"detail": "Published intelligence is temporarily unavailable"},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/healthz")
    def health(response: Response) -> dict[str, str]:
        store.check()
        response.headers["Cache-Control"] = "no-store"
        return {"status": "ok"}

    @app.get("/api/events")
    def list_events(
        response: Response,
        category: Category | None = None,
        hours: Annotated[int | None, Query(ge=1, le=87600)] = None,
        min_significance: Annotated[int, Query(ge=0, le=100)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
        mapped_only: bool = False,
        country: CountryQuery = None,
        start_date: date | None = None,
        end_date: date | None = None,
        order: Literal["priority", "recent"] = "priority",
    ) -> EventsResponse:
        now = datetime.now(UTC)
        since, until = bounds(now, hours, start_date, end_date)
        events, sources = store.list_events(
            category=category,
            since=since, until=until, country=country, order=order,
            min_significance=min_significance,
            limit=limit + 1,
            offset=offset,
            mapped_only=mapped_only,
        )
        response.headers["Cache-Control"] = "no-store"
        return EventsResponse(
            events=events[:limit],
            freshness=_freshness(sources, expected_sources, now, freshness_hours),
            next_offset=offset + limit if len(events) > limit and offset + limit <= 100000 else None,
        )

    @app.get("/api/geography")
    def geography(
        response: Response,
        category: Category | None = None,
        country: CountryQuery = None,
        hours: Annotated[int | None, Query(ge=1, le=87600)] = None,
        start_date: date | None = None,
        end_date: date | None = None,
        min_significance: Annotated[int, Query(ge=0, le=100)] = 0,
    ) -> dict:
        since, until = bounds(datetime.now(UTC), hours, start_date, end_date)
        response.headers["Cache-Control"] = "no-store"
        return store.summarize(since=since, until=until, country=country, category=category,
                               min_significance=min_significance)

    @app.get("/api/briefings/{period}")
    def read_briefing(period: Literal["daily", "weekly"], response: Response, ending: date | None = None) -> dict:
        now = datetime.now(UTC)
        ending = ending or now.date()
        if ending > now.date() or ending < date(1900, 1, 8):
            raise HTTPException(status_code=422, detail="Briefing date is outside the available range")
        response.headers["Cache-Control"] = "public, max-age=60"
        return briefing(store, period, ending, now)

    @app.get("/api/network")
    def network(response: Response, entity: Annotated[str, Query(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$")],
                limit: Annotated[int, Query(ge=1, le=100)] = 30) -> dict:
        events, _ = store.list_events(entity=entity, limit=limit, order="recent")
        response.headers["Cache-Control"] = "public, max-age=60"
        return {"entity": entity, "events": [
            {"id": event.id, "headline": event.headline, "published_at": event.published_at,
             "precision": event.published_precision, "entities": [link for link in event.entities if link.id == entity]}
            for event in events]}

    @app.get("/api/events/{event_id}")
    def event_detail(
        event_id: Annotated[str, RoutePath(min_length=1, max_length=128)],
        response: Response,
    ) -> IntelligenceEvent:
        event = store.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Intelligence event not found")
        response.headers["Cache-Control"] = "public, max-age=60"
        return event

    if (asset_path / "index.html").is_file():
        app.mount("/", StaticFiles(directory=asset_path, html=True), name="dashboard")
    else:
        @app.get("/")
        def dashboard_unavailable() -> JSONResponse:
            return JSONResponse(
                status_code=503,
                content={"detail": "Dashboard build is unavailable"},
                headers={"Cache-Control": "no-store"},
            )

    return app


app = create_app()
