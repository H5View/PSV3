"""Run independent collection, processing, and outbound publication stages."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic

from phantom.models import IntelligenceEvent
from phantom.publishing import open_store

from .correlation import Scoring
from .http import FetchError, JsonClient
from .ollama import IntelligenceModel, InvalidAnalysis, Ollama
from .catalog import SOURCES, supports_archive
from .queue import Queue, timestamp
from .sources import Adapter, Observation

log = logging.getLogger(__name__)


def _target_id(name: str, dsn: str) -> str:
    if dsn.startswith("sqlite:///"):
        path = Path(dsn.removeprefix("sqlite:///")).resolve()
        destination = os.path.normcase(str(path))
    else:
        from psycopg.conninfo import conninfo_to_dict

        connection = conninfo_to_dict(dsn)
        address = connection.get("hostaddr", "")
        host = connection.get("host", "")
        port = connection.get("port", "5432")
        database = connection.get("dbname", "")
        destination = f"postgresql:{host}:{port}:{address}:{database}"
    return f"{name}:{sha256(destination.encode('utf-8')).hexdigest()}"


class Engine:
    def __init__(
        self,
        *,
        queue_path: Path,
        publish_dsn: str,
        cloud_dsn: str | None = None,
        ollama_url: str = "http://127.0.0.1:11434",
        ollama_model: str | None = None,
        backfill_days: int = 7,
        sources: Sequence[Adapter] | None = None,
        stop: Event | None = None,
        scoring: Scoring | None = None,
        model: IntelligenceModel | None = None,
        collection_windows: int = 7,
        ai_budget_seconds: int = 0,
        ollama_threads: int | None = None,
        ollama_keep_alive: int = 300,
    ):
        if backfill_days < 1:
            raise ValueError("Initial backfill must be at least one day")
        self.queue = Queue(queue_path)
        self.stop = Event() if stop is None else stop
        self.sources = SOURCES if sources is None else tuple(sources)
        if len({source.id for source in self.sources}) != len(self.sources):
            raise ValueError("Source IDs must be unique")
        self.source_client = JsonClient(self.stop, cache_path=queue_path.with_suffix(".http.sqlite3"))
        self.ollama = model if model is not None else Ollama(
            JsonClient(self.stop, local_only=True), ollama_url, ollama_model,
            threads=ollama_threads, keep_alive=ollama_keep_alive,
        )
        self.ollama_model = self.ollama.model
        self.scoring = scoring or Scoring()
        self.collection_windows = collection_windows
        self.ai_budget_seconds = ai_budget_seconds
        self.backfill = timedelta(days=backfill_days)
        self.destinations = {"local": publish_dsn}
        if cloud_dsn:
            self.destinations["cloud"] = cloud_dsn
        self.destination_state: dict[str, dict] = {}

    def collect(self, source_ids: set[str] | None = None, *, force: bool = False) -> dict:
        """Cover up to seven one-day windows per source and durably record each completed window."""
        horizon = datetime.fromtimestamp(int(datetime.now(UTC).timestamp()), UTC)
        results = {}
        for source in self.sources:
            if self.stop.is_set():
                break
            if source_ids is not None and source.id not in source_ids:
                continue
            initial = horizon - max(self.backfill, getattr(source, "seed_backfill", self.backfill))
            state = self.queue.start_source(source.id, source.name, initial)
            interval = getattr(source, "interval", timedelta(0))
            last = state["last_success_at"]
            if not force and last and state["last_error"] is None:
                checked = datetime.fromisoformat(last)
                if timedelta(0) < horizon - checked < interval and state["cursor_at"] <= timestamp(checked):
                    results[source.id] = {"state": "scheduled", "changed": 0,
                                          "next_at": timestamp(checked + interval)}
                    continue
            results[source.id] = self._collect_source(source, state, horizon)
        return results

    def _collect_source(self, source: Adapter, state, horizon: datetime) -> dict:
        cursor = datetime.fromisoformat(state["cursor_at"])
        retry_at = state["retry_at"]
        if retry_at and datetime.fromisoformat(retry_at) > horizon:
            return {"state": "rate-limited", "retry_at": retry_at, "changed": 0}
        if cursor > horizon:
            return {"state": "waiting-for-clock", "cursor_at": timestamp(cursor), "changed": 0}
        changed = 0
        for window in range(self.collection_windows):
            snapshot = getattr(source, "latest_snapshot", False)
            step = getattr(source, "window", timedelta(days=1))
            end = horizon if snapshot else min(cursor + step, horizon)
            start = cursor - source.overlap if window == 0 and state["last_success_at"] else cursor
            try:
                observations = source.fetch(self.source_client, start, end)
            except InterruptedError:
                return {"state": "stopped", "changed": changed}
            except (FetchError, ValueError, TypeError, KeyError, OverflowError, OSError) as exc:
                message = str(exc) if isinstance(exc, FetchError) else f"Invalid source data ({type(exc).__name__})"
                retry = exc.retry_at if isinstance(exc, FetchError) else None
                self.queue.failure(source.id, cursor, message, retry)
                log.warning("Collection failed for %s: %s", source.id, message)
                return {"state": "failed", "error": message, "changed": changed}
            collected_at = datetime.now(UTC) if end == horizon else None
            committed = self.queue.commit_window(source.id, cursor, end, observations, collected_at)
            if committed is None:
                return {"state": "concurrent-progress", "changed": changed}
            changed += committed
            cursor = end
            if end == horizon:
                log.info("Collection completed for %s (%s observations changed)", source.id, changed)
                return {"state": "complete", "changed": changed, "cursor_at": timestamp(cursor)}
            if self.stop.is_set():
                return {"state": "stopped", "changed": changed}
        return {"state": "catching-up", "changed": changed, "cursor_at": timestamp(cursor)}

    def backfill_source(self, identifier: str, start: datetime, end: datetime, max_windows: int) -> dict:
        source = next((adapter for adapter in self.sources if adapter.id == identifier), None)
        if source is None or not supports_archive(source):
            raise ValueError(f"Archive collection is unavailable for {identifier}")
        if start >= end or end > datetime.now(UTC):
            raise ValueError("Backfill requires an ordered historical range")
        self.queue.start_source(source.id, source.name, datetime.now(UTC) - self.backfill)
        job = self.queue.start_archive(source.id, start, end)
        now = datetime.now(UTC)
        if job["retry_at"] and datetime.fromisoformat(job["retry_at"]) > now:
            return {"state": "rate-limited", "retry_at": job["retry_at"], "changed": 0}
        cursor = datetime.fromisoformat(job["cursor_at"])
        step = getattr(source, "window", timedelta(days=1))
        fetch = getattr(source, "fetch_archive", source.fetch)
        changed = 0
        for _ in range(max_windows):
            if cursor >= end or self.stop.is_set():
                break
            next_cursor = min(cursor + step, end)
            try:
                records = [record for record in fetch(self.source_client, cursor, next_cursor)
                           if start <= record.draft.published_at < end]
            except InterruptedError:
                break
            except (FetchError, ValueError, TypeError, KeyError, OverflowError, OSError) as error:
                safe = str(error) if isinstance(error, FetchError) else f"Invalid source data ({type(error).__name__})"
                self.queue.archive_failure(job, cursor, safe, getattr(error, "retry_at", None))
                return {"state": "failed", "cursor_at": timestamp(cursor), "changed": changed, "error": safe}
            applied = self.queue.commit_archive(job, cursor, next_cursor, records)
            if applied is None:
                return {"state": "concurrent-progress", "cursor_at": timestamp(cursor), "changed": changed}
            changed += applied
            cursor = next_cursor
        state = "complete" if cursor >= end else ("stopped" if self.stop.is_set() else "catching-up")
        return {"state": state, "cursor_at": timestamp(cursor), "changed": changed}

    def process(self, limit: int = 20) -> dict:
        """Build source-backed events first, then enrich the most significant queued observations."""
        return {**self.normalize(), **self.enrich(limit)}

    def normalize(self) -> dict:
        """Process source facts and documented links without requiring Ollama."""
        normalized = 0
        while not self.stop.is_set():
            batch_count = self.queue.normalize()
            normalized += batch_count
            if batch_count == 0:
                break
        linked = 0
        while not self.stop.is_set():
            evaluated, updated = self.queue.link_dockets()
            linked += updated
            if evaluated == 0:
                break
        self._project()
        return {"normalized": normalized, "linked": linked}

    def _project(self) -> None:
        self.queue.set_scoring(self.scoring)
        while not self.stop.is_set() and self.queue.project(self.scoring):
            pass

    def enrich(self, limit: int = 20) -> dict:
        """Prioritize queued observations by significance for local inference."""
        if limit < 0:
            raise ValueError("Analysis limit must not be negative")
        enriched = 0
        rejected = 0
        started = monotonic()
        tokens = 0
        eval_ns = 0
        state = "stopped" if self.stop.is_set() else self.ollama.check()
        if state == "ready" and limit:
            for row in self.queue.analysis_batch(self.ollama_model, limit):
                if self.stop.is_set():
                    state = "stopped"
                    break
                if self.ai_budget_seconds and monotonic() - started >= self.ai_budget_seconds:
                    state = "budget-reached"
                    break
                observation = Observation.model_validate_json(row["raw_payload"])
                try:
                    relevance, analysis = self.ollama.analyze(observation)
                except InterruptedError:
                    state = "stopped"
                    break
                except FetchError as exc:
                    log.warning("Local model unavailable during analysis: %s", exc)
                    state = "unavailable"
                    break
                except InvalidAnalysis as exc:
                    self.queue.analysis_failure(row, self.ollama_model)
                    log.warning("Rejected local model output for %s: %s", row["id"], exc)
                    rejected += 1
                    continue
                enriched += self.queue.apply_analysis(row, self.ollama_model, relevance, analysis)
                if isinstance(self.ollama, Ollama):
                    tokens += self.ollama.last_metrics.get("eval_count", 0)
                    eval_ns += self.ollama.last_metrics.get("eval_duration", 0)
        if enriched:
            self._project()
        return {"enriched": enriched, "rejected": rejected, "ollama": state,
                "eval_tokens": tokens, "eval_tokens_per_second": round(tokens * 1e9 / eval_ns, 2) if eval_ns else None}

    def publish(self) -> dict:
        """Flush pending event revisions independently to each configured publishing database."""
        self._project()
        published = {}
        for name, dsn in self.destinations.items():
            if self.stop.is_set():
                break
            published[name] = self._publish_target(name, dsn)
        return published

    def _publish_target(self, name: str, dsn: str) -> dict:
        events_sent = 0
        checkpoints_sent = 0
        try:
            store = open_store(dsn, writable=True)
            identity = _target_id(name, dsn)
            while not self.stop.is_set():
                batch = self.queue.pending_publication(identity)
                if not batch:
                    break
                events = [IntelligenceEvent.model_validate_json(row["event_payload"]) for row in batch]
                store.publish(events, [])
                self.queue.ack_publication(identity, batch)
                events_sent += len(events)
            if not self.stop.is_set():
                checkpoints = self.queue.pending_checkpoints(identity)
                if checkpoints:
                    store.publish([], checkpoints)
                    self.queue.ack_checkpoints(identity, checkpoints)
                    checkpoints_sent = len(checkpoints)
        except Exception as exc:
            error = type(exc).__name__
            log.warning("Publishing failed for %s (%s)", name, error)
            result = {"state": "failed", "error": error, "events": events_sent, "checkpoints": checkpoints_sent}
            self.destination_state[name] = {**result, "checked_at": timestamp(datetime.now(UTC))}
            return result
        state = "stopped" if self.stop.is_set() else "complete"
        result = {"state": state, "events": events_sent, "checkpoints": checkpoints_sent}
        self.destination_state[name] = {**result, "checked_at": timestamp(datetime.now(UTC))}
        return result

    def cycle(self, limit: int = 20) -> dict:
        collection = self.collect()
        normalized = self.normalize()
        baseline = self.publish()
        enriched = self.enrich(limit)
        return {
            "collection": collection,
            "processing": {**normalized, **enriched},
            "baseline_publication": baseline,
            "publication": self.publish() if enriched["enriched"] else {},
        }

    def ollama_available(self) -> bool:
        return not self.stop.is_set() and self.ollama.check() == "ready"

    def status(self) -> dict:
        queue_status = self.queue.status()
        return {
            **queue_status,
            "ollama": "stopped" if self.stop.is_set() else self.ollama.check(),
            "publishing_targets": list(self.destinations),
            "operations": self.metrics(queue_status),
        }

    def metrics(self, queue_status: dict | None = None) -> dict:
        files = {path.name: path.stat().st_size for path in self.queue.path.parent.glob("*.sqlite3*")
                 if path.is_file()}
        destinations = {
            name: {**self.queue.destination_status(_target_id(name, dsn)), **self.destination_state.get(name, {})}
            for name, dsn in self.destinations.items()
        }
        snapshot = queue_status if queue_status is not None else self.queue.status()
        alerts = []
        for source in snapshot["sources"]:
            if source["last_error"]:
                alerts.append({"kind": "source", "source_id": source["source_id"],
                               "error": source["last_error"], "retry_at": source["retry_at"]})
        for archive in snapshot["archives"]:
            if archive["last_error"]:
                alerts.append({"kind": "archive", "source_id": archive["source_id"],
                               "start_at": archive["start_at"], "end_at": archive["end_at"],
                               "error": archive["last_error"], "retry_at": archive["retry_at"]})
        for name, info in destinations.items():
            if info.get("state") == "failed":
                alerts.append({"kind": "destination", "target": name, "error": info.get("error"),
                               "pending_events": info["pending_events"]})
        return {
            "http_since_start": dict(self.source_client.stats),
            "sqlite_bytes": files,
            "destinations": destinations,
            "alerts": alerts,
        }
