# System Architecture

The Windows worker remains a modular Python application. It stages public records in its SQLite queue, sends optional inference requests to Ollama on loopback, and publishes to a separate database used by the dashboard.

~~~mermaid
flowchart LR
    F[Official HTTPS sources] --> H[Bounded HTTP client and cache]
    H --> Q[(SQLite observations and checkpoints)]
    Q --> C[Source facts and correlation]
    Q --> O[ORACLE]
    O <--> AI[Ollama on loopback]
    O --> C
    C --> U[(Unified events and delivery receipts)]
    U --> L[(SQLite local preview)]
    U -->|Outbound verified TLS| P[(Optional PostgreSQL)]
    L --> API[Public read API]
    P --> API
    API --> G[Dashboard and Global View]
~~~

## Collection and recovery

Source IDs and external record IDs generate stable observation IDs. Each source window commits observations and its cursor in one transaction. Content fingerprints distinguish repeats from revisions. A failed window keeps its cursor. The first window of a cycle rechecks a source-specific overlap for late records and corrections. A long outage advances through bounded windows, with another cycle scheduled after 30 seconds while historical sources are catching up.

The independent SQLite HTTP cache has a maximum of 64 responses and accepts entries up to 2 MB. GET requests reuse ETag and Last-Modified validators where supplied. Idempotent BLS queries cache by request body. Source freshness reflects successful collection with the configured cache policy. See the [Source Registry](Source%20Registry.md) for rolling feed limits.

## Correlation and publication

A GDACS hazard type and event ID can join an explicitly referencing NASA EONET record to the same event. The GDACS report supplies the summary when present. A corrected association revises both affected events. If the former event has no remaining records, it leaves the feed and its old detail URL resolves to the replacement.

Federal Register documents stay separate when they share a docket. An exact hyperlink to a uniquely identifiable record can relate distinct developments, including across categories. Related links display their evidence basis. A citation between sources does not establish independent corroboration or causation.

Scores use configured point factors, clamped at 100. The public response includes each applied factor. The dashboard's mapped query applies the coordinate filter before pagination. It shows up to 500 highest-ranked mapped events for the selected filters and marks when additional matching events exist. Approximate markers use provider-reported points with their recorded precision.

The public database contains event payloads and last successful source checks. Each destination acknowledges individual event revisions after a successful commit. A failed destination retains its delivery work. The public reader accesses the published data independently of the Windows engine.

## ORACLE

Adapters own dates, coordinates, provenance and source facts. The enrichment interface accepts different local model implementations. The Ollama adapter can select a verbatim excerpt and an interpretation angle from a fixed set. Validation rejects malformed JSON or quotations absent from evidence. The event exposes the analysis model and its input source alongside the source summary. The [ORACLE Benchmarks](ORACLE%20Benchmarks.md) describe the broader evaluation tasks, including cross-source reasoning.

[Project Overview](Project%20Overview.md) · [Engineering Decisions](Engineering%20Decisions.md) · [Operations](Operations.md)
