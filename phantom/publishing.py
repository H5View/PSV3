"""Durable publication storage, shared by the local writer and public reader."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import Category, IntelligenceEvent, SourceStatus

_SCHEMA = "phantom_public"
_MIGRATIONS = Path(__file__).with_name("migrations")
_SQLITE_PREFIX = "sqlite:///"


class PublicationError(RuntimeError):
    """The publication database could not complete an operation."""


class PublishedStore:
    def __init__(self, dsn: str, *, writable: bool, migration: bool = False) -> None:
        self.writable = writable
        self._sqlite_path: Path | None = None
        self._postgres_parameters: dict[str, Any] = {}

        if dsn.startswith(_SQLITE_PREFIX) and dsn[len(_SQLITE_PREFIX):]:
            self._sqlite_path = Path(dsn[len(_SQLITE_PREFIX):]).resolve()
            self._table_prefix = ""
        elif dsn.startswith(("postgresql://", "postgres://")):
            import psycopg
            from psycopg.conninfo import conninfo_to_dict

            self._table_prefix = f"{_SCHEMA}."
            try:
                self._postgres_parameters = conninfo_to_dict(dsn)
            except psycopg.Error as exc:
                raise ValueError("Invalid PostgreSQL publication URL") from exc

            sslmode = self._postgres_parameters.get("sslmode")
            host = self._postgres_parameters.get("host")
            if writable and not migration and (sslmode != "verify-full" or not host):
                raise ValueError("PostgreSQL publishing requires a host and sslmode=verify-full")
            if sslmode not in {None, "require", "verify-ca", "verify-full"}:
                raise ValueError("PostgreSQL publication connections require TLS")
            self._postgres_parameters.setdefault("sslmode", "require")
            self._postgres_parameters["gssencmode"] = "disable"
            self._postgres_parameters.setdefault("connect_timeout", 8)
        else:
            raise ValueError("Use a sqlite:/// or postgresql:// publication database URL")

    @property
    def is_sqlite(self) -> bool:
        return self._sqlite_path is not None

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        if self._sqlite_path is not None:
            try:
                if self.writable:
                    self._sqlite_path.parent.mkdir(parents=True, exist_ok=True)
                    target = self._sqlite_path
                else:
                    target = self._sqlite_path.as_uri() + "?mode=ro"
                with closing(sqlite3.connect(target, uri=not self.writable, timeout=8)) as connection:
                    with connection:
                        connection.execute("BEGIN IMMEDIATE" if self.writable else "BEGIN")
                        yield connection
            except (OSError, sqlite3.Error) as exc:
                raise PublicationError("SQLite publication operation failed") from exc
            return

        import psycopg

        try:
            with psycopg.connect(**self._postgres_parameters) as connection:
                if not self.writable:
                    connection.read_only = True
                    connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
                yield connection
        except psycopg.Error as exc:
            raise PublicationError("PostgreSQL publication operation failed") from exc

    def _execute(self, connection: Any, sql: str, parameters: Sequence[Any] = ()) -> Any:
        if not self.is_sqlite:
            sql = sql.replace("?", "%s")
        return connection.execute(sql, parameters)

    def _timestamp(self, value: datetime) -> datetime | str:
        value = value.astimezone(UTC)
        if self.is_sqlite:
            return value.isoformat(timespec="microseconds")
        return value

    def _event_payload(self, event: IntelligenceEvent) -> Any:
        if self.is_sqlite:
            return event.model_dump_json()

        from psycopg.types.json import Jsonb

        return Jsonb(event.model_dump(mode="json"))

    @staticmethod
    def _event_from_row(payload: Any) -> IntelligenceEvent:
        if isinstance(payload, str):
            return IntelligenceEvent.model_validate_json(payload)
        return IntelligenceEvent.model_validate(payload)

    def publish(
        self,
        events: Sequence[IntelligenceEvent],
        sources: Sequence[SourceStatus],
    ) -> None:
        if not self.writable:
            raise PublicationError("Publication store is read-only")
        if not events and not sources:
            return

        # A retry of an older batch cannot overwrite a more recent version or
        # rewind the source's last successful collection.
        with self._connection() as connection:
            for event in sorted(events, key=lambda event: event.id):
                self._execute(
                    connection,
                    f"""
                    INSERT INTO {self._table_prefix}events AS existing
                        (id, category, published_at, updated_at, significance, payload)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        category = excluded.category,
                        published_at = excluded.published_at,
                        updated_at = excluded.updated_at,
                        significance = excluded.significance,
                        payload = excluded.payload
                    WHERE excluded.updated_at > existing.updated_at
                    """,
                    (
                        event.id,
                        event.category,
                        self._timestamp(event.published_at),
                        self._timestamp(event.updated_at),
                        event.significance,
                        self._event_payload(event),
                    ),
                )
            for source in sorted(sources, key=lambda source: source.source_id):
                self._execute(
                    connection,
                    f"""
                    INSERT INTO {self._table_prefix}sources AS existing (source_id, name, last_success_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT (source_id) DO UPDATE SET
                        name = excluded.name,
                        last_success_at = excluded.last_success_at
                    WHERE excluded.last_success_at > existing.last_success_at
                    """,
                    (source.source_id, source.name, self._timestamp(source.last_success_at)),
                )

    def list_events(
        self,
        *,
        category: Category | None = None,
        since: datetime | None = None,
        min_significance: int = 0,
        limit: int = 100,
        offset: int = 0,
        mapped_only: bool = False,
        until: datetime | None = None,
        country: str | None = None,
        entity: str | None = None,
        order: str = "priority",
    ) -> tuple[list[IntelligenceEvent], list[SourceStatus]]:
        filters, parameters = self._event_filters(category, since, until, country, entity, min_significance)
        if mapped_only:
            filters += f" AND {self._latitude} IS NOT NULL"
        parameters.extend((limit, offset))
        ranking = "published_at DESC, significance DESC" if order == "recent" else "significance DESC, published_at DESC"

        with self._connection() as connection:
            events = self._execute(
                connection,
                f"""
                SELECT payload FROM {self._table_prefix}events WHERE {filters}
                ORDER BY {ranking}, id ASC LIMIT ? OFFSET ?
                """,
                parameters,
            ).fetchall()
            sources = self._execute(
                connection,
                f"SELECT source_id, name, last_success_at FROM {self._table_prefix}sources ORDER BY source_id",
            ).fetchall()

        return [self._event_from_row(row[0]) for row in events], [
            SourceStatus(source_id=source_id, name=name, last_success_at=last_success_at)
            for source_id, name, last_success_at in sources
        ]

    @property
    def _latitude(self) -> str:
        return ("json_extract(payload, '$.location.latitude')" if self.is_sqlite
                else "payload->'location'->>'latitude'")

    def _event_filters(self, category, since, until, country, entity, min_significance=0):
        active = ("json_extract(payload, '$.superseded_by') IS NULL" if self.is_sqlite
                  else "payload->>'superseded_by' IS NULL")
        conditions = [active, "significance >= ?"]
        parameters: list[Any] = [min_significance]
        if category is not None:
            conditions.append("category = ?")
            parameters.append(category)
        if since is not None:
            conditions.append("published_at >= ?")
            parameters.append(self._timestamp(since))
        if until is not None:
            conditions.append("published_at < ?")
            parameters.append(self._timestamp(until))
        if country is not None:
            conditions.append(
                "EXISTS (SELECT 1 FROM json_each(payload, '$.countries') WHERE value = ?)" if self.is_sqlite
                else "jsonb_exists(payload->'countries', ?)"
            )
            parameters.append(country)
        if entity is not None:
            conditions.append(
                "EXISTS (SELECT 1 FROM json_each(payload, '$.entities') WHERE json_extract(value, '$.id') = ?)"
                if self.is_sqlite else
                "EXISTS (SELECT 1 FROM jsonb_array_elements(payload->'entities') item WHERE item->>'id' = ?)"
            )
            parameters.append(entity)
        return " AND ".join(conditions), parameters

    def summarize(self, *, since=None, until=None, category=None, country=None, min_significance=0) -> dict:
        filters, values = self._event_filters(category, since, until, country, None, min_significance)
        table = f"{self._table_prefix}events"
        current_day = "substr(published_at, 1, 10)" if self.is_sqlite else "(published_at AT TIME ZONE 'UTC')::date"
        country_lateral = ("JOIN json_each(payload, '$.countries') c" if self.is_sqlite
                           else "CROSS JOIN LATERAL jsonb_array_elements_text(payload->'countries') AS c(value)")
        with self._connection() as connection:
            categories = self._execute(
                connection, f"SELECT category, count(*) FROM {table} WHERE {filters} GROUP BY category", values,
            ).fetchall()
            countries = self._execute(
                connection,
                f"""SELECT c.value, count(*), sum(CASE WHEN {self._latitude} IS NOT NULL THEN 1 ELSE 0 END)
                    FROM {table} {country_lateral} WHERE {filters} GROUP BY c.value ORDER BY count(*) DESC, c.value""",
                values,
            ).fetchall()
            days = self._execute(
                connection, f"""SELECT {current_day} AS day, count(*) FROM {table} WHERE {filters}
                                  GROUP BY day ORDER BY day DESC LIMIT 366""", values,
            ).fetchall()
        return {"total": sum(count for _, count in categories), "categories": dict(categories),
                "countries": [{"code": code, "events": count, "mapped": mapped} for code, count, mapped in countries],
                "timeline": [{"date": str(day), "events": count} for day, count in reversed(days)]}

    def get_event(self, event_id: str) -> IntelligenceEvent | None:
        with self._connection() as connection:
            visited = set()
            while event_id not in visited and len(visited) < 32:
                visited.add(event_id)
                row = self._execute(
                    connection, f"SELECT payload FROM {self._table_prefix}events WHERE id = ?", (event_id,)
                ).fetchone()
                if row is None:
                    return None
                event = self._event_from_row(row[0])
                if event.superseded_by is None:
                    return event
                event_id = event.superseded_by
        return None

    def check(self) -> None:
        with self._connection() as connection:
            self._execute(connection, f"SELECT id FROM {self._table_prefix}events LIMIT 0")
            self._execute(connection, f"SELECT source_id FROM {self._table_prefix}sources LIMIT 0")


def open_store(dsn: str, *, writable: bool = False) -> PublishedStore:
    return PublishedStore(dsn, writable=writable)


def migrate(dsn: str) -> None:
    """Apply ordered migrations with an owner credential or local SQLite path."""
    store = PublishedStore(dsn, writable=True, migration=True)
    dialect = "sqlite" if store.is_sqlite else "postgres"
    versions = f"{store._table_prefix}schema_versions"
    migrations = sorted((_MIGRATIONS / dialect).glob("[0-9][0-9][0-9]_*.sql"))
    if not migrations:
        raise PublicationError("Publication migrations are missing")
    with store._connection() as connection:
        if not store.is_sqlite:
            connection.execute("SELECT pg_advisory_xact_lock(916420318)")
            connection.execute(f"CREATE SCHEMA IF NOT EXISTS {_SCHEMA}")
        connection.execute(f"CREATE TABLE IF NOT EXISTS {versions} (version TEXT PRIMARY KEY)")
        applied = {row[0] for row in connection.execute(f"SELECT version FROM {versions}")}
        for migration in migrations:
            if migration.stem in applied:
                continue
            sql = migration.read_text(encoding="utf-8")
            if store.is_sqlite:
                # executescript commits implicitly. Keep the version and DDL
                # in the same transaction by executing complete statements.
                statement = ""
                for line in sql.splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        connection.execute(statement)
                        statement = ""
                if statement.strip():
                    raise PublicationError(f"Incomplete SQLite migration {migration.name}")
            else:
                connection.execute(sql, prepare=False)
            store._execute(connection, f"INSERT INTO {versions} (version) VALUES (?)", (migration.stem,))
