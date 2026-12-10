"""Build attributed briefings from public event windows."""

from datetime import UTC, date, datetime, time, timedelta


def briefing(store, period: str, ending: date, now: datetime) -> dict:
    width = timedelta(days=1 if period == "daily" else 7)
    end = datetime.combine(ending + timedelta(days=1), time.min, UTC)
    start = end - width
    cutoff = min(end, now)
    current = store.summarize(since=start, until=cutoff)
    previous = store.summarize(since=start - width, until=start)
    events, _ = store.list_events(since=start, until=cutoff, limit=72)
    selected = []
    source_counts: dict[str, int] = {}
    for event in events:
        source = event.sources[0].source_id
        if source_counts.get(source, 0) >= 2:
            continue
        source_counts[source] = source_counts.get(source, 0) + 1
        selected.append({
            "id": event.id, "headline": event.headline, "facts": event.summary, "sources": event.sources,
            "significance": event.significance, "factors": event.score_factors, "links": event.relationships,
            "analysis": event.why_it_matters if event.analysis_model else None, "analysis_model": event.analysis_model,
            "follow_up": "Review the linked source records for subsequent developments." if event.relationships else
            "Check the original source for a revision or the next release.",
        })
        if len(selected) == 6:
            break
    deltas = {
        name: current["categories"].get(name, 0) - previous["categories"].get(name, 0)
        for name in sorted(current["categories"].keys() | previous["categories"].keys())
    }
    return {
        "period": period, "from": start, "to": cutoff, "partial": cutoff < end,
        "previous_total": previous["total"], "total": current["total"], "category_changes": deltas,
        "developments": selected,
    }
