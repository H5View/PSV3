# Development Changelog

## 2026-12-10 — Phase IV

- Refined the Global View dashboard layout into a near-black monochrome interface with `1:50m` Natural Earth boundaries, atmospheric limb shader, WebGL `Points` surface layer + spatial clustering, hover coordinate readout, globe focus/selection highlight, and integrated UTC timeline/category/jurisdiction controls.
- Added range telemetry pills, unified filter controls with active filter chips, server-backed feed ordering (`priority` / `recent`), `/` keyboard-accessible loaded-feed search, and filterable source freshness popovers (`All`, `Delayed/Off`, `Dated archive`, `Rolling`).
- Upgraded the Intelligence Explorer drawer with back-navigation, `"Center on Global View"`, `"Filter dashboard by country"`, and explicit `verified` / `inferred` / `model-generated` status tags; added summary cards to the loopback engine status page.
- Verified with the 35-test Python suite, Vite production build, and Chrome DevTools Protocol multi-viewport inspection (`1440×900`, `834×1194`, `390×844`) with zero horizontal overflow. See [Phase IV Verification](Phase%20IV%20Verification.md).

## 2026-12-10 — Phase III

- Expanded the catalog to 30 default official integrations and one opt-in SEC EDGAR adapter (`PS_SEC_CONTACT`), covering diplomacy, legislation, federal contracts, Treasury auctions, macroeconomic indicators, energy, climate, space weather, and scientific publications.
- Added resumable UTC date-range archival jobs (`archive_state`, `phantom backfill`), EIA Today in Energy annual archive indexing, and FOMC calendar HTML archive indexing.
- Added evidence-backed `EntityLink` and `Relationship` records, `/api/geography`, `/api/network`, `/api/briefings/{period}`, and `analysis_evidence` fingerprinting to preserve validated ORACLE excerpts across metadata-only updates.
- Added destination publish lag metrics, source/archive/destination alerts, `archive_supported` freshness attribution, and 103 additional ORACLE benchmark cases (112 total).
- Verified Phase III with 35 unit tests, frontend production build, and [Phase III Verification](Phase%20III%20Verification.md).

## 2026-12-10 — Phase II

- Audited and retained the Phase I queue, public publication databases, Windows launcher and Three.js dashboard.
- Added eight integrations for global affairs, spending, CPI, energy, science and technology, natural hazards and financial markets.
- Added SQLite-backed request caching, evidence-bound unified events, canonical ID revisions, exact citation relationships and configurable significance.
- Made ORACLE injectable and added an Ollama benchmark with real public-report evidence and local hardware telemetry.
- Started the scheduler, status interface, dashboard and optional Ollama lifecycle together through the Windows activation command.
- Added an independent mapped query, new categories, point-score explanations, analyst attribution and rolling-source coverage labels.
- Created the linked Obsidian knowledge vault and recorded the live verification results.

[Project Overview](Project%20Overview.md) · [Verification](Verification.md)
