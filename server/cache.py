"""Disk cache for GitHub responses.

GitHub's quota is the scarce resource here, not latency. Every cached hit is a
request you did not spend. Entries are keyed by a hash of method plus URL plus
query, and carry the ETag so a stale entry can still be revalidated cheaply
with a conditional request (304 responses do not count against the quota).
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class CacheEntry:
    key: str
    stored_at: float
    etag: str | None
    status: int
    payload: Any

    @property
    def age(self) -> float:
        return time.time() - self.stored_at

    def fresh(self, ttl: int) -> bool:
        return self.age < ttl


class DiskCache:
    def __init__(self, directory: Path, ttl: int, enabled: bool = True) -> None:
        self.directory = Path(directory)
        self.ttl = ttl
        self.enabled = enabled
        if self.enabled:
            self.directory.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key_for(url: str, params: dict | None = None) -> str:
        raw = url + "?" + json.dumps(params or {}, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()[:32]

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def get(self, key: str) -> CacheEntry | None:
        if not self.enabled:
            return None
        path = self._path(key)
        if not path.exists():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        return CacheEntry(
            key=key,
            stored_at=raw.get("stored_at", 0.0),
            etag=raw.get("etag"),
            status=raw.get("status", 200),
            payload=raw.get("payload"),
        )

    def set(self, key: str, payload: Any, etag: str | None = None, status: int = 200) -> None:
        if not self.enabled:
            return
        record = {"stored_at": time.time(), "etag": etag, "status": status, "payload": payload}
        tmp = self._path(key).with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(record), encoding="utf-8")
            tmp.replace(self._path(key))
        except OSError:
            pass

    def touch(self, entry: CacheEntry) -> None:
        """Reset the clock on an entry a 304 confirmed is still current."""
        self.set(entry.key, entry.payload, entry.etag, entry.status)

    def clear(self) -> int:
        if not self.enabled or not self.directory.exists():
            return 0
        removed = 0
        for path in self.directory.glob("*.json"):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
        return removed

    def stats(self) -> dict:
        if not self.enabled or not self.directory.exists():
            return {"enabled": self.enabled, "entries": 0, "bytes": 0}
        files = list(self.directory.glob("*.json"))
        return {
            "enabled": True,
            "entries": len(files),
            "bytes": sum(f.stat().st_size for f in files),
        }
