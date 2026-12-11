from __future__ import annotations

import os
import threading
import time
from pathlib import Path

_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


class FileLock:
    """Mutual exclusion across threads (threading.Lock) and processes (O_EXCL lock file).

    Several session-bridge MCP server processes can run at once (one per Antigravity
    window), so archive writers must not interleave. A lock file older than
    ``stale_sec`` is treated as abandoned (e.g. the owning process was killed).
    """

    def __init__(self, path: Path, stale_sec: float = 900.0):
        self.path = Path(path)
        self.stale_sec = float(stale_sec)
        key = str(self.path.resolve()) if self.path.is_absolute() else str(self.path)
        with _THREAD_LOCKS_GUARD:
            self._tlock = _THREAD_LOCKS.setdefault(key, threading.Lock())
        self._held = False

    def _try_create(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - self.path.stat().st_mtime > self.stale_sec:
                    os.unlink(self.path)
            except OSError:
                pass
            return False
        except OSError:
            # e.g. Windows PermissionError while another process is deleting the file
            return False
        with os.fdopen(fd, "w", encoding="ascii") as fp:
            fp.write(f"{os.getpid()}\n")
        return True

    def acquire(self, timeout: float = 0.0) -> bool:
        if timeout <= 0:
            got = self._tlock.acquire(blocking=False)
        else:
            got = self._tlock.acquire(timeout=timeout)
        if not got:
            return False
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            if self._try_create():
                self._held = True
                return True
            if time.monotonic() >= deadline:
                self._tlock.release()
                return False
            time.sleep(0.25)

    def release(self) -> None:
        if not self._held:
            return
        try:
            os.unlink(self.path)
        except OSError:
            pass
        self._held = False
        self._tlock.release()

    def __enter__(self) -> "FileLock":
        if not self.acquire(timeout=self.stale_sec):
            raise TimeoutError(f"Could not acquire lock: {self.path}")
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
