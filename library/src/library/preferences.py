"""Persistent indexing preferences for Documents and Photos.

Mail is deliberately absent: Gmail retrieval is never indexed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import pictures


def _path() -> Path:
    home = Path(os.environ.get("ATLAS_HOME", Path.home() / ".atlas"))
    return home / "indexing-preferences.json"


def get_preferences() -> dict[str, bool]:
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    photos_configured = pictures.configured()
    photos_auto = False
    if photos_configured:
        engine = pictures.build_engine()
        photos_auto = bool(engine.settings.auto_scan)
    return {
        "documents_auto": raw.get("documents_auto") is True,
        "photos_auto": photos_auto,
        "photos_configured": photos_configured,
    }


def set_preferences(body: dict[str, Any]) -> dict[str, bool]:
    current = get_preferences()
    if "documents_auto" in body:
        if not isinstance(body["documents_auto"], bool):
            raise ValueError("documents_auto must be a boolean")
        current["documents_auto"] = body["documents_auto"]
    if "photos_auto" in body:
        if not isinstance(body["photos_auto"], bool):
            raise ValueError("photos_auto must be a boolean")
        if not pictures.configured():
            raise ValueError("Photos are not configured")
        engine = pictures.build_engine()
        engine.settings.auto_scan = body["photos_auto"]
        engine.settings.save(engine.paths)
        current["photos_auto"] = body["photos_auto"]
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"documents_auto": current["documents_auto"]}), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return current
