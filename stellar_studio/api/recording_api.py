"""Chunked binary file writer used to save Album Visualizer recordings from the webview."""

from __future__ import annotations

import base64
import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any


class RecordingSaver:
    """Receives base64 chunks into a temp file, then moves it into place once complete."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, tuple[Any, Path, Path]] = {}

    def begin(self, path: str) -> dict[str, Any]:
        if not str(path or "").strip():
            raise ValueError("No destination path provided.")
        target = Path(path).expanduser().resolve()
        if not target.parent.is_dir():
            raise ValueError(f"Folder not found: {target.parent}")
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".part", dir=target.parent)
        save_id = uuid.uuid4().hex
        with self._lock:
            self._open[save_id] = (os.fdopen(fd, "wb"), Path(tmp_name), target)
        return {"ok": True, "save_id": save_id}

    def chunk(self, save_id: str, data_b64: str) -> dict[str, Any]:
        with self._lock:
            if save_id not in self._open:
                raise ValueError("This recording is no longer being saved.")
            self._open[save_id][0].write(base64.b64decode(data_b64, validate=True))
        return {"ok": True}

    def finish(self, save_id: str, expected_bytes: int) -> dict[str, Any]:
        with self._lock:
            entry = self._open.pop(save_id, None)
        if entry is None:
            raise ValueError("This recording is no longer being saved.")
        handle, tmp, target = entry
        try:
            handle.close()
            size = tmp.stat().st_size
            if size != int(expected_bytes):
                raise OSError(f"Recording is incomplete ({size} of {expected_bytes} bytes).")
            os.chmod(tmp, 0o644)
            os.replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return {"ok": True, "path": str(target), "bytes": size}

    def abort(self, save_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._open.pop(save_id, None)
        if entry is not None:
            entry[0].close()
            entry[1].unlink(missing_ok=True)
        return {"ok": True}
