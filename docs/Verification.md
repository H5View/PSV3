# Phase II Verification

Checks ran in an isolated workspace data directory on 2026-12-10. The original Phase I databases were opened read-only for a copied upgrade check.

## Phase I audit and upgrade

- The original 12 tests passed. Vite's initial sandboxed build returned a child-process permission error. The build succeeded when Vite could launch its local subprocesses.
- A copy of the Phase I queue migrated from version 2 to version 4. All 286 published IDs remained readable. One migration replay published 286 revisions. The next publication sent none.
- The final automated suite passed 19 tests covering the publication stores, schema validation, source and queue behavior, rate limits, HTTP conditional caching, merge and split, direct citation links, and mapped queries.

## Live collection and ORACLE

- A three-day live run, with longer configured windows for monthly series, reached all ten official sources. It stored 323 source observations and published 318 unified events. Five separately collected reports shared IDs with existing events.
- NASA EONET and GDACS report [WF 1034334](https://www.gdacs.org/report.aspx?eventtype=WF&eventid=1034334) appeared as one wildfire event with both source links. The [NASA record](https://eonet.gsfc.nasa.gov/api/v3/events/EONET_26969) explicitly cites the GDACS event.
- Collection took 11.646 seconds, normalization and projection 0.229 seconds, and initial local publication 0.114 seconds. Gemma produced two validated analyses in 1.277 seconds and their publication took 0.032 seconds.
- The invalid-output tests rejected a fabricated quote, preserved published source facts, and deferred retry. Three ORACLE candidates ran against nine public-report cases. See [ORACLE Benchmarks](ORACLE%20Benchmarks.md).
- A final one-cycle refresh checked all ten sources in 5.747 seconds and changed zero source observations. It sent ten freshness checkpoints and one newly completed AI revision. The worker and preview then shut down cleanly.

## Global View

Headless Chrome rendered the production bundle with real data. The default seven-day query returned 151 mapped events. The initial camera view rendered eight marker buttons, five of them clusters. The check opened cluster members and an attributed detail panel, verified the significance explanation, inspected all ten freshness records, and used category and time controls to display spending. Spending remained accessible in the feed with zero map points.

## Windows activation

The activation test opened the preview and engine status ports. Ctrl+Break during collection stopped the worker and closed both services in 2.214 seconds. The default launcher uses a dedicated console to avoid the outer batch shell holding the window open after the worker exits.

## Offline recovery and duplicate prevention

An eight-day-old test checkpoint and intentionally unavailable network caused all ten collection attempts to fail in 20.312 seconds. The local view retained its 318 events and the source cursors were preserved. After Internet access was restored, four dated sources still needed a second catch-up cycle. After restarting the engine, all ten source checks reached the current horizon and the public store contained 562 unique event IDs. An immediate repeat publication sent zero event revisions and zero checkpoints.

## Synchronization

Disposable PostgreSQL 17.12 used distinct owner, publisher and reader roles on loopback. The worker synchronized 318 events and ten checkpoints in 6.872 seconds with hostname-verified TLS. A mismatched certificate hostname was rejected. The public API read the PostgreSQL copy, and the reader login was denied write access. A repeat synchronization sent zero event revisions. The automated delivery test also replayed an acknowledgement failure. Production and any external cloud host remain outside current authorization.

[Project Overview](Project%20Overview.md) · [Operations](Operations.md) · [Known Issues](Known%20Issues.md)
