# Phase III Operations

## Source health and backfill

~~~powershell
.\.venv\Scripts\python.exe -m phantom sources
.\.venv\Scripts\python.exe -m phantom collect --source eia-today --force
.\.venv\Scripts\python.exe -m phantom backfill --source eia-today --from 2024-01-01 --through 2024-01-31 --max-windows 5
~~~

Dates in a backfill range are inclusive UTC calendar dates. Repeat an identical range to resume a failed or partial job. Several sources can share the command by repeating `--source`. A normal archive invocation projects and publishes its completed windows. Source availability and depth vary. The [registry](Source%20Registry.md) identifies current coverage.

## Background work

| Setting | Default | Effect |
| --- | --- | --- |
| `PS_SOURCES` | 30 sources | Optional comma-separated deployment source IDs. |
| `PS_SEC_CONTACT` | unset | Enables the optional SEC adapter with a real operational email in its User-Agent. Keep this value outside the vault. |
| `PS_COLLECTION_WINDOWS` | 7 | Maximum windows per source per normal cycle. |
| `PS_POLL_MINUTES` | 15 | Delay between normal cycles. |
| `PS_AI_HOURS` | all hours | Optional local `HH:MM-HH:MM` window. Supports ranges that cross midnight. |
| `PS_AI_BUDGET_SECONDS` | 90 | Soft per-cycle limit checked between inference requests. Zero removes that limit. |
| `PS_PROCESS_BATCH` | 4 | Maximum enrichment attempts in one cycle. |
| `PS_OLLAMA_THREADS` | 4 | Ollama inference CPU thread setting. |
| `PS_OLLAMA_KEEP_ALIVE_SECONDS` | 30 | Model residency request after a production analysis. Zero asks Ollama to unload immediately. |

Collection, publication and the dashboard continue outside the AI window. The status interface exposes stage times, request and cache counters, archived cursors, SQLite file sizes and inference throughput. An in-flight request can finish after an AI time or workload limit is reached.

## Staging gate

1. Copy the Phase II queue and publication store into an isolated data directory using SQLite backup or shutdown first to make a consistent snapshot.
2. Build the frontend, run the regression suite, and run the launcher once against the staging directory. Compare existing event IDs, source links and analysis with the baseline.
3. Run a dated backfill twice and verify the archive checkpoint, stable public IDs and delivery receipts. Inspect the briefing, country timeline, network view and preview health.
4. Use a separately approved PostgreSQL instance with distinct migration, publisher and reader logins. Verify hostname TLS and the read-only role before allowing outside access.
5. Set the public read service's `PS_PUBLIC_EXPECTED_SOURCES` if the staging collector uses a custom source list. Use `/healthz` for its health probe.

[Windows launcher and PostgreSQL role setup](Operations.md) · [Phase III verification](Phase%20III%20Verification.md)
