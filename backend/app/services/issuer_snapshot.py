"""Issuer detail snapshots: one external read per issuer and source date.

Switching local filters or paging within one confirmed issuer must never re-fetch the
issuer's full detail from DM.  A snapshot is keyed by the confirmed issuer identity
(``com_uni_code`` + exact full name), the source date and the effective source filter
signature; a manual refresh or a different issuer builds a new snapshot.

Snapshots are process-local (no temp files, no database tables) and expire after a short
TTL.  The raw detail rows are public instrument data only (no session or credential).
"""
from __future__ import annotations

import threading
import time
from datetime import date
from typing import Any

TTL_SECONDS = 300
MAX_ENTRIES = 8


class IssuerSnapshotCache:
    def __init__(self, ttl: float = TTL_SECONDS, max_entries: int = MAX_ENTRIES) -> None:
        self._lock = threading.Lock()
        self._entries: list[tuple[str, float, dict]] = []
        self.ttl = ttl
        self.max_entries = max_entries

    @staticmethod
    def key(issuer_full_name: str, com_uni_code: int, source_date: str, source_filters: dict | None) -> str:
        import json
        return json.dumps(
            {"issuer": " ".join(str(issuer_full_name).split()), "com": int(com_uni_code),
             "date": source_date, "filters": source_filters or {}},
            sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        )

    def get(self, key: str, *, now: float | None = None) -> dict | None:
        current = time.monotonic() if now is None else now
        with self._lock:
            self._entries = [entry for entry in self._entries if current - entry[1] < self.ttl]
            for entry_key, _, value in self._entries:
                if entry_key == key:
                    return value
        return None

    def put(self, key: str, value: dict, *, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        with self._lock:
            self._entries = [entry for entry in self._entries if entry[0] != key and current - entry[1] < self.ttl]
            self._entries.append((key, current, value))
            while len(self._entries) > self.max_entries:
                self._entries.pop(0)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


CACHE = IssuerSnapshotCache()


def clear_issuer_snapshot_cache() -> None:
    CACHE.clear()


def source_date() -> str:
    return date.today().isoformat()
