"""Validated configuration for the Windows engine and local preview."""

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from dotenv import dotenv_values

from .engine.correlation import Scoring, load_scoring
from .engine.catalog import SOURCES, SOURCE_NAMES

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_SOURCES = tuple(source.id for source in SOURCES)
LOOPBACK = "127.0.0.1"


class ConfigurationError(ValueError):
    """A configuration error with a message safe to print."""


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    poll_minutes: int
    backfill_days: int
    process_batch: int
    status_port: int
    preview_port: int
    freshness_hours: int
    ollama_url: str
    ollama_model: str | None
    ollama_autostart: bool
    scoring: Scoring
    source_ids: tuple[str, ...]
    collection_windows: int
    ai_budget_seconds: int
    ollama_threads: int
    ollama_keep_alive: int
    ai_hours: tuple[time, time] | None
    sec_contact: str | None = field(repr=False)
    cloud_url: str | None = field(repr=False)
    migration_url: str | None = field(repr=False)

    @property
    def queue_path(self) -> Path:
        return self.data_dir / "engine.sqlite3"

    @property
    def preview_database_url(self) -> str:
        return f"sqlite:///{(self.data_dir / 'published.sqlite3').as_posix()}"

    def ai_allowed(self, now: datetime | None = None) -> bool:
        if self.ai_hours is None:
            return True
        start, end = self.ai_hours
        current = (now or datetime.now().astimezone()).time()
        return start <= current < end if start < end else current >= start or current < end


def load_settings() -> Settings:
    config_file = (ROOT / os.environ.get("PS_CONFIG_FILE", ".env")).resolve()
    if "PS_CONFIG_FILE" in os.environ and not config_file.is_file():
        raise ConfigurationError("PS_CONFIG_FILE must point to an existing configuration file.")
    values = dotenv_values(config_file, interpolate=False) | dict(os.environ)

    def value(key: str, default: str = "") -> str:
        return (values.get(key, default) or "").strip()

    def integer(key: str, default: int, minimum: int, maximum: int) -> int:
        try:
            result = int(value(key, str(default)))
        except ValueError:
            raise ConfigurationError(f"{key} must be an integer from {minimum} to {maximum}.") from None
        if not minimum <= result <= maximum:
            raise ConfigurationError(f"{key} must be an integer from {minimum} to {maximum}.")
        return result

    ollama_url = value("PS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    try:
        ollama = urlsplit(ollama_url)
        valid_ollama = (
            ollama.scheme == "http"
            and ollama.hostname in {LOOPBACK, "localhost", "::1"}
            and ollama.username is None
            and not (ollama.path or ollama.query or ollama.fragment)
            and ollama.port != 0
        )
    except ValueError:
        valid_ollama = False
    if not valid_ollama:
        raise ConfigurationError("PS_OLLAMA_URL must be a loopback HTTP origin.")

    autostart = value("PS_OLLAMA_AUTOSTART", "true").lower()
    if autostart not in {"true", "false"}:
        raise ConfigurationError("PS_OLLAMA_AUTOSTART must be true or false.")

    status_port = integer("PS_STATUS_PORT", 8766, 1024, 65535)
    preview_port = integer("PS_PREVIEW_PORT", 8000, 1024, 65535)
    if status_port == preview_port:
        raise ConfigurationError("PS_STATUS_PORT and PS_PREVIEW_PORT must differ.")
    scoring_file = value("PS_SCORING_FILE")
    try:
        scoring = load_scoring((ROOT / scoring_file).resolve() if scoring_file else None)
    except ValueError as error:
        raise ConfigurationError(str(error)) from None

    cloud_url = value("PS_CLOUD_DATABASE_URL") or None
    migration_url = value("PS_MIGRATION_DATABASE_URL") or None
    for key, dsn in (("PS_CLOUD_DATABASE_URL", cloud_url), ("PS_MIGRATION_DATABASE_URL", migration_url)):
        if dsn:
            try:
                parts = urlsplit(dsn)
                valid_dsn = (
                    parts.scheme in {"postgresql", "postgres"}
                    and bool(parts.hostname and parts.path.strip("/"))
                    and parse_qs(parts.query).get("sslmode") == ["verify-full"]
                )
            except ValueError:
                valid_dsn = False
            if not valid_dsn:
                raise ConfigurationError(f"{key} must be a PostgreSQL URL with sslmode=verify-full.")

    sec_contact = value("PS_SEC_CONTACT") or None
    if sec_contact and not re.fullmatch(r"[A-Za-z0-9._+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", sec_contact):
        raise ConfigurationError("PS_SEC_CONTACT must be a single operational contact email.")
    configured_sources = value("PS_SOURCES")
    source_ids = tuple(dict.fromkeys(part.strip() for part in configured_sources.split(",") if part.strip()))
    if not source_ids:
        source_ids = (*EXPECTED_SOURCES, "sec-corporate-filings") if sec_contact else EXPECTED_SOURCES
    if set(source_ids) - SOURCE_NAMES.keys():
        raise ConfigurationError("PS_SOURCES contains an unknown source ID. Run the sources command for valid IDs.")
    if "sec-corporate-filings" in source_ids and not sec_contact:
        raise ConfigurationError("PS_SEC_CONTACT is required to enable the SEC adapter.")
    schedule = value("PS_AI_HOURS")
    ai_hours = None
    if schedule:
        try:
            if not re.fullmatch(r"\d{2}:\d{2}-\d{2}:\d{2}", schedule):
                raise ValueError
            first, last = map(time.fromisoformat, schedule.split("-"))
            if first == last:
                raise ValueError
            ai_hours = (first, last)
        except ValueError:
            raise ConfigurationError("PS_AI_HOURS must use a nonempty HH:MM-HH:MM local time range.") from None

    return Settings(
        data_dir=(ROOT / value("PS_DATA_DIR", "data")).resolve(),
        poll_minutes=integer("PS_POLL_MINUTES", 15, 1, 1440),
        backfill_days=integer("PS_BACKFILL_DAYS", 7, 1, 30),
        process_batch=integer("PS_PROCESS_BATCH", 4, 1, 100),
        status_port=status_port,
        preview_port=preview_port,
        freshness_hours=integer("PS_FRESHNESS_HOURS", 6, 1, 168),
        ollama_url=ollama_url,
        ollama_model=value("PS_OLLAMA_MODEL", "gemma4:12b") or None,
        ollama_autostart=autostart == "true",
        scoring=scoring,
        source_ids=source_ids,
        collection_windows=integer("PS_COLLECTION_WINDOWS", 7, 1, 60),
        ai_budget_seconds=integer("PS_AI_BUDGET_SECONDS", 90, 0, 3600),
        ollama_threads=integer("PS_OLLAMA_THREADS", 4, 1, 128),
        ollama_keep_alive=integer("PS_OLLAMA_KEEP_ALIVE_SECONDS", 30, 0, 3600),
        ai_hours=ai_hours,
        sec_contact=sec_contact,
        cloud_url=cloud_url,
        migration_url=migration_url,
    )

