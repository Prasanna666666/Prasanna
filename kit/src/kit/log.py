"""Operational logging that can never leak your finances: an event name and an error type, never a payment, a file's text, a question or an answer.

One JSON object per line in `<data folder>/atlas.log` (rotated at 1 MB, 3 kept). If the file cannot be written, logging goes quietly to stderr instead."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

_NAME = "finance"
# The only fields a call may carry: counts, statuses, durations, the error's type, a route key and a code location. Anything else (a payment, a
# file's text, a question, an answer) is refused before anything is written, the same rule the Core's SafeLog applies to its events.
ALLOWED_FIELDS = frozenset({"count", "status", "duration_ms", "error", "path", "where"})


class _Json(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="seconds"),
            "level": record.levelname.lower(),
            "event": record.getMessage(),
        }
        entry.update(getattr(record, "fields", {}))
        return json.dumps(entry)


def logger() -> logging.Logger:
    log = logging.getLogger(_NAME)
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    log.propagate = False
    try:
        path = Path(os.environ.get("ATLAS_HOME", Path.home() / ".atlas"))
        path.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.handlers.RotatingFileHandler(path / "atlas.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_Json())
    log.addHandler(handler)
    return log


def event(name: str, level: int = logging.INFO, **fields: str | int | float | bool) -> None:
    """Record that something happened. Pass only counts, names of kinds of things and error types, never content. A field outside ALLOWED_FIELDS is refused
    (ValueError naming the field, never its value) and nothing is written."""
    refused = sorted(set(fields) - ALLOWED_FIELDS)
    if refused:
        raise ValueError(f"log field not in the allow-list: {refused[0]}")
    logger().log(level, name, extra={"fields": fields})


def failed(name: str, exc: BaseException, **fields: str | int | float | bool) -> None:
    """Record a failure that was handled on purpose (the app carried on): which event, and the error's type only (its message may quote private text)."""
    event(name, logging.WARNING, error=type(exc).__name__, **fields)


def where(exc: BaseException) -> str:
    """Where in the program's own code an error happened, as "function, file.py:line" (no data: the names are code's). For showing a person what broke without showing what was being read."""
    import traceback

    frames = [f for f in traceback.extract_tb(exc.__traceback__) if "site-packages" in f.filename or "/src/" in f.filename or f.filename.endswith(".py")]
    if not frames:
        return ""
    last = frames[-1]
    return f"{last.name}, {Path(last.filename).name}:{last.lineno}"
