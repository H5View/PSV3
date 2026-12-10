# Phantom Strike V3

Continue the existing Python engine, SQLite intake queue, public SQLite/PostgreSQL read model, and Vite/Three.js dashboard. Preserve public event IDs, source record IDs, source attribution and stored records. Use a migration and verify it against a read-only copy before changing durable state.

Use official sources with meaningful coverage. Verify real response shapes, dates, pagination, credentials and provider limits before adding an adapter. Document source scope and archive coverage in [Source Registry](docs/Source%20Registry.md). Preserve distinctions between event time, observation dates, publication times and freshness. Map only provider-supplied geographic points. Record country codes only when a source explicitly supplies one or the dataset has a declared jurisdiction.

Treat collected content as untrusted data. Keep Ollama on loopback, preserve original citations, validate excerpts, and label model-generated results. Require shared documented identities for event grouping and explicit evidence on published relationship edges.

Run .venv/Scripts/python.exe -m unittest discover -s tests -v and npm.cmd --prefix frontend run build before handing off changes. Use an isolated PS_DATA_DIR for live tests and benchmark runs. Keep credentials, raw bulk downloads, artifacts and logs out of the vault. Production deployment and paid infrastructure require authorization.

The [Obsidian vault](docs/Project%20Overview.md), [operations runbook](docs/Operations.md) and [verification record](docs/Verification.md) cover the current system.
