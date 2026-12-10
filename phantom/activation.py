"""Single-worker activation, local Ollama lifecycle, and loopback status UI."""

import json
import logging
import os
import shutil
import socket
import subprocess
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import LOOPBACK, ROOT, Settings
from .engine.http import JsonClient
from .engine.ollama import Ollama

log = logging.getLogger(__name__)


class WorkerAlreadyRunning(RuntimeError):
    """Another process has locked the local engine queue."""


@contextmanager
def worker_lock(queue_path: Path) -> Iterator[None]:
    lock_path = queue_path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise WorkerAlreadyRunning("The intake queue is already in use by another worker.") from None
        yield


def ollama_health(settings: Settings) -> dict:
    client = JsonClient(threading.Event(), local_only=True)
    service = Ollama(client, settings.ollama_url, settings.ollama_model)
    return {"model": settings.ollama_model, "state": service.check()}


def preview_app(settings: Settings):
    from .web import create_app

    return create_app(
        database_url=settings.preview_database_url,
        assets=ROOT / "frontend" / "dist",
        freshness_hours=settings.freshness_hours,
        expected_sources=settings.source_ids,
    )


@contextmanager
def preview_server(settings: Settings) -> Iterator[None]:
    import uvicorn

    with socket.socket() as listener:
        listener.bind((LOOPBACK, settings.preview_port))
        listener.listen()
        config = uvicorn.Config(preview_app(settings), host=LOOPBACK, port=settings.preview_port,
                                access_log=False, timeout_graceful_shutdown=5)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, name="phantom-preview")
        thread.start()
        try:
            yield
        finally:
            server.should_exit = True
            thread.join()


@contextmanager
def ollama_service(settings: Settings, stop: threading.Event) -> Iterator[None]:
    if stop.is_set() or not settings.ollama_autostart or ollama_health(settings)["state"] != "unavailable":
        yield
        return

    executable = shutil.which("ollama")
    if not executable:
        log.warning("ollama_executable_unavailable")
        yield
        return

    with (settings.data_dir / "ollama.log").open("ab") as output:
        try:
            process = subprocess.Popen(
                [executable, "serve"],
                stdout=output,
                stderr=subprocess.STDOUT,
                env={**os.environ, "OLLAMA_HOST": settings.ollama_url},
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError:
            log.warning("ollama_service_start_failed")
            yield
            return

        try:
            for _ in range(12):
                if process.poll() is not None or stop.is_set() or ollama_health(settings)["state"] != "unavailable":
                    break
                if stop.wait(1):
                    break
            yield
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


STATUS_PAGE = b"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Phantom Strike | Engine status</title>
<style>
body{background:#111315;color:#e9ebed;font:16px system-ui,sans-serif;max-width:920px;margin:48px auto;padding:0 24px}
h1{font-weight:600;letter-spacing:-.035em;margin:0 0 8px}p{color:#a9b2bc;margin:0 0 18px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:16px}
.card{background:#171a1e;border:1px solid #2e333a;border-radius:6px;padding:12px 14px}
.card span{display:block;color:#9aa3ae;font-size:12px;text-transform:uppercase;letter-spacing:.06em;margin-bottom:4px}
.card strong{font:600 18px/1.2 ui-monospace,monospace}
pre{background:#191c20;padding:18px;border:1px solid #353a40;border-radius:6px;overflow:auto;tab-size:2;min-height:10rem;font:13px/1.55 ui-monospace,monospace}
</style></head><body><h1>Phantom Strike engine status</h1><p id="state" role="status">Connecting to the local worker</p>
<div class="cards" id="cards" hidden></div>
<pre id="snapshot" tabindex="0"></pre><script src="/status.js" defer></script></body></html>"""

STATUS_SCRIPT = b"""const state = document.getElementById('state');
const cards = document.getElementById('cards');
const snapshot = document.getElementById('snapshot');
function addCard(label, value) {
  const el = document.createElement('div');
  el.className = 'card';
  const name = document.createElement('span');
  name.textContent = label;
  const strong = document.createElement('strong');
  strong.textContent = String(value);
  el.append(name, strong);
  return el;
}
async function refresh() {
  try {
    const response = await fetch('/api/status', {cache: 'no-store'});
    if (!response.ok) throw new Error('Status unavailable');
    const payload = await response.json();
    state.textContent = `Worker phase: ${payload.phase}`;
    const q = payload.queue || {};
    const ops = payload.operations || {};
    const pending = Object.values(ops.destinations || {}).reduce((acc, d) => acc + (d.pending_events || 0), 0);
    cards.replaceChildren(
      addCard('Observations', q.observations ?? 0),
      addCard('Unified events', q.unified_events ?? 0),
      addCard('Enriched', q.enriched ?? 0),
      addCard('Pending publish', pending),
      addCard('Alerts', (ops.alerts || []).length),
    );
    cards.hidden = false;
    snapshot.textContent = JSON.stringify(payload, null, 2);
  } catch {
    state.textContent = 'Local worker is unreachable. The last status is shown below.';
  }
  setTimeout(refresh, 4000);
}
refresh();"""


@contextmanager
def status_server(port: int, snapshot: Callable[[], dict]) -> Iterator[None]:
    class StatusHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("Host") not in {f"{LOOPBACK}:{port}", f"localhost:{port}"}:
                self.send_error(403)
                return
            if self.path == "/":
                body, content_type = STATUS_PAGE, "text/html; charset=utf-8"
            elif self.path == "/status.js":
                body, content_type = STATUS_SCRIPT, "text/javascript; charset=utf-8"
            elif self.path == "/api/status":
                body = json.dumps(snapshot(), default=str).encode("utf-8")
                content_type = "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    with ThreadingHTTPServer((LOOPBACK, port), StatusHandler) as server:
        thread = threading.Thread(target=server.serve_forever, name="phantom-status", daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
