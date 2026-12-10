"""Active public-source registry and source-specific schedules."""

from datetime import timedelta

from .expansion_documents import (
    EiaTodayEnergy, FederalReserveMonetary, GovInfoLaws, NasaResearch, NoaaSpaceWeather, SecDisclosures,
    SmithsonianVolcanoes, UnitedKingdomDiplomacy, UsaSpendingContracts, UsgsPublications,
)
from .expansion_series import (
    BankOfCanadaRates, ComtradeExports, EiaPetroleum, GlobalTemperature, TreasuryAuctions, UsDroughtMonitor,
    WorldBankIndicators,
)
from .public_sources import SOURCES as PHASE_II_SOURCES, NewsFeed

SOURCES = (
    *(EiaTodayEnergy() if adapter.id == "eia-today" else adapter for adapter in PHASE_II_SOURCES),
    NewsFeed("un-press", "UN Press and Meetings Coverage", "global-affairs", "https://press.un.org/en/rss.xml"),
    NewsFeed("gao-reports", "U.S. Government Accountability Office", "government", "https://www.gao.gov/rss/reports.xml"),
    NewsFeed("us-dot-grants", "U.S. Department of Transportation Grant Toolkit", "infrastructure",
             "https://www.transportation.gov/rss.xml", path_prefix="/rural/grant-toolkit/",
             seed_backfill=timedelta(days=45)),
    NewsFeed("bts-releases", "U.S. Bureau of Transportation Statistics", "transportation",
             "https://www.bts.gov/rss.xml", path_prefix="/newsroom/"),
    NewsFeed("bea-releases", "U.S. Bureau of Economic Analysis", "economics", "https://apps.bea.gov/rss/rss.xml",
             alternate_hosts=("www.bea.gov", "bea.gov")),
    FederalReserveMonetary(), BankOfCanadaRates(), UnitedKingdomDiplomacy(), GovInfoLaws(),
    UsaSpendingContracts(), TreasuryAuctions(), WorldBankIndicators(), ComtradeExports(), EiaPetroleum(),
    GlobalTemperature(), UsDroughtMonitor(), SmithsonianVolcanoes(), NoaaSpaceWeather(), NasaResearch(),
    UsgsPublications(),
)
SOURCE_NAMES = {source.id: source.name for source in SOURCES} | {SecDisclosures.id: SecDisclosures.name}
SOURCE_INTERVALS = {source.id: getattr(source, "interval", timedelta(0)) for source in SOURCES}
ROLLING_FEEDS = {source.id for source in SOURCES if getattr(source, "latest_snapshot", False)}


def active_sources(sec_contact: str | None = None):
    return (*SOURCES, SecDisclosures(sec_contact)) if sec_contact else SOURCES


def supports_archive(source) -> bool:
    return not getattr(source, "latest_snapshot", False) or hasattr(source, "fetch_archive")


ARCHIVE_SOURCES = {source.id for source in SOURCES if supports_archive(source)} | {SecDisclosures.id}
