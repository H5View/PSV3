# Phase III Architecture

## Source scheduling and historical recovery

The source catalog includes 30 enabled integrations and one opt-in SEC adapter. Each keeps the Phase II live checkpoint and source record identity rules. Higher-volume dated searches paginate inside bounded windows. Slow-moving series have longer check intervals. Their freshness threshold accounts for the configured source schedule.

The historical job key contains the source ID and UTC date range. Each completed archive window and its observations commit together. Archives, live ingestion and publication use the same stable observation IDs. Archive jobs leave the live cursor and live check time intact. Failed windows retain their cursor and any provider retry deadline. Successful projection and publication can run after a partial archive job.

## Evidence and chronology

Source-identified countries, agencies, companies, regions, indicators, laws and awards appear as typed entity edges. Edges carry the exact document reference, field and source value. Event relationships include a basis and source references. The entity network returns related records in date order. A shared entity provides a way to explore source records without establishing causation. Existing grouping still requires an explicit source identity.

Country codes are translated only from provider-supplied codes or the defined jurisdiction of a series. The [World Bank country directory](https://api.worldbank.org/v2/country?per_page=400&format=json) supplies the ISO3-to-ISO2 mapping. Country filtering can include records with geographic scope and no point. Markers require source-supplied coordinates.

The briefing service reads calendar-day or seven-calendar-day UTC windows from the published database. It selects up to six high-priority events, applying a two-per-source cap to the top candidates. It includes source facts, comparison counts, significance factors, verified connections, optional labeled ORACLE context and follow-up prompts. The dashboard refreshes current briefings automatically. Past windows are generated from the current archived records, so revisions may change a previously viewed briefing.

## Performance and safety

The worker uses source-specific polling, a bounded cache, per-source work budgets and model scheduling. Evidence fingerprints allow an already validated analysis to survive a metadata-only source revision. ORACLE removes control characters and recognizable directive text, passes the bounded evidence as untrusted data, validates a constrained response and requires a source-verbatim excerpt. The model receives no tools.

The globe uses spatial buckets for viewport clustering. Marker representatives prefer significance and then recency. The map and the feed keep independent limits. Geography and timeline queries aggregate the selected archive range before dashboard display. Calendar and country filters share the same server query semantics.

[Phase II architecture](architecture.md) · [Operations](Operations.md) · [Source Registry](Source%20Registry.md)
