"""Persist collection windows and retain publication work until each target acknowledges it."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Iterator

from phantom.models import EntityLink, IntelligenceEvent, LinkEvidence, Relationship, SourceStatus

from .correlation import Scoring, citation_key
from .ollama import evidence_digest
from .public_sources import entity_id
from .sources import Observation


def timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _next_revision(previous: IntelligenceEvent | None = None) -> datetime:
    now = datetime.now(UTC)
    if previous is None:
        return now
    return max(now, previous.updated_at + timedelta(microseconds=1))


class Queue:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            migrations = sorted(Path(__file__).with_name("migrations").glob("*.sql"))
            if version > len(migrations):
                raise RuntimeError(f"Unsupported collection queue database version {version}")
            for migration in migrations[version:]:
                statement = ""
                for line in migration.read_text(encoding="utf-8").splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        db.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError(f"Incomplete queue migration {migration.name}")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def start_source(self, source_id: str, name: str, initial_cursor: datetime) -> sqlite3.Row:
        with self.connection() as db:
            db.execute(
                "INSERT INTO source_state (source_id, name, cursor_at) VALUES (?, ?, ?) "
                "ON CONFLICT (source_id) DO NOTHING",
                (source_id, name, timestamp(initial_cursor)),
            )
            return db.execute("SELECT * FROM source_state WHERE source_id = ?", (source_id,)).fetchone()

    def failure(self, source_id: str, cursor: datetime, message: str, retry_at: datetime | None) -> None:
        with self.connection() as db:
            db.execute(
                "UPDATE source_state SET last_error = ?, retry_at = ? WHERE source_id = ? AND cursor_at = ?",
                (message, timestamp(retry_at) if retry_at else None, source_id, timestamp(cursor)),
            )

    def commit_window(
        self,
        source_id: str,
        cursor: datetime,
        end: datetime,
        observations: list[Observation],
        completed_at: datetime | None,
    ) -> int | None:
        checkpoint = timestamp(completed_at) if completed_at else None
        with self.connection() as db:
            applied = db.execute(
                """
                UPDATE source_state
                   SET cursor_at = ?, retry_at = NULL, last_error = NULL,
                       last_success_at = CASE
                           WHEN ? > COALESCE(last_success_at, '') THEN ? ELSE last_success_at END
                 WHERE source_id = ? AND cursor_at = ?
                """,
                (timestamp(end), checkpoint, checkpoint, source_id, timestamp(cursor)),
            ).rowcount
            if applied == 0:
                return None
            return self._ingest(db, source_id, observations)

    def start_archive(self, source_id: str, start: datetime, end: datetime) -> sqlite3.Row:
        beginning, ending = timestamp(start), timestamp(end)
        with self.connection() as db:
            db.execute("INSERT OR IGNORE INTO archive_state VALUES (?, ?, ?, ?, NULL, NULL)",
                       (source_id, beginning, ending, beginning))
            return db.execute("SELECT * FROM archive_state WHERE source_id = ? AND start_at = ? AND end_at = ?",
                              (source_id, beginning, ending)).fetchone()

    def archive_failure(self, job, cursor: datetime, error: str, retry_at: datetime | None) -> None:
        with self.connection() as db:
            db.execute(
                """UPDATE archive_state SET last_error = ?, retry_at = ?
                   WHERE source_id = ? AND start_at = ? AND end_at = ? AND cursor_at = ?""",
                (error, timestamp(retry_at) if retry_at else None, job["source_id"], job["start_at"],
                 job["end_at"], timestamp(cursor)),
            )

    def commit_archive(self, job, cursor: datetime, end: datetime, observations: list[Observation]) -> int | None:
        with self.connection() as db:
            applied = db.execute(
                """UPDATE archive_state SET cursor_at = ?, last_error = NULL, retry_at = NULL
                   WHERE source_id = ? AND start_at = ? AND end_at = ? AND cursor_at = ?""",
                (timestamp(end), job["source_id"], job["start_at"], job["end_at"], timestamp(cursor)),
            ).rowcount
            return self._ingest(db, job["source_id"], observations) if applied else None

    def _ingest(self, db: sqlite3.Connection, source_id: str, observations: list[Observation]) -> int:
        changed = 0
        for observation in observations:
            draft = observation.draft
            fingerprint = sha256(json.dumps(
                [observation.raw, observation.canonical_id, observation.citation_urls], sort_keys=True,
            ).encode("utf-8")).hexdigest()
            updated = db.execute(
                """
                INSERT INTO observations (
                    id, source_id, source_modified_at, fingerprint, raw_payload, collected_at,
                    published_at, significance, canonical_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    source_modified_at = excluded.source_modified_at,
                    raw_version = observations.raw_version + 1,
                    raw_payload = excluded.raw_payload, fingerprint = excluded.fingerprint,
                    published_at = excluded.published_at, significance = excluded.significance,
                    canonical_id = excluded.canonical_id
                WHERE excluded.source_id = observations.source_id
                  AND excluded.source_modified_at >= observations.source_modified_at
                  AND excluded.fingerprint <> observations.fingerprint
                """,
                (draft.id, source_id, timestamp(observation.source_modified_at), fingerprint,
                 observation.model_dump_json(), timestamp(draft.collected_at), timestamp(draft.published_at),
                 draft.significance, observation.canonical_id),
            ).rowcount
            if updated:
                changed += updated
                self._save_dockets(db, draft.id, observation.docket_keys)
                self._save_citations(db, observation)
        return changed

    @staticmethod
    def _save_citations(db: sqlite3.Connection, observation: Observation) -> None:
        identifier = observation.draft.id
        old = {(row["url"], row["role"]) for row in db.execute(
            "SELECT url, role FROM observation_links WHERE event_id = ?", (identifier,)
        )}
        pairs = [(observation.draft.sources[0].url, "reference")]
        pairs.extend((url, "citation") for url in observation.citation_urls)
        new = {(key, role) for url, role in pairs if (key := citation_key(url))}
        if old == new:
            return
        for url in {url for url, _ in old ^ new}:
            db.execute(
                """INSERT OR IGNORE INTO dirty_events
                   SELECT COALESCE(o.canonical_id, o.id) FROM observation_links l
                   JOIN observations o ON o.id = l.event_id
                   WHERE l.url = ?""",
                (url,),
            )
        db.execute("DELETE FROM observation_links WHERE event_id = ?", (identifier,))
        db.executemany("INSERT INTO observation_links VALUES (?, ?, ?)",
                       [(identifier, url, role) for url, role in sorted(new)])

    def set_scoring(self, scoring: Scoring) -> None:
        policy = json.dumps({"projection": 3, "scoring": scoring.model_dump()}, sort_keys=True)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                """INSERT INTO scoring_state VALUES (1, ?) ON CONFLICT (id) DO UPDATE SET policy = excluded.policy
                   WHERE policy <> excluded.policy""", (policy,)
            ).rowcount
            if changed:
                db.execute("INSERT OR IGNORE INTO dirty_events SELECT COALESCE(canonical_id, id) FROM observations")

    def project(self, scoring: Scoring, limit: int = 200) -> int:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            groups = db.execute(
                """SELECT d.id FROM dirty_events d WHERE NOT EXISTS (
                       SELECT 1 FROM observations o WHERE COALESCE(o.canonical_id, o.id) = d.id
                       AND o.normalized_version < o.raw_version
                   ) ORDER BY d.id LIMIT ?""", (limit,)
            ).fetchall()
            for row in groups:
                self._project_group(db, row["id"], scoring)
                db.execute("DELETE FROM dirty_events WHERE id = ?", (row["id"],))
        return len(groups)

    @staticmethod
    def _project_group(db: sqlite3.Connection, group: str, scoring: Scoring) -> None:
        rows = db.execute(
            """SELECT id, source_id, raw_payload, event_payload FROM observations
               WHERE COALESCE(canonical_id, id) = ? ORDER BY (id <> ?) ASC, source_id, id""",
            (group, group),
        ).fetchall()
        previous = db.execute("SELECT event_payload FROM unified_events WHERE id = ?", (group,)).fetchone()
        old = IntelligenceEvent.model_validate_json(previous["event_payload"]) if previous else None
        if not rows:
            replacement = db.execute("SELECT to_id FROM moved_events WHERE from_id = ?", (group,)).fetchone()
            if old and replacement and old.superseded_by != replacement["to_id"]:
                retired = old.model_copy(update={"superseded_by": replacement["to_id"],
                                                 "updated_at": _next_revision(old)})
                db.execute(
                    "UPDATE unified_events SET event_version = event_version + 1, event_payload = ? WHERE id = ?",
                    (retired.model_dump_json(), group),
                )
            return
        reports = [IntelligenceEvent.model_validate_json(row["event_payload"]) for row in rows]
        base = reports[0]
        observed = Observation.model_validate_json(rows[0]["raw_payload"])
        sources = {}
        direct = [event.sources[0] for event in reports]
        for ref in [*direct, *(ref for event in reports for ref in event.sources[1:])]:
            sources.setdefault(citation_key(ref.url) or ref.url, ref)
        reporters = len({row["source_id"] for row in rows})
        factors = scoring.factors(observed, reporters)

        related = {}
        citations = {}
        for event in reports:
            for identifier in event.related_event_ids:
                related[identifier] = "Shared Federal Register docket identifier"
                docket = db.execute(
                    """SELECT own.docket_key FROM observation_dockets own
                       JOIN observation_dockets peer ON own.docket_key = peer.docket_key
                       WHERE own.event_id = ? AND peer.event_id = ? ORDER BY own.docket_key LIMIT 1""",
                    (event.id, identifier),
                ).fetchone()
                if docket:
                    citations[identifier] = ("docket ID", docket[0], event.sources[0])
        for peer in db.execute(
            """SELECT DISTINCT COALESCE(peer.canonical_id, peer.id) AS id, own.url
               FROM observations member JOIN observation_links own ON own.event_id = member.id
               JOIN observation_links other ON other.url = own.url AND other.role <> own.role
               JOIN observations peer ON peer.id = other.event_id
               WHERE COALESCE(member.canonical_id, member.id) = ?
                 AND COALESCE(peer.canonical_id, peer.id) <> ?
                 AND 1 = (
                    SELECT count(DISTINCT COALESCE(referenced.canonical_id, referenced.id))
                    FROM observation_links ref JOIN observations referenced ON referenced.id = ref.event_id
                    WHERE ref.url = own.url AND ref.role = 'reference'
                 )
               ORDER BY id LIMIT 32""", (group, group)
        ):
            related.setdefault(peer["id"], "One report directly cites the other source record")
            citations.setdefault(peer["id"], ("direct citation URL", peer["url"], base.sources[0]))
        related.pop(group, None)
        links = []
        for identifier, basis in list(related.items())[:32]:
            field, value, ref = citations.get(identifier, ("source cross-reference", identifier, base.sources[0]))
            proof = [LinkEvidence(source=ref, field=field, value=value[:400])]
            match = db.execute(
                """SELECT event_payload FROM observations WHERE COALESCE(canonical_id, id) = ?
                   AND normalized_version = raw_version ORDER BY (id <> ?), id LIMIT 1""",
                (identifier, identifier),
            ).fetchone()
            if match:
                counterpart = IntelligenceEvent.model_validate_json(match["event_payload"])
                proof.append(LinkEvidence(source=counterpart.sources[0], field=field, value=value[:400]))
            links.append(Relationship(event_id=identifier, basis=basis, evidence=proof))
        entities: dict[tuple[str, str], EntityLink] = {}
        for item in reports:
            candidates = list(item.entities)
            country_values = [(code, "country", "country code", "covers") for code in item.countries]
            organizations = [(name, "agency" if item.sources[0].source_id == "federal-register" else "organization",
                              "source organization", "names") for name in item.organizations]
            for label, kind, field, role in [*country_values, *organizations]:
                authority_key = label if kind == "country" else f"{item.sources[0].source_id}:{label}"
                candidates.append(EntityLink(
                    id=entity_id(kind, authority_key), kind=kind, label=label, role=role,
                    evidence=[LinkEvidence(source=item.sources[0], field=field, value=label[:400])],
                ))
            for candidate in candidates:
                key = (candidate.id, candidate.role)
                if key in entities:
                    existing = entities[key]
                    proof = list(existing.evidence)
                    proof.extend(item for item in candidate.evidence if item not in proof)
                    entities[key] = existing.model_copy(update={"evidence": proof[:12]})
                else:
                    entities[key] = candidate
        analyzed = next((event for event in reports if event.analysis), base)
        event = IntelligenceEvent.model_validate({
            **base.model_dump(), "id": group, "sources": list(sources.values())[:24],
            "location": next((event.location for event in reports
                              if event.location and event.location.latitude is not None), base.location),
            "collected_at": min(event.collected_at for event in reports),
            "significance": min(100, sum(factor.points for factor in factors)), "score_factors": factors,
            "related_event_ids": [link.event_id for link in links], "relationships": links,
            "entities": list(entities.values())[:48],
            "countries": list(dict.fromkeys(code for item in reports for code in item.countries))[:40],
            "organizations": list(dict.fromkeys(name for item in reports for name in item.organizations))[:40],
            "evidence_quality": "shared-primary" if reporters > 1 else base.evidence_quality,
            "analysis": analyzed.analysis, "why_it_matters": analyzed.why_it_matters,
            "analysis_model": analyzed.analysis_model,
            "analysis_source_id": analyzed.sources[0].source_id if analyzed.analysis else None,
        })
        if old and event.model_copy(update={"updated_at": old.updated_at}) == old:
            return
        event.updated_at = max(event.updated_at, _next_revision(old))
        db.execute(
            """INSERT INTO unified_events VALUES (?, 1, ?, ?) ON CONFLICT (id) DO UPDATE SET
                   event_version = unified_events.event_version + 1, event_payload = excluded.event_payload,
                   published_at = excluded.published_at""",
            (group, event.model_dump_json(), timestamp(event.published_at)),
        )

    @staticmethod
    def _save_dockets(db: sqlite3.Connection, event_id: str, docket_keys: tuple[str, ...]) -> None:
        previous = {
            row[0] for row in db.execute("SELECT docket_key FROM observation_dockets WHERE event_id = ?", (event_id,))
        }
        current = set(docket_keys)
        if not previous and not current:
            return
        db.execute("INSERT OR IGNORE INTO relationship_queue VALUES (?)", (event_id,))
        for key in previous ^ current:
            db.execute(
                "INSERT OR IGNORE INTO relationship_queue SELECT event_id FROM observation_dockets WHERE docket_key = ?",
                (key,),
            )
        if previous != current:
            db.execute("DELETE FROM observation_dockets WHERE event_id = ?", (event_id,))
            db.executemany("INSERT INTO observation_dockets VALUES (?, ?)", [(event_id, key) for key in docket_keys])

    def normalize(self, limit: int = 250) -> int:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            batch = db.execute(
                "SELECT * FROM observations WHERE normalized_version < raw_version ORDER BY published_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            for row in batch:
                observation = Observation.model_validate_json(row["raw_payload"])
                previous = IntelligenceEvent.model_validate_json(row["event_payload"]) if row["event_payload"] else None
                digest = evidence_digest(observation)
                unchanged = previous is not None and row["analysis_evidence"] == digest
                collected_at = datetime.fromisoformat(row["collected_at"])
                event = IntelligenceEvent.model_validate({
                    **observation.draft.model_dump(),
                    "collected_at": collected_at,
                    "updated_at": max(_next_revision(previous), collected_at),
                    "analysis": previous.analysis if unchanged else None,
                    "analysis_model": previous.analysis_model if unchanged else None,
                    "why_it_matters": previous.why_it_matters if unchanged else None,
                })
                db.execute(
                    """
                    UPDATE observations SET event_payload = ?, event_version = event_version + 1,
                        normalized_version = raw_version, analysis_model = ?, analysis_evidence = ?,
                        attempt_model = CASE WHEN ? THEN attempt_model ELSE NULL END,
                        attempts = CASE WHEN ? THEN attempts ELSE 0 END,
                        analysis_retry_at = CASE WHEN ? THEN analysis_retry_at ELSE NULL END
                    WHERE id = ?
                    """,
                    (event.model_dump_json(), event.analysis_model, digest, unchanged, unchanged, unchanged, row["id"]),
                )
            return len(batch)

    def link_dockets(self, limit: int = 250) -> tuple[int, int]:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            batch = db.execute(
                """
                SELECT o.id, o.event_payload FROM relationship_queue q
                JOIN observations o ON o.id = q.event_id
                WHERE o.raw_version = o.normalized_version
                ORDER BY o.id LIMIT ?
                """,
                (limit,),
            ).fetchall()
            changed = 0
            for row in batch:
                related = [peer[0] for peer in db.execute(
                    """
                    SELECT DISTINCT peer.id
                    FROM observation_dockets own
                    JOIN observation_dockets matching ON matching.docket_key = own.docket_key
                    JOIN observations peer ON peer.id = matching.event_id
                    WHERE own.event_id = ? AND peer.id <> own.event_id
                    ORDER BY peer.published_at DESC, peer.id LIMIT 32
                    """,
                    (row["id"],),
                )]
                event = IntelligenceEvent.model_validate_json(row["event_payload"])
                if related != event.related_event_ids:
                    linked = event.model_copy(update={"related_event_ids": related, "updated_at": _next_revision(event)})
                    db.execute(
                        "UPDATE observations SET event_payload = ?, event_version = event_version + 1 WHERE id = ?",
                        (linked.model_dump_json(), row["id"]),
                    )
                    changed += 1
                db.execute("DELETE FROM relationship_queue WHERE event_id = ?", (row["id"],))
            return len(batch), changed

    def analysis_batch(self, model: str, limit: int) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """
                SELECT * FROM observations WHERE normalized_version = raw_version
                    AND COALESCE(analysis_model, '') <> ?
                    AND (COALESCE(attempt_model, '') <> ?
                         OR (attempts < 3 AND COALESCE(analysis_retry_at, '') <= ?))
                ORDER BY significance DESC, published_at DESC, id
                LIMIT ?
                """,
                (model, model, timestamp(datetime.now(UTC)), limit),
            ).fetchall()

    def analysis_failure(self, row: sqlite3.Row, model: str) -> None:
        count = row["attempts"] + 1 if row["attempt_model"] == model else 1
        retry_at = timestamp(datetime.now(UTC) + timedelta(minutes=15 * (2 ** (count - 1))))
        with self.connection() as db:
            db.execute(
                """
                UPDATE observations SET attempt_model = ?, attempts = ?, analysis_retry_at = ?
                 WHERE id = ? AND raw_version = ? AND event_version = ?
                """,
                (model, count, retry_at, row["id"], row["raw_version"], row["event_version"]),
            )

    def apply_analysis(self, row: sqlite3.Row, model: str, relevance: str, analysis: str) -> bool:
        previous = IntelligenceEvent.model_validate_json(row["event_payload"])
        event = IntelligenceEvent.model_validate({
            **previous.model_dump(),
            "analysis": analysis,
            "why_it_matters": relevance,
            "analysis_model": model,
            "updated_at": _next_revision(previous),
        })
        with self.connection() as db:
            return bool(db.execute(
                """
                UPDATE observations SET event_payload = ?, event_version = event_version + 1,
                    analysis_model = ?, attempts = 0, attempt_model = NULL, analysis_retry_at = NULL
                 WHERE id = ? AND raw_version = ? AND event_version = ?
                """,
                (event.model_dump_json(), model, row["id"], row["raw_version"], row["event_version"]),
            ).rowcount)

    def pending_publication(self, target: str, limit: int = 200) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """
                SELECT o.id, o.event_payload, o.event_version FROM unified_events o
                LEFT JOIN unified_receipts r ON r.event_id = o.id AND r.target = ?
                WHERE o.event_version > COALESCE(r.event_version, 0)
                ORDER BY o.published_at DESC, o.id LIMIT ?
                """,
                (target, limit),
            ).fetchall()

    def ack_publication(self, target: str, batch: list[sqlite3.Row]) -> None:
        with self.connection() as db:
            db.executemany(
                """
                INSERT INTO unified_receipts (target, event_id, event_version) VALUES (?, ?, ?)
                ON CONFLICT (target, event_id) DO UPDATE SET
                    event_version = max(unified_receipts.event_version, excluded.event_version)
                """,
                [(target, row["id"], row["event_version"]) for row in batch],
            )

    def pending_checkpoints(self, target: str) -> list[SourceStatus]:
        with self.connection() as db:
            pending = db.execute(
                """
                SELECT s.source_id, s.name, s.last_success_at FROM source_state s
                LEFT JOIN checkpoint_receipts c ON c.source_id = s.source_id AND c.target = :target
                WHERE s.last_success_at > COALESCE(c.last_success_at, '') AND NOT EXISTS (
                    SELECT 1 FROM observations o
                    LEFT JOIN unified_events u ON u.id = COALESCE(o.canonical_id, o.id)
                    LEFT JOIN unified_receipts r ON r.event_id = u.id AND r.target = :target
                    WHERE o.source_id = s.source_id AND (
                        o.raw_version > o.normalized_version OR u.id IS NULL OR
                        u.event_version > COALESCE(r.event_version, 0) OR EXISTS (
                            SELECT 1 FROM dirty_events d WHERE d.id = u.id
                        )
                    )
                )
                ORDER BY s.source_id
                """,
                {"target": target},
            ).fetchall()
            return [SourceStatus.model_validate(dict(row)) for row in pending]

    def ack_checkpoints(self, target: str, checkpoints: list[SourceStatus]) -> None:
        with self.connection() as db:
            db.executemany(
                """
                INSERT INTO checkpoint_receipts (target, source_id, last_success_at) VALUES (?, ?, ?)
                ON CONFLICT (target, source_id) DO UPDATE SET
                    last_success_at = max(checkpoint_receipts.last_success_at, excluded.last_success_at)
                """,
                [(target, source.source_id, timestamp(source.last_success_at)) for source in checkpoints],
            )

    def destination_status(self, target: str) -> dict:
        with self.connection() as db:
            row = db.execute(
                """
                SELECT count(*) AS pending_events,
                       min(json_extract(o.event_payload, '$.updated_at')) AS oldest_pending_at
                FROM unified_events o
                LEFT JOIN unified_receipts r ON r.event_id = o.id AND r.target = ?
                WHERE o.event_version > COALESCE(r.event_version, 0)
                """,
                (target,),
            ).fetchone()
        pending_checkpoints = len(self.pending_checkpoints(target))
        oldest = row["oldest_pending_at"]
        lag_seconds = None
        if oldest:
            lag_seconds = round(max(0.0, (datetime.now(UTC) - datetime.fromisoformat(oldest)).total_seconds()), 1)
        return {
            "pending_events": row["pending_events"],
            "pending_checkpoints": pending_checkpoints,
            "oldest_pending_at": oldest,
            "publish_lag_seconds": lag_seconds,
        }

    def status(self) -> dict:
        with self.connection() as db:
            sources = [dict(row) for row in db.execute("SELECT * FROM source_state ORDER BY source_id")]
            archives = [dict(row) for row in db.execute("SELECT * FROM archive_state ORDER BY end_at DESC LIMIT 100")]
            totals = db.execute(
                """
                SELECT count(*) AS observations,
                       count(CASE WHEN raw_version > normalized_version THEN 1 END) AS pending_normalization,
                       count(CASE WHEN analysis_model IS NOT NULL THEN 1 END) AS enriched,
                       (SELECT count(*) FROM unified_events
                        WHERE json_extract(event_payload, '$.superseded_by') IS NULL) AS unified_events
                FROM observations
                """
            ).fetchone()
        return {"sources": sources, "archives": archives, **dict(totals)}
