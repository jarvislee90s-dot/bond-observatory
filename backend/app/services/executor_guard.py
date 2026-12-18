"""Process-level execution ownership for one work database.

Only the process holding the exclusive lock may run startup recovery or a background
import.  A second desktop instance opening the same work database must not "recover" an
active plan owned by a live process: it reports a conflict so the real owner keeps running.
The lock is an OS-level advisory lock held for the lifetime of the process; it is released
automatically on crash/exit, so a stale lock can never survive a force quit.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

try:  # Windows
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None


class ProcessExecutionConflict(RuntimeError):
    """Another live process owns execution for this work database."""

    code = "ANOTHER_INSTANCE_ACTIVE"


class _Guard:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: dict[str, int] = {}
        self._lock_paths: dict[str, Path] = {}
        self._exiting: set[str] = set()

    def _lock_file(self, db_path: Path) -> Path:
        target = Path(db_path).expanduser().resolve()
        return target.parent / f".{target.name}.executor.lock"

    def acquire(self, db_path: Path) -> bool:
        key = str(Path(db_path).expanduser().resolve())
        with self._lock:
            if key in self._held:
                return True
            lock_path = self._lock_file(db_path)
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                if fcntl is not None:
                    try:
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError:
                        os.close(descriptor)
                        return False
                elif msvcrt is not None:
                    try:
                        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                    except OSError:
                        os.close(descriptor)
                        return False
                self._held[key] = descriptor
                self._lock_paths[key] = lock_path
                return True
            except Exception:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
                raise

    def mark_exiting(self, db_path: Path) -> None:
        """Record that the current owner is winding down (no new work may be accepted)."""
        key = str(Path(db_path).expanduser().resolve())
        with self._lock:
            self._exiting.add(key)

    def clear_exiting(self, db_path: Path) -> None:
        key = str(Path(db_path).expanduser().resolve())
        with self._lock:
            self._exiting.discard(key)

    def is_exiting(self, db_path: Path) -> bool:
        key = str(Path(db_path).expanduser().resolve())
        with self._lock:
            return key in self._exiting

    def release(self, db_path: Path) -> None:
        key = str(Path(db_path).expanduser().resolve())
        with self._lock:
            self._exiting.discard(key)
            descriptor = self._held.pop(key, None)
            if descriptor is None:
                return
            try:
                if fcntl is not None:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                elif msvcrt is not None:
                    try:
                        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
            finally:
                try:
                    os.close(descriptor)
                except OSError:
                    pass

    def owned(self, db_path: Path) -> bool:
        return str(Path(db_path).expanduser().resolve()) in self._held

    def reset_for_tests(self) -> None:
        with self._lock:
            self._exiting.clear()
            for key in list(self._held):
                descriptor = self._held.pop(key)
                try:
                    if fcntl is not None:
                        fcntl.flock(descriptor, fcntl.LOCK_UN)
                except OSError:
                    pass
                try:
                    os.close(descriptor)
                except OSError:
                    pass


GUARD = _Guard()


def acquire_execution(db_path: Path) -> bool:
    return GUARD.acquire(db_path)


def release_execution(db_path: Path) -> None:
    GUARD.release(db_path)


def owns_execution(db_path: Path) -> bool:
    return GUARD.owned(db_path)


def mark_exiting(db_path: Path) -> None:
    GUARD.mark_exiting(db_path)


def clear_exiting(db_path: Path) -> None:
    GUARD.clear_exiting(db_path)


def is_exiting(db_path: Path) -> bool:
    return GUARD.is_exiting(db_path)
