# Engineering Decisions

| Decision | Rationale |
| --- | --- |
| Extend the existing Python, SQLite and Vite architecture | Phase I's tests, Windows launcher and read API gave Phase II a working base. Durable state and a bundled dashboard require few runtime components. |
| Use official public feeds and series | Stable identifiers, dated APIs and original links make attribution and replay possible. A bounded rolling feed stays marked as such. |
| Keep a separate projection and delivery receipts | Report membership can change without losing raw records. A later local or PostgreSQL replay can use the same published event IDs and revisions. |
| Require documentary evidence for merging or linking | Hazard identifier matches support grouping. Shared dockets and exact direct citations support links. Report similarity and proximity alone supply insufficient evidence. |
| Apply auditable scoring rules outside ORACLE | Model changes cannot alter recorded facts, geographic coordinates, related events or significance. The dashboard exposes each applied point factor. |
| Preserve source-only operation when inference is unavailable | Public facts and synchronization continue independently of model readiness. A missing or rejected analysis remains visible in the status data. |
| Treat benchmarks as workload evidence | The same real records and scoring rules run against all candidate tags on the local hardware. A production switch requires more representative evidence. |
| Use selected U.S. Treasury yields as market coverage | The source is keyless, has stable observation dates, and publishes public government statistics. The first financial-market adapter covers bonds. |

[Architecture](architecture.md) · [Source Registry](Source%20Registry.md) · [ORACLE Benchmarks](ORACLE%20Benchmarks.md)
