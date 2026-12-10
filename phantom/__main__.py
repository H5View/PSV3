"""Command line for collection, enrichment, publishing, and local activation."""

import argparse
import json
import logging
import signal
import sys
import threading
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import monotonic

from .activation import (
    WorkerAlreadyRunning, ollama_health, ollama_service, preview_app, preview_server, status_server, worker_lock,
)
from .config import LOOPBACK, ROOT, ConfigurationError, Settings, load_settings
from .engine import Engine
from .engine.catalog import SOURCE_NAMES, active_sources, supports_archive
from .publishing import migrate

log = logging.getLogger("phantom")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "component": record.name,
            "message": record.getMessage(),
        }
        for key in ("phase", "error_type", "result", "url"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload, default=str)


def configure_logging(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    output = logging.StreamHandler()
    history = RotatingFileHandler(data_dir / "engine.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    for handler in (output, history):
        handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[output, history])


def command_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m phantom", description="Phantom Strike V3")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="check configuration and local Ollama")
    migration = commands.add_parser("migrate", help="initialize or migrate the publication database")
    migration.add_argument("--cloud", action="store_true", help="use PS_MIGRATION_DATABASE_URL")
    commands.add_parser("status", help="show durable queue state and Ollama availability")
    collector = commands.add_parser("collect", help="collect and checkpoint public source data")
    collector.add_argument("--source", action="append", help="collect a specific source, repeatable")
    collector.add_argument("--force", action="store_true", help="collect ahead of source schedule")
    commands.add_parser("sources", help="list active sources and their historical support")
    archive = commands.add_parser("backfill", help="resume a date-bounded historical collection")
    archive.add_argument("--source", required=True, action="append", help="source ID, repeatable")
    archive.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    archive.add_argument("--through", dest="end", type=date.fromisoformat, required=True)
    archive.add_argument("--max-windows", type=int, choices=range(1, 366), default=30)
    commands.add_parser("process", help="normalize and enrich queued records")
    commands.add_parser("publish", help="publish queued changes to configured destinations")
    worker = commands.add_parser("run", help="start the scheduled engine and status page")
    worker.add_argument("--once", action="store_true", help="run a single cycle and exit")
    commands.add_parser("web", help="serve the local public dashboard preview")
    benchmark = commands.add_parser("benchmark", help="evaluate local models against public reports")
    benchmark.add_argument("--models", nargs="+", help="Ollama tags to evaluate")
    benchmark.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    benchmark.add_argument("--output", type=Path, help="write full case results as JSON")
    return parser


def stage_failed(phase: str, result: dict) -> bool:
    if "error_type" in result:
        return True
    if phase in {"process", "enrich"}:
        return result.get("ollama") in {"unavailable", "model-missing"}
    return phase in {"collect", "publish", "publish_enriched"} and any(
        item.get("state") in {"failed", "rate-limited"} for item in result.values()
    )


def run_engine(engine: Engine, settings: Settings, stop: threading.Event, once: bool) -> int:
    state = {
        "phase": "starting",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "cloud_sync_configured": settings.cloud_url is not None,
        "last_cycle": {},
    }
    phases = [
        ("collect", engine.collect),
        ("normalize", engine.normalize),
        ("publish", engine.publish),
    ]
    if settings.ollama_model:
        phases.extend([
            ("enrich", lambda: engine.enrich(limit=settings.process_batch) if settings.ai_allowed() else
             {"ollama": "scheduled", "enriched": 0, "rejected": 0}),
            ("publish_enriched", engine.publish),
        ])
    try:
        with preview_server(settings), status_server(settings.status_port, state.copy):
            log.info("status_interface_started", extra={"url": f"http://{LOOPBACK}:{settings.status_port}/"})
            log.info("dashboard_started", extra={"url": f"http://{LOOPBACK}:{settings.preview_port}/"})
            with ollama_service(settings, stop):
                state["ollama"] = ollama_health(settings)
                if settings.ollama_model and state["ollama"]["state"] != "ready":
                    log.warning("Ollama enrichment is waiting for the configured model")
                while not stop.is_set():
                    cycle: dict[str, dict] = {}
                    timings = {}
                    for phase, action in phases:
                        if stop.is_set():
                            break
                        state["phase"] = phase
                        started = monotonic()
                        try:
                            cycle[phase] = action()
                            level = logging.WARNING if stage_failed(phase, cycle[phase]) else logging.INFO
                            log.log(level, "stage_finished", extra={"phase": phase, "result": cycle[phase]})
                        except Exception as error:
                            cycle[phase] = {"error_type": type(error).__name__}
                            log.error("stage_failed", extra={"phase": phase, "error_type": type(error).__name__})
                        timings[phase] = round(monotonic() - started, 3)
                    queue_snapshot = engine.queue.status()
                    state.update(
                        phase="waiting",
                        last_cycle=cycle,
                        stage_seconds=timings,
                        queue=queue_snapshot,
                        operations=engine.metrics(queue_snapshot),
                        last_cycle_at=datetime.now(timezone.utc).isoformat(),
                        ollama=ollama_health(settings),
                    )
                    if once:
                        show(state)
                        return int(any(stage_failed(phase, result) for phase, result in cycle.items()))
                    catching_up = any(source.get("state") == "catching-up"
                                      for source in cycle.get("collect", {}).values() if isinstance(source, dict))
                    deadline = monotonic() + (30 if catching_up else settings.poll_minutes * 60)
                    while not stop.is_set() and (remaining := deadline - monotonic()) > 0:
                        # Short waits let Windows dispatch console signals to the main thread promptly.
                        stop.wait(min(1, remaining))
    finally:
        log.info("worker_stopped")
    return 0


def show(payload: dict) -> None:
    print(json.dumps(payload, indent=2, default=str))


def main() -> int:
    args = command_parser().parse_args()
    try:
        settings = load_settings()
        registry = {source.id: source for source in active_sources(settings.sec_contact) if source.id in settings.source_ids}
        if args.command == "sources":
            show([{"id": source_id, "name": name, "enabled": source_id in registry,
                   "archive": source_id in registry and supports_archive(registry[source_id])}
                  for source_id, name in SOURCE_NAMES.items()])
            return 0
        if args.command == "doctor":
            show({
                "python": sys.version.split()[0],
                "ollama": ollama_health(settings),
                "cloud_sync_configured": settings.cloud_url is not None,
                "dashboard_built": (ROOT / "frontend" / "dist" / "index.html").is_file(),
                "active_sources": len(registry),
            })
            return 0

        if args.command == "migrate":
            dsn = settings.migration_url if args.cloud else settings.preview_database_url
            if dsn is None:
                raise ConfigurationError("Set PS_MIGRATION_DATABASE_URL to run the cloud migration.")
            migrate(dsn)
            print("Publication schema is ready.")
            return 0

        if args.command == "web":
            import uvicorn

            migrate(settings.preview_database_url)
            uvicorn.run(preview_app(settings), host=LOOPBACK, port=settings.preview_port)
            return 0

        configure_logging(settings.data_dir)
        stop = threading.Event()

        def shutdown(_signum: int, _frame: object) -> None:
            stop.set()

        signal.signal(signal.SIGINT, shutdown)
        signal.signal(signal.SIGTERM, shutdown)
        if hasattr(signal, "SIGBREAK"):
            signal.signal(signal.SIGBREAK, shutdown)

        if args.command == "benchmark":
            from .engine.benchmark import DEFAULT_MODELS, run_benchmark

            with worker_lock(settings.queue_path):
                with ollama_service(settings, stop):
                    results = run_benchmark(settings.ollama_url, args.models or DEFAULT_MODELS, stop,
                                            repeats=args.repeats)
            if args.output:
                args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
            show({**results, "results": [{key: value for key, value in item.items() if key != "runs"}
                                         for item in results["results"]]})
            return 130 if stop.is_set() else int(any(item["state"] != "completed" for item in results["results"]))

        with nullcontext() if args.command == "status" else worker_lock(settings.queue_path):
            engine = Engine(
                queue_path=settings.queue_path, publish_dsn=settings.preview_database_url,
                cloud_dsn=settings.cloud_url, ollama_url=settings.ollama_url,
                ollama_model=settings.ollama_model, backfill_days=settings.backfill_days, stop=stop,
                scoring=settings.scoring, sources=tuple(registry.values()),
                collection_windows=settings.collection_windows, ai_budget_seconds=settings.ai_budget_seconds,
                ollama_threads=settings.ollama_threads, ollama_keep_alive=settings.ollama_keep_alive,
            )
            if args.command == "status":
                show({"queue": engine.status(), "ollama": ollama_health(settings)})
                return 0

            if args.command in {"run", "publish", "backfill"}:
                migrate(settings.preview_database_url)
            if args.command == "run":
                if not (ROOT / "frontend" / "dist" / "index.html").is_file():
                    raise ConfigurationError("The dashboard is unbuilt. Run Setup-PhantomStrike.cmd first.")
                return run_engine(engine, settings, stop, args.once)
            requested = set(getattr(args, "source", None) or ())
            if requested - registry.keys():
                raise ConfigurationError("Requested sources must be enabled in PS_SOURCES.")
            if args.command == "backfill":
                unsupported = sorted(name for name in requested if not supports_archive(registry[name]))
                if unsupported:
                    raise ConfigurationError("Historical backfill is unavailable for " + ", ".join(unsupported))
                start = datetime.combine(args.start, time.min, timezone.utc)
                end = datetime.combine(args.end + timedelta(days=1), time.min, timezone.utc)
                if end <= start or end > datetime.now(timezone.utc):
                    raise ConfigurationError("Backfill requires an ordered range of completed UTC dates.")
                completed = {name: engine.backfill_source(name, start, end, args.max_windows) for name in args.source}
                show({"archive": completed, "processing": engine.normalize(), "publication": engine.publish()})
                return int(stage_failed("collect", completed))
            actions = {"collect": lambda: engine.collect(requested or None, force=args.force),
                       "process": lambda: engine.process(limit=settings.process_batch),
                       "publish": engine.publish}
            result = actions[args.command]()
            show(result)
            return int(stage_failed(args.command, result))
    except (ConfigurationError, WorkerAlreadyRunning) as error:
        print(str(error), file=sys.stderr)
    except OSError as error:
        print(f"{args.command} could not open a local file or bind a service port ({error.errno}).", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(f"{args.command} failed ({type(error).__name__}). Check local configuration and logs.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
