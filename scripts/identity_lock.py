"""One lock for everything that writes the identity file: the gate, diff-cap, persona_tools and rollback.sh.

It is a flock on `identity.lock` in the .git dir of the memory repo, so it never shows up as a
change. The kernel frees it when the holder dies; a stale lock cannot exist.
"""
from __future__ import annotations

import fcntl
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path


def lock_path(path: Path) -> Path:
    folder = path.resolve() if path.is_dir() else path.resolve().parent
    found = subprocess.run(["git", "-C", str(folder), "rev-parse", "--absolute-git-dir"], capture_output=True, text=True)
    return Path(found.stdout.strip()) / "identity.lock" if found.returncode == 0 else folder / ".identity.lock"


@contextmanager
def identity_lock(path: Path, timeout: float | None = None):
    """Hold the lock for the identity file (or memory dir) at ``path``; TimeoutError if it stays busy."""
    wait = float(os.environ.get("IDENTITY_LOCK_TIMEOUT", 60)) if timeout is None else timeout
    target = lock_path(path)
    fd = os.open(target, os.O_CREAT | os.O_RDONLY, 0o644)
    deadline = time.monotonic() + wait
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"another process is writing the identity file ({target} busy for {wait:g}s)") from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)
