"""Saving files so that losing power can't leave a broken one."""
from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

log = logging.getLogger(__name__)

_lock = threading.Lock()  # one save at a time, so two never share a temporary file
_disk = ThreadPoolExecutor(max_workers=1, thread_name_prefix="disk")


def save(path: Path, data: str | bytes) -> None:
    """Replace `path` in one step: whoever reads it, also after a power cut, gets
    the old contents or the new ones, never half of them.

    Saves are asked for by the event loop that draws the panel, and an SD card can
    take a second to confirm a write. So that wait happens on another thread."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    tmp = path.with_name(path.name + ".tmp")
    with _lock:
        try:
            tmp.write_bytes(raw)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    _disk.submit(_flush, path)


def _flush(path: Path) -> None:
    """Have the disk confirm the file, then the folder entry that points at it."""
    for target in (path, path.parent):
        try:
            fd = os.open(target, os.O_RDONLY)
        except OSError:  # replaced or deleted meanwhile; Windows can't open folders
            continue
        try:
            os.fsync(fd)
        except OSError as exc:
            log.debug("could not flush %s: %s", target, exc)
        finally:
            os.close(fd)
