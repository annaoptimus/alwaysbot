"""One gate per data folder, so a restore is not mixed with a write.

Writers take this gate before their own lock. A restore holds the gate for the
whole swap. A writer therefore either finishes its read-modify-write first, or
waits until the restored files are in place.
"""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from pathlib import Path

_GUARD = threading.Lock()
_GATES: dict[str, threading.RLock] = {}


def home_key(home: Path) -> str:
    return str(Path(home).resolve())


def gate_for(home: Path) -> threading.RLock:
    """The gate of a data folder. The first call registers the folder."""
    key = home_key(home)
    with _GUARD:
        lock = _GATES.get(key)
        if lock is None:
            lock = threading.RLock()
            _GATES[key] = lock
        return lock


def gate_covering(path: Path) -> threading.RLock | None:
    """The gate of the registered data folder that contains path, if there is one."""
    try:
        resolved = str(Path(path).resolve())
    except OSError:
        resolved = str(path)
    with _GUARD:
        best = None
        best_lock = None
        for key, lock in _GATES.items():
            if resolved == key or resolved.startswith(key + os.sep):
                if best is None or len(key) > len(best):
                    best = key
                    best_lock = lock
        return best_lock


@contextmanager
def hold(path: Path | None):
    """Wait while a restore of this file's data folder is running.

    A folder that was never registered does not wait. Tests that never restore
    keep writing as before.
    """
    gate = gate_covering(path) if path is not None else None
    if gate is None:
        yield
        return
    gate.acquire()
    try:
        yield
    finally:
        gate.release()


class GatedLock:
    """An object's lock, taken only while the data-folder gate is held."""

    def __init__(self, home: Path):
        self.home = Path(home)
        self._gate = gate_for(self.home)
        self._inner = threading.RLock()

    def __enter__(self):
        self._gate.acquire()
        self._inner.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._inner.release()
        self._gate.release()
        return False
