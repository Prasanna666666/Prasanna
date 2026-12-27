"""Privacy-safe events: redaction by construction.

An event is built only from the allow-listed fields of SafeEvent in the contract. A field that is not in the list, or a value outside its
enumeration or pattern, is refused (UnsafeEvent), so free text of the owner (a question, a file name, a subject, an address, a passage, a secret)
cannot be logged by mistake: there is no field for it.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .contracts import ContractError, validate

LOGGER = logging.getLogger("atlas_core.events")
LOG_FILE = "core.log"  # in the Core data folder: one JSON line per event
LOG_BYTES, LOG_BACKUPS = 1_000_000, 3  # 1 MB x 3 kept, so the file sink never grows without limit
PRIVATE = 0o600


class _PrivateRotatingHandler(logging.handlers.RotatingFileHandler):
    """A rotating file whose every incarnation (new, rotated, or left by an older run with wider permissions) is owner-only."""

    def _open(self):  # type: ignore[no-untyped-def]  (the stdlib signature; returns a text stream)
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_APPEND | os.O_CREAT, PRIVATE)
        os.chmod(self.baseFilename, PRIVATE)  # a file made before this run keeps its old mode otherwise
        return os.fdopen(fd, self.mode, encoding=self.encoding)


def attach_event_log(data_dir: Path) -> logging.Handler:
    """Give the event logger its one file sink in the Core data folder (idempotent). Events are content-free by construction (SafeLog), so the file holds
    only names, counts, statuses and error codes. INFO is enabled here: without a handler the events were dropped silently."""
    for existing in LOGGER.handlers:
        if isinstance(existing, _PrivateRotatingHandler):
            return existing
    handler = _PrivateRotatingHandler(data_dir / LOG_FILE, maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False  # one sink only: nothing else on the root logger may receive these lines
    return handler


class UnsafeEvent(ValueError):
    """The event does not fit the allow-list. The message names the field's place, never its value."""


def new_id() -> str:
    """Return a new random identifier as hex text."""
    return uuid.uuid4().hex


def _to_logger(line: str) -> None:
    LOGGER.info(line)


class SafeLog:
    """Log writer that emits structured events to a sink without sensitive fields."""

    def __init__(self, sink: Callable[[str], None] = _to_logger) -> None:
        self._sink = sink

    def emit(self, event: str, component: str, correlation_id: str, **fields: Any) -> None:
        """Emit one structured event with its component and correlation ID to the sink."""
        record = {"event": event, "component": component, "correlation_id": correlation_id, **fields}
        try:
            validate("SafeEvent", record, "1.1")  # a superset of 1.0: the 1.1 events (model.routed, consent.changed, egress.decision) are logged too
        except ContractError as e:
            raise UnsafeEvent(f"event does not fit the allow-list at {e.where}") from None
        self._sink(json.dumps(record, sort_keys=True, separators=(",", ":")))
