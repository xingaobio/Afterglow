"""One pipeline (or undo) at a time per work directory, across processes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from filelock import FileLock, Timeout

if TYPE_CHECKING:
    from afterglow.config import Config


class RunLockedError(RuntimeError):
    """Another Afterglow process is changing the same library."""


@contextmanager
def run_lock(config: Config) -> Iterator[None]:
    """Hold `<work>/run.lock`; raise RunLockedError at once when another process has it."""
    path = config.paths.work / "run.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(path), timeout=0)
    try:
        lock.acquire()
    except Timeout as exc:
        raise RunLockedError("另一个 Afterglow 任务正在运行，请等它结束后再试") from exc
    try:
        yield
    finally:
        lock.release()
