"""Bounded HTTP requests for source adapters and local inference."""

from __future__ import annotations

import gzip
import io
import json
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPException
from pathlib import Path
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class FetchError(RuntimeError):
    def __init__(self, message: str, *, retry_at: datetime | None = None):
        super().__init__(message)
        self.retry_at = retry_at


class NoContent(FetchError):
    """The source returned HTTP 204."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _retry_delay(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


class JsonClient:
    def __init__(self, stop: Event, *, local_only: bool = False, cache_path: Path | None = None):
        self.stop = stop
        self.local_only = local_only
        handlers = [NoRedirect()]
        if local_only:
            handlers.append(ProxyHandler({}))
        self.opener = build_opener(*handlers)
        self.next_request: dict[str, float] = {}
        self.cache_path = cache_path
        self.stats: Counter = Counter()
        if cache_path:
            with closing(sqlite3.connect(cache_path)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS responses (
                    url TEXT PRIMARY KEY, payload BLOB NOT NULL, etag TEXT,
                    modified TEXT, checked_at REAL NOT NULL
                )""")

    def _cached(self, url: str) -> tuple | None:
        with closing(sqlite3.connect(self.cache_path)) as db:
            return db.execute(
                "SELECT payload, etag, modified, checked_at FROM responses WHERE url = ?", (url,)
            ).fetchone()

    def _save_cache(self, url: str, payload: bytes, etag: str | None, modified: str | None) -> None:
        if len(payload) > 2_000_000:
            return
        with closing(sqlite3.connect(self.cache_path)) as db, db:
            db.execute("INSERT OR REPLACE INTO responses VALUES (?, ?, ?, ?, ?)",
                       (url, payload, etag, modified, time.time()))
            db.execute("DELETE FROM responses WHERE url IN "
                       "(SELECT url FROM responses ORDER BY checked_at DESC LIMIT -1 OFFSET 64)")

    def request(
        self,
        url: str,
        *,
        data: dict | None = None,
        spacing: float = 0,
        timeout: float = 18,
        attempts: int = 3,
        cache_seconds: int = 0,
        user_agent: str | None = None,
    ) -> dict:
        result = self.json(
            url, data=data, spacing=spacing, timeout=timeout, attempts=attempts,
            cache_seconds=cache_seconds, user_agent=user_agent,
        )
        if not isinstance(result, dict):
            raise FetchError("Expected a JSON object")
        return result

    def json(self, url: str, **options):
        payload = self.request_bytes(url, **options)
        try:
            return json.loads(payload)
        except (UnicodeError, ValueError):
            raise FetchError(f"Malformed JSON response from {urlsplit(url).hostname}") from None

    def request_bytes(
        self, url: str, *, data: dict | None = None, spacing: float = 0,
        timeout: float = 18, attempts: int = 3, cache_seconds: int = 0,
        user_agent: str | None = None,
    ) -> bytes:
        endpoint = urlsplit(url)
        if self.local_only:
            allowed = endpoint.scheme in {"http", "https"} and endpoint.hostname in {"127.0.0.1", "::1", "localhost"}
        else:
            allowed = endpoint.scheme == "https" and endpoint.hostname is not None
        if not allowed or endpoint.username is not None or endpoint.password is not None:
            raise FetchError("Endpoint URL does not meet transport requirements")

        host = endpoint.hostname
        self._wait(0)
        use_cache = self.cache_path is not None and cache_seconds > 0
        body = None if data is None else json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
        cache_key = url if body is None else f"{url}#post:{sha256(body).hexdigest()}"
        cached = self._cached(cache_key) if use_cache else None
        if cached and 0 <= time.time() - cached[3] < cache_seconds:
            self.stats["cache_hits"] += 1
            return cached[0]
        request = Request(url, data=body, headers={
            "Accept": "application/json, application/xml, text/xml",
            "Accept-Encoding": "gzip",
            "Content-Type": "application/json",
            "User-Agent": user_agent or "PhantomStrike/3 public-intelligence collector",
        })
        if cached and body is None:
            for header, value in zip(("If-None-Match", "If-Modified-Since"), cached[1:3]):
                if value:
                    request.add_header(header, value)
        for attempt in range(attempts):
            self._wait(max(0, self.next_request.get(host, 0) - time.monotonic()))
            self.next_request[host] = time.monotonic() + spacing
            retry_after = None
            self.stats["requests"] += 1
            try:
                with self.opener.open(request, timeout=timeout) as response:
                    if response.status == 204:
                        raise NoContent(f"HTTP 204 from {host}")
                    encoding = response.headers.get("Content-Encoding", "").lower()
                    if encoding == "gzip":
                        with gzip.GzipFile(fileobj=response) as decoded:
                            payload = decoded.read(10_000_001)
                    else:
                        payload = response.read(10_000_001)
                        # Some RSS hosts send gzip without Content-Encoding.
                        if payload.startswith(b"\x1f\x8b"):
                            with gzip.GzipFile(fileobj=io.BytesIO(payload)) as decoded:
                                payload = decoded.read(10_000_001)
                    etag, modified = response.headers.get("ETag"), response.headers.get("Last-Modified")
                if len(payload) > 10_000_000:
                    raise FetchError("Response exceeded the collection size limit")
                if use_cache:
                    self._save_cache(cache_key, payload, etag, modified)
                self.stats["decoded_bytes"] += len(payload)
                return payload
            except HTTPError as exc:
                message = f"HTTP {exc.code} from {host}"
                retry_after = _retry_delay(exc.headers.get("Retry-After"))
                exc.close()
                if exc.code == 304 and cached:
                    self._save_cache(cache_key, *cached[:3])
                    self.stats["revalidations"] += 1
                    return cached[0]
                if exc.code not in {408, 425, 429, 500, 502, 503, 504}:
                    raise FetchError(message) from None
                if exc.code == 429 and retry_after is None:
                    retry_after = 60
            except (URLError, OSError, EOFError, HTTPException) as exc:
                message = f"Network error from {host} ({type(exc).__name__})"

            self.stats["retries_or_failures"] += 1
            delay = max(2 ** attempt, retry_after or 0)
            if attempt + 1 == attempts or delay > 10:
                retry_at = None if retry_after is None else datetime.now(UTC) + timedelta(seconds=delay)
                raise FetchError(message, retry_at=retry_at)
            self._wait(delay)
        raise AssertionError("A request requires at least one attempt")

    def _wait(self, seconds: float) -> None:
        if self.stop.wait(seconds):
            raise InterruptedError("Engine shutdown requested")
