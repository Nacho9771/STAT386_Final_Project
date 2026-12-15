"""Read Steam sources and saved snapshots.

SteamClient handles HTTP requests, caching, pacing, and source checks. The main
workflow is in pipeline.py; the old search-page pilot is in archive/pilot.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
import socket
import threading
import time
import weakref
from zipfile import ZipFile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


SPY_URL = "https://steamspy.com/api.php"
STORE_URL = "https://store.steampowered.com/api/appdetails"
REVIEWS_URL = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"
PLAYERS_URL = "https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/"
SEARCH_URL = "https://store.steampowered.com/search/results/"
REVIEW_FILTERS = {
    "languages": ["all"], "filter": 1, "review_type": 0,
    "purchase_type": 0, "num_per_page": 1, "filter_offtopic_activity": True,
}


def utc_now() -> str:
    """Return a timezone-aware ISO collection timestamp."""
    return datetime.now(timezone.utc).isoformat()


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    if path.suffix == ".gz":
        with gzip.open(temporary, "wt", encoding="utf-8") as stream:
            stream.write(content)
    else:
        temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def load_json(path: Path) -> dict:
    """Read a normal or compressed saved snapshot."""
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            return json.load(stream)
    return json.loads(path.read_text(encoding="utf-8"))


class AcquisitionError(RuntimeError):
    """An unavailable response, malformed response, or missing offline snapshot."""

    def __init__(self, message: str, *, http_status: int | None = None):
        super().__init__(message)
        self.http_status = http_status


class CacheMissError(AcquisitionError):
    """An offline rebuild lacks a required successful response snapshot."""


@dataclass
class Snapshot:
    """A response and its original collection metadata, including on cache hits."""

    payload: dict
    collected_at: str
    path: str


class SteamClient:
    """Small cached HTTP client with timeouts, pacing, and bounded retries.

    Snapshots are append-only. Normal reruns reuse saved JSON indefinitely.
    ``refresh=True`` refreshes sources except SteamSpy snapshots younger than
    24 hours, as its documentation requests. Review responses may contain up to one public
    review; their raw directory is gitignored. Public tables contain only totals.
    """

    def __init__(self, raw_dir: str | Path, *, offline: bool = False,
                 refresh: bool = False, timeout: float = 30, retries: int = 2,
                 min_interval: float = 0):
        self.raw_dir = Path(raw_dir)
        self.offline = offline
        self.refresh = refresh
        self.timeout = timeout
        self.retries = retries
        self.min_interval = min_interval
        self._last: dict[str, float] = {}
        self.requests = 0
        self.cache_hits = 0
        self._lock_guard = threading.Lock()
        self._host_locks: dict[str, threading.Lock] = {}
        self.archive_path = self.raw_dir.parent / "source" / "snapshots.zip"
        self._archive = None
        self._archive_index = {}
        self._archive_hashes = {}
        self._archive_lock = threading.Lock()
        if self.archive_path.exists():
            self._archive = ZipFile(self.archive_path)
            self._archive_finalizer = weakref.finalize(self, self._archive.close)
            manifest = json.loads(self._archive.read("MANIFEST.json"))
            if manifest.get("schema_version") != 1:
                self.close()
                raise AcquisitionError("Unsupported snapshot archive manifest")
            for entry in manifest["entries"]:
                member = entry["path"]
                parts = member.split("/")
                if len(parts) != 3 or parts[0] not in {"raw", "source_summaries"} or any(p in {"", ".", ".."} for p in parts):
                    self.close()
                    raise AcquisitionError("Invalid snapshot archive path")
                directory = "/".join(parts[:-1])
                digest = parts[-1].partition("-")[0]
                key = (directory, digest)
                self._archive_index[key] = max(member, self._archive_index.get(key, ""))
                self._archive_hashes[member] = entry["sha256"]

    def close(self):
        """Close the optional read-only snapshot archive."""
        if self._archive is not None:
            self._archive_finalizer()

    def _archived_record(self, source, digest):
        """Read a verified record directly from ZIP without extracting files."""
        directories = [f"raw/{source}"]
        if source in {"reviews", "store_tags"}:
            directories.append(f"source_summaries/{source}")
        members = [self._archive_index[(d, digest)] for d in directories if (d, digest) in self._archive_index]
        if not members:
            return None
        member = max(members, key=lambda name: name.rsplit("/", 1)[-1])
        with self._archive_lock:
            body = self._archive.read(member)
        if hashlib.sha256(body).hexdigest() != self._archive_hashes[member]:
            raise AcquisitionError(f"Snapshot checksum mismatch: {member}")
        record = json.loads(gzip.decompress(body) if member.endswith(".gz") else body)
        return member, record

    def get(self, source: str, url: str, params: dict | None = None,
            *, interval: float = 1.1, response_format: str = "json") -> Snapshot:
        """Serialize requests per host, including pacing, across worker threads."""
        with self._lock_guard:
            host_lock = self._host_locks.setdefault(url.split("/")[2], threading.Lock())
        with host_lock:
            return self._get_locked(source, url, params, interval=max(interval, self.min_interval), response_format=response_format)

    def _get_locked(self, source: str, url: str, params: dict | None = None,
                    *, interval: float = 1.1, response_format: str = "json") -> Snapshot:
        """Fetch a JSON object, or replay a matching original snapshot.

        Invalid HTTP/JSON responses are saved as failure evidence, not cached
        as successful observations. API keys are deliberately unsupported here.
        """
        params = params or {}
        if any(k.lower() in {"key", "token", "api_key"} for k in params):
            raise ValueError("Do not put credentials in snapshot URLs.")
        query = urlencode(sorted(params.items()))
        full_url = url + ("?" + query if query else "")
        if response_format not in {"json", "html"}:
            raise ValueError("response_format must be json or html")
        digest = hashlib.sha256((("html:" if response_format == "html" else "") + full_url).encode()).hexdigest()[:20]
        folder = self.raw_dir / source
        cached = sorted(p for p in folder.glob(f"{digest}-*.json*") if not p.name.endswith(".tmp"))
        # Share an exact projection of totals, not public reviewer IDs/text.
        if not cached and source in {"reviews", "store_tags"}:
            cached = sorted((self.raw_dir.parent / "source_summaries" / source).glob(f"{digest}-*.json"))
        archived = self._archived_record(source, digest)
        def snapshot_name(name):
            return name.rsplit("/", 1)[-1].removesuffix(".gz").removesuffix(".json")
        archived_is_newest = archived is not None and (
            not cached or snapshot_name(archived[0]) >= snapshot_name(cached[-1].name))
        if cached or archived is not None:
            record = archived[1] if archived_is_newest else load_json(cached[-1])
            cache_path = f"{self.archive_path}!/{archived[0]}" if archived_is_newest else str(cached[-1])
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(record["collected_at"])).total_seconds()
            if self.offline or not self.refresh or (source.startswith("steamspy") and age < 86400):
                with self._lock_guard:
                    self.cache_hits += 1
                return Snapshot(record["payload"], record["collected_at"], cache_path)
        if self.offline:
            raise CacheMissError(f"No saved response for {source}: {full_url}")
        bucket = url.split("/")[2]
        is_bulk = params.get("request") == "all" and bucket == "steamspy.com"
        for attempt in range(self.retries + 1):
            body = ""
            delay = interval - (time.monotonic() - self._last.get(bucket, -interval))
            if is_bulk:
                delay = max(delay, 60 - (time.monotonic() - self._last.get("steamspy_all", -60)))
            if delay > 0:
                time.sleep(delay)
            collected_at = utc_now()
            record = {"source": source, "url": url, "params": params,
                      "collected_at": collected_at}
            try:
                with self._lock_guard:
                    self.requests += 1
                with urlopen(Request(full_url, headers={
                    "User-Agent": "STAT386-Indie-Research/0.1 (academic pilot)",
                    "Accept": "text/html" if response_format == "html" else "application/json",
                }), timeout=self.timeout) as response:
                    body = response.read().decode("utf-8-sig")
                    record.update(http_status=response.status,
                                  content_type=response.headers.get("Content-Type"))
                self._last[bucket] = time.monotonic()
                if is_bulk:
                    self._last["steamspy_all"] = self._last[bucket]
                payload = json.loads(body) if response_format == "json" else {"html": body}
                if not isinstance(payload, dict):
                    raise ValueError("Expected a JSON object")
                record["payload"] = payload
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                extension = ".json.gz" if source in {"catalog_search", "store_tags"} else ".json"
                path = folder / f"{digest}-{stamp}{extension}"
                save_json(path, record)
                return Snapshot(payload, collected_at, str(path))
            except (HTTPError, URLError, TimeoutError, socket.timeout, ValueError) as exc:
                self._last[bucket] = time.monotonic()
                if is_bulk:
                    self._last["steamspy_all"] = self._last[bucket]
                status = exc.code if isinstance(exc, HTTPError) else None
                record.update(error=str(exc), http_status=status or record.get("http_status"))
                if isinstance(exc, HTTPError):
                    if exc.headers.get("Retry-After"):
                        record["retry_after"] = exc.headers["Retry-After"]
                    try:
                        record["body"] = exc.read().decode("utf-8", errors="replace")
                    finally:
                        exc.close()
                elif "body" in locals():
                    record["body"] = body
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                save_json(self.raw_dir / "failures" / f"{source}-{digest}-{stamp}.json", record)
                # A rate limit stops the job; do not spend retries hitting it again.
                retryable = status in {500, 502, 503, 504} or (
                    status is None and isinstance(exc, (URLError, TimeoutError)))
                if attempt == self.retries or not retryable:
                    cooldown = f"; Retry-After={record['retry_after']}" if record.get("retry_after") else ""
                    raise AcquisitionError(f"{source}: {exc}{cooldown}", http_status=status) from exc
                retry_after = exc.headers.get("Retry-After", "") if isinstance(exc, HTTPError) else ""
                if retry_after and (not retry_after.isdigit() or int(retry_after) > 60):
                    raise AcquisitionError(f"{source}: retry later (Retry-After={retry_after})", http_status=status) from exc
                time.sleep(max(2 ** (attempt + 1), int(retry_after or 0)))
        raise AssertionError("Unreachable")

    def fetch_store_details(self, appid: int) -> Snapshot:
        """Fetch one app with English metadata and US pricing."""
        result = self.get("store", STORE_URL, {"appids": appid, "cc": "us", "l": "english"})
        item = result.payload.get(str(appid), {})
        if item.get("success") is not True or not isinstance(item.get("data"), dict):
            raise AcquisitionError(f"Store metadata unavailable for appid {appid}")
        if item["data"].get("steam_appid") != appid:
            raise AcquisitionError(f"Store appid mismatch for {appid}")
        return result

    def fetch_steamspy(self, appid: int) -> Snapshot:
        """Fetch all returned tags and optional estimates, validating app identity."""
        result = self.get("steamspy", SPY_URL, {"request": "appdetails", "appid": appid})
        if result.payload.get("appid") != appid:
            raise AcquisitionError(f"SteamSpy hidden/missing/mismatched appid {appid}")
        return result

    def fetch_reviews(self, appid: int, *, date_range_start: int | None = None,
                      date_range_end: int | None = None) -> Snapshot:
        """Fetch summary counts, optionally inside inclusive UTC timestamp bounds."""
        options = {"appid": appid, **REVIEW_FILTERS}
        if (date_range_start is None) != (date_range_end is None):
            raise ValueError("Supply both review-window boundaries")
        if date_range_start is not None:
            if date_range_start > date_range_end:
                raise ValueError("Review-window start must precede end")
            options.update(date_range_start=date_range_start, date_range_end=date_range_end)
        inputs = json.dumps(options, sort_keys=True, separators=(",", ":"))
        result = self.get("reviews", REVIEWS_URL, {"input_json": inputs})
        summary = result.payload.get("response", {}).get("query_summary")
        if not isinstance(summary, dict) or "total_reviews" not in summary:
            raise AcquisitionError(f"Review totals unavailable for appid {appid}")
        counts = [summary.get(k) for k in ("total_positive", "total_negative", "total_reviews")]
        if any(type(n) is not int or n < 0 for n in counts) or counts[0] + counts[1] != counts[2]:
            raise AcquisitionError(f"Invalid review counts for appid {appid}; not a zero observation")
        if "!/" in result.path:
            return Snapshot({"response": {"query_summary": summary}}, result.collected_at, result.path)
        summary_path = self.raw_dir.parent / "source_summaries" / "reviews" / Path(result.path).name
        if not summary_path.exists():
            # The untouched response stays private in raw/reviews. This exact
            # query_summary projection permits public offline reproduction.
            save_json(summary_path, {
                "source": "reviews", "url": REVIEWS_URL, "params": {"input_json": inputs},
                "collected_at": result.collected_at,
                "projection": "Only response.query_summary; no reviewer records. Full raw response saved locally.",
                "payload": {"response": {"query_summary": summary}},
            })
        return Snapshot({"response": {"query_summary": summary}}, result.collected_at, str(summary_path))

    def fetch_current_players(self, appid: int) -> Snapshot:
        """Collect an instantaneous concurrency observation, never historical retention."""
        result = self.get("players", PLAYERS_URL, {"appid": appid})
        if result.payload.get("response", {}).get("result") != 1:
            raise AcquisitionError(f"Current players unavailable for appid {appid}")
        count = result.payload["response"].get("player_count")
        if type(count) is not int or count < 0:
            raise AcquisitionError(f"Invalid current-player count for appid {appid}; not a zero observation")
        return result

    def fetch_store_tags(self, appid: int) -> Snapshot:
        """Project community tags from Steam's page; never execute page scripts.

        Raw HTML can contain reviewer records and remains private. Shared exact
        tag-array projections support offline reproduction. An age gate or page
        without the expected app-specific tag block is reported as unavailable.
        """
        url = f"https://store.steampowered.com/app/{appid}/"
        result = self.get("store_tags", url, {"cc": "us", "l": "english"},
                          interval=1.6, response_format="html")
        if "tags" in result.payload:
            return result  # Shared projection cache, without the original HTML.
        html = result.payload["html"]
        match = re.search(rf"InitAppTagModal\s*\(\s*{appid}\s*,\s*", html)
        if not match:
            raise AcquisitionError(f"Store community-tag block unavailable for appid {appid}")
        try:
            tags, _ = json.JSONDecoder().raw_decode(html[match.end():])
        except ValueError as exc:
            raise AcquisitionError(f"Store tag JSON invalid for appid {appid}") from exc
        if not isinstance(tags, list) or not tags:
            raise AcquisitionError(f"Store community tags empty for appid {appid}")
        names = []
        for tag in tags:
            if not isinstance(tag, dict) or not isinstance(tag.get("name"), str) or not tag["name"] or not isinstance(tag.get("tagid"), int):
                raise AcquisitionError(f"Unexpected Store tag schema for appid {appid}")
            names.append(tag["name"])
        if len(names) != len(set(names)):
            raise AcquisitionError(f"Duplicate Store tag labels for appid {appid}")
        path = self.raw_dir.parent / "source_summaries" / "store_tags" / Path(result.path).name.removesuffix(".gz")
        payload = {"appid": appid, "tags": tags}
        if not path.exists():
            save_json(path, {"source": "store_tags", "url": url, "params": {"cc": "us", "l": "english"},
                            "collected_at": result.collected_at,
                            "projection": "Exact InitAppTagModal tag array only; full HTML is private.", "payload": payload})
        return Snapshot(payload, result.collected_at, str(path))
