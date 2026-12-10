# Known Issues

- UN News, NASA News, GDACS, and the other snapshot-only integrations listed in the registry have finite retention. EIA Today in Energy now has an annual archive index. An extended outage can leave a gap beyond the provider's feed retention. Date-windowed adapters resume historical collection from their checkpoints.
- Automatic cross-source grouping currently covers explicit GDACS identities cited by NASA EONET. Other exact citations and Federal Register docket matches support related links. Related events depend on the curated sources and identifiers available.
- EONET polygon-only records, domestic or sovereign-wide statistics, and posts with no provider-supplied point stay in the feed. The globe shows up to 500 mapped records for the active filters.
- New analysis is paced by the configured batch size. Human-reviewed narrative intelligence, broader semantic correlation and independently reviewed benchmark gold labels remain future work.
- The Phase III benchmark has 112 cases. Several are templated extraction and abstention questions. Results characterize those cases and this workstation. Device memory sampling includes other workstation activity.
- Optional cloud synchronization was verified over TLS on disposable local PostgreSQL. Production deployment and an external host require approved infrastructure and credentials.
- The installed Starlette test client emits a dependency deprecation warning with the pinned HTTPX package.

[Verification](Verification.md) · [Roadmap](Roadmap.md)
