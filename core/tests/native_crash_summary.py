"""Fixed-field crash diagnostics for synthetic native CI, never report paths or frames."""

from __future__ import annotations

import json
import time
from pathlib import Path

_MAX_REPORT_BYTES = 1_048_576
_NAMESPACES = frozenset({"DYLD", "CODESIGNING", "LIBSYSTEM", "SIGNAL", "SANDBOX", "WATCHDOG", "EXEC"})


def termination_summary(raw: bytes, child_pid: int) -> str | None:
    try:
        # macOS IPS starts with a one-line metadata object, then the payload.
        document = json.loads(raw.split(b"\n", 1)[1])
    except (ValueError, IndexError):
        return None
    if not isinstance(document, dict) or type(document.get("pid")) is not int or document["pid"] != child_pid:
        return None
    termination = document.get("termination")
    if not isinstance(termination, dict):
        return "termination category unavailable"
    namespace = termination.get("namespace")
    if not isinstance(namespace, str) or namespace not in _NAMESPACES:
        return "uncategorized termination"
    code = termination.get("code")
    return f"{namespace}/{code}" if type(code) is int and -(2**31) <= code <= 2**32 - 1 else namespace


def recent_termination(root: Path, child_pid: int, started: float) -> str:
    """Only call for an exact, synthetic CI child, not from Atlas itself."""
    for attempt in range(3):
        try:
            candidates = [p for p in root.glob("*.ips") if p.name.lower().startswith(("python", "sandbox-exec"))]
            for report in sorted(candidates)[-12:]:
                try:
                    attrs = report.stat()
                    if report.is_symlink() or attrs.st_mtime < started - 1 or attrs.st_size > _MAX_REPORT_BYTES:
                        continue
                    with report.open("rb") as stream:
                        raw = stream.read(_MAX_REPORT_BYTES + 1)
                    if len(raw) > _MAX_REPORT_BYTES:
                        continue
                    summary = termination_summary(raw, child_pid)
                    if summary is not None:
                        return summary
                except OSError:
                    continue
        except OSError:
            return "crash report inaccessible"
        if attempt != 2:
            time.sleep(0.5)
    return "no matching crash report"
