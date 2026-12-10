# Operations

## Windows activation

Install Python 3.13 or later and Node.js 22.12 or later. Install Ollama if you want local enrichment. Run Setup once to install the pinned dependencies, build the dashboard, create an example local configuration if needed and migrate the local publication database.

~~~powershell
.\Setup-PhantomStrike.cmd
.\Start-PhantomStrike.cmd
~~~

Use the [local dashboard](http://127.0.0.1:8000/) and [engine status](http://127.0.0.1:8766/). Start opens a dedicated worker console. The worker validates configuration, opens both loopback services, checks Ollama and begins the collection schedule. The status endpoint shows the last cycle, stage durations, queue counts and source cursors. The engine records structured logs under the data directory. Press **Ctrl+C** or **Ctrl+Break** to stop. Requests already in progress can take until their timeouts to return. Ollama already running before activation is left available to its existing clients.

~~~powershell
.\Start-PhantomStrike.cmd --once
.\.venv\Scripts\python.exe -m phantom doctor
.\.venv\Scripts\python.exe -m phantom status
.\.venv\Scripts\python.exe -m phantom collect
.\.venv\Scripts\python.exe -m phantom process
.\.venv\Scripts\python.exe -m phantom publish
.\.venv\Scripts\python.exe -m phantom web
~~~

Use `web` for a read-side preview when the worker is stopped. A worker lock protects the queue from concurrent collection, processing and publication commands. The worker does not need inbound network access.

## Configuration

| Setting | Default | Purpose |
| --- | --- | --- |
| `PS_DATA_DIR` | `data` | Workspace for SQLite databases and logs. Prefer an unsynced local folder for ongoing use. |
| `PS_CONFIG_FILE` | `.env` | Explicit path to a configuration file. Environment variables override file values. |
| `PS_POLL_MINUTES` | 15 | Normal delay between completed cycles. Historical catch-up uses a 30-second delay. |
| `PS_BACKFILL_DAYS` | 7 | Initial lookback for a source. Monthly spending and CPI look back at least 62 days. An existing source resumes its saved cursor. |
| `PS_PROCESS_BATCH` | 4 | Maximum Ollama enrichment attempts per cycle. |
| `PS_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama loopback origin. |
| `PS_OLLAMA_MODEL` | `gemma4:12b` | Model tag. Set an empty value in the configuration file for source-backed records without inference. |
| `PS_OLLAMA_AUTOSTART` | `true` | Start Ollama if the configured loopback service is unavailable and its executable is installed. |
| `PS_STATUS_PORT` / `PS_PREVIEW_PORT` | 8766 / 8000 | Distinct loopback ports for health and dashboard. |
| `PS_FRESHNESS_HOURS` | 6 | Age threshold for a delayed source. |
| `PS_SCORING_FILE` | built-in rules | Optional JSON scoring settings. See [example policy](significance.example.json). |
| `PS_CLOUD_DATABASE_URL` | unset | Optional publisher-role PostgreSQL destination using verified TLS. |

Keep credentials in the process environment or in an unsynced configuration file outside the vault. Restart after changing model or scoring settings. The worker recomputes scores for existing events on the next projection. A model change schedules previously processed observations for that model during normal enrichment batches.

## Recovery

Restart with the same data directory after an outage. Check source cursors and the publication stage in the status view. Sources that return a Retry-After deadline pause through that deadline. Dated sources advance their persisted cursors through missed windows. Rolling feeds recover the items still present at the next successful poll. Published data stays available from its last successful snapshot and ages into delayed status as time passes.

An absent model leaves the source-backed event available and the analysis work queued. Invalid model responses get up to three delayed attempts for that observation revision and model. To preserve queue state when moving data, stop the worker and copy the full data directory before changing `PS_DATA_DIR`.

## Optional PostgreSQL synchronization

1. Have a database owner prepare an approved PostgreSQL database. Set `PS_MIGRATION_DATABASE_URL` in the owner's shell with `sslmode=verify-full` and a trusted CA. Run `python -m phantom migrate --cloud`, then apply [roles.sql](../phantom/migrations/postgres/roles.sql).
2. Give the worker a distinct login belonging to `phantom_publisher`. Set `PS_CLOUD_DATABASE_URL` with the database DNS name, `sslmode=verify-full` and the trusted provider CA. The worker publishes outbound and keeps the unsent revisions when PostgreSQL is unavailable.
3. Give the public reader a distinct login belonging to `phantom_reader`. Configure its `PS_PUBLIC_DATABASE_URL` and ensure TLS is required. For a separately approved public host, build the frontend and run `uvicorn phantom.web:app --host 0.0.0.0 --port $PORT`. Use `/healthz` as its health check and `PS_PUBLIC_EXPECTED_SOURCES` for an explicit source list if needed.

The [Verification](Verification.md) record covers the disposable loopback PostgreSQL test. [Architecture](architecture.md) explains the public read boundary.

