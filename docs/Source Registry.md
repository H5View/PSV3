# Data Source Registry

All enabled endpoints are HTTPS and keyless. A healthy poll can legitimately return zero new records.

| Source ID | Coverage | Collection and recovery |
| --- | --- | --- |
| `usgs-earthquakes` | Global catalog earthquakes at magnitude 4.5 or higher | Date windows and pagination with a two-day recheck. Original event time and reported epicenter. [USGS Catalog API](https://earthquake.usgs.gov/fdsnws/event/1/) |
| `federal-register` | U.S. final rules, proposed rules, and presidential documents | Publication-day queries with pagination and a two-day recheck. Federal jurisdiction stays unpinned. [Federal Register API](https://www.federalregister.gov/reader-aids/developer-resources/rest-api) |
| `un-news` | International affairs and humanitarian reporting | Official rolling RSS snapshot of headlines, excerpts and story links. [UN News](https://www.un.org/en/department-global-communications/news-media) |
| `treasury-spending` | U.S. federal monthly outlays from Monthly Treasury Statement Table 1 | Queries the observation month and uses the matching current fiscal-year line. Table presentation rounds to millions, while the API row provides dollar values. A 62-day recheck accommodates delayed monthly releases. [Treasury Fiscal Data](https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/summary-of-receipts-outlays-and-the-deficit-surplus-of-the-u-s-government) |
| `bls-cpi` | U.S. monthly, unadjusted, all-items CPI-U series CUUR0000SA0 | Keyless BLS API v1 queries one year at a time and caches each response for six hours to limit quota use. A 62-day recheck accommodates release lag. [BLS Public Data API](https://www.bls.gov/developers/) |
| `eia-today` | Energy markets, statistics and infrastructure publications | Official Today in Energy RSS plus the annual article index. Archive entries retain the original story ID with date precision and a source link. [EIA Today in Energy](https://www.eia.gov/todayinenergy/about.php) |
| `nasa-news` | Space, research, engineering and agency announcements | Official rolling NASA RSS. Published NASA and NASA Science article domains. [NASA RSS](https://www.nasa.gov/rss-feeds/) |
| `nasa-eonet` | Global natural event tracker, including fires and storms | Date-windowed EONET API v3. Original source links remain available. Point geometries can render as regional markers. [NASA EONET v3](https://eonet.gsfc.nasa.gov/docs/v3) |
| `gdacs` | Global wildfire, cyclone, flood, volcano and drought alerts | Official rolling alert RSS with GDACS report links and source-supplied points. Earthquake collection is handled by USGS. [GDACS feeds](https://www.gdacs.org/feed_reference.aspx) |
| `treasury-yields` | U.S. Treasury daily 2-, 10-, and 30-year par yields | Monthly XML requests support dated recovery. Observation dates remain distinct from article publication times. [Daily Interest Rate XML](https://home.treasury.gov/treasury-daily-interest-rate-xml-feed) |

Snapshot-only feeds can recover records still in their snapshots after a long outage. Dated sources resume from saved cursors. The public freshness panel labels rolling feeds and reports check times separately from event and observation dates.

[Project Overview](Project%20Overview.md) · [Operations](Operations.md) · [Known Issues](Known%20Issues.md)

## Phase III integrations

| Source ID | Scope and historical coverage | Official reference |
| --- | --- | --- |
| `un-press` | Rolling UN meetings coverage and formal statements. | [UN Press](https://press.un.org/en/rss.xml) |
| `gao-reports` | Rolling federal audit and oversight reports. | [GAO report feed](https://www.gao.gov/rss/reports.xml) |
| `us-dot-grants` | Rolling rural grant toolkit updates visible in the DOT feed. | [DOT Grant Toolkit](https://www.transportation.gov/rural/grant-toolkit) |
| `bts-releases` | Rolling transport-statistics newsroom releases, including aviation and freight. | [BTS Newsroom](https://www.bts.gov/newsroom) |
| `bea-releases` | Rolling U.S. economic and international trade releases. | [BEA release feed](https://apps.bea.gov/rss/rss.xml) |
| `fed-monetary` | Monetary releases and dated HTML statements or implementation notes listed in the FOMC calendar. Archive depth follows the years exposed by that calendar. | [FOMC calendars](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm) |
| `boc-policy-rate` | Changes in the Bank of Canada overnight rate target. Dated Valet series history. | [Valet API](https://www.bankofcanada.ca/valet/docs) |
| `uk-fcdo` | Date-filtered UK Foreign Office press releases. Coverage follows the GOV.UK search index. | [GOV.UK Search API](https://docs.publishing.service.gov.uk/repos/search-api.html) |
| `govinfo-public-laws` | Enacted U.S. public laws from dated sitemaps and package metadata. GovInfo coverage begins with the 104th Congress. | [GovInfo Public and Private Laws](https://www.govinfo.gov/help/plaw) |
| `usaspending-contracts` | Positive federal contract transactions of at least $10 million. Search history begins October 2007. | [USAspending API](https://api.usaspending.gov/docs/endpoints) |
| `treasury-auctions` | Historical Treasury security auction results with amounts accepted. | [Treasury Securities Auctions](https://fiscaldata.treasury.gov/datasets/treasury-securities-auctions-data/) |
| `world-bank-indicators` | Annual real GDP growth and CPI inflation for eight selected economies. Series-specific annual history and gaps. | [World Bank Indicators API](https://datahelpdesk.worldbank.org/knowledgebase/articles/889392-about-the-indicators-api) |
| `un-comtrade` | Annual merchandise exports to all partners for the United States, China and Germany. Public preview is scoped to one aggregate per reporter and year. | [UN Comtrade](https://comtradeplus.un.org/) |
| `eia-petroleum` | U.S. weekly crude production and products supplied. Date windows filter the published series archives, with crude production beginning in 1983. | [EIA historical crude production](https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s=WCRFPUS2&f=W) |
| `noaa-global-temperature` | Monthly global land and ocean temperature departures from NOAA's published baseline. Date-windowed observations. | [NOAA Climate at a Glance](https://www.ncei.noaa.gov/access/monitoring/climate-at-a-glance/global/time-series) |
| `us-drought-monitor` | Dated weekly percentages for extreme and exceptional drought in the contiguous United States. | [U.S. Drought Monitor data](https://droughtmonitor.unl.edu/DmData/DataDownload.aspx) |
| `smithsonian-volcanoes` | Rolling Smithsonian weekly volcanic activity reports with provider points. | [Weekly Volcano RSS](https://volcano.si.edu/news/WeeklyVolcanoRSS.xml) |
| `noaa-space-weather` | Rolling NOAA three-hour planetary Kp values, published when Kp is at least 4. Quiet intervals may produce zero events. | [NOAA Planetary K-index](https://www.swpc.noaa.gov/products/planetary-k-index) |
| `nasa-ntrs` | Rolling recently indexed public aerospace research reports. Dates describe indexing. | [NASA Technical Reports Server](https://ntrs.nasa.gov/) |
| `usgs-publications` | Rolling publication and revision records in the USGS Publications Warehouse. | [USGS Publications Warehouse](https://pubs.usgs.gov/) |
| `sec-corporate-filings` | Opt-in EDGAR filing metadata for six selected issuers. Uses dated recent and historical submission JSON segments. Supply an operational contact in `PS_SEC_CONTACT`. | [SEC EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) |
