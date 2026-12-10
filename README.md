# Phantom Strike V3

Phantom Strike collects public records from 30 default official source integrations and an opt-in SEC adapter, groups reports that share a verified identifier, and publishes a source-attributed intelligence feed and interactive globe. ORACLE adds optional local analysis through Ollama.

## Start on Windows

~~~powershell
.\Setup-PhantomStrike.cmd
.\Start-PhantomStrike.cmd
~~~

Run Setup on a new checkout or after dependency changes. Start launches the [dashboard](http://127.0.0.1:8000/) and [engine status](http://127.0.0.1:8766/) on loopback and runs the collection schedule. Press **Ctrl+C** or **Ctrl+Break** to stop. Use `Start-PhantomStrike.cmd --once` to run a single cycle.

Open [Project Overview](docs/Project%20Overview.md) as the entry point to the Obsidian vault. See [Operations](docs/Operations.md) for configuration, cloud synchronization, and recovery. [Phase III Operations](docs/Phase%20III%20Operations.md) covers historical backfill and staging. [Phase III Verification](docs/Phase%20III%20Verification.md) records the latest results.
