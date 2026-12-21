"""Local CSV file loader/saver for ST-09 Catalog Tracker."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from stellar_common import repo_root


def default_catalog_csv_path() -> Path:
    return repo_root() / "production_dashboard" / "Production Status - Example.csv"


def load_catalog_csv(path: str | None = None) -> dict[str, Any]:
    target = Path(path).expanduser() if path else default_catalog_csv_path()
    if not target.is_file():
        return {"ok": False, "path": str(target), "text": "", "error": f"CSV not found: {target}"}
    try:
        text = target.read_text(encoding="utf-8-sig")
        return {"ok": True, "path": str(target), "text": text}
    except Exception as exc:
        return {"ok": False, "path": str(target), "text": "", "error": str(exc)}


def save_catalog_csv(path: str, text: str) -> dict[str, Any]:
    if not path:
        return {"ok": False, "error": "No destination path provided."}
    try:
        target = Path(path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Write beside the target, then swap it in, so a failed save never truncates the original
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            if target.exists():
                shutil.copymode(target, tmp_name)
            else:
                os.chmod(tmp_name, 0o644)
            os.replace(tmp_name, target)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        return {"ok": True, "path": str(target)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
