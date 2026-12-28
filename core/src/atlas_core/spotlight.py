"""Bounded macOS Spotlight discovery for the designated Documents folder.

Spotlight is used only to discover candidate paths. Atlas must still open each
candidate beneath the granted root with its race-safe reader and extract the
current bytes before using them as evidence. No content is copied or cached by
this module.
"""
from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

_MDFIND = "/usr/bin/mdfind"
_MAX_QUERY_TERMS = 12
_MAX_RESULTS = 200
_TIMEOUT_SECONDS = 3.0


class SpotlightUnavailable(OSError):
    """Spotlight is unavailable, timed out, or returned an invalid response."""


def _escape_term(term: str) -> str:
    if not term or len(term) > 80 or not term.isprintable() or any(ch in term for ch in '\\r\\n\\x00'):
        raise ValueError("spotlight_query_invalid")
    return term.replace("\\", "\\\\").replace('"', '\\"')


def spotlight_query(query: str) -> str:
    """Build a bounded AND query over filename and indexed text; no user syntax is evaluated."""
    terms = [part for part in query.split() if part]
    if not terms or len(terms) > _MAX_QUERY_TERMS:
        raise ValueError("spotlight_query_invalid")
    clauses = []
    for raw in terms:
        term = _escape_term(raw)
        clauses.append(f'(kMDItemTextContent == "*{term}*"cd || kMDItemFSName == "*{term}*"cd)')
    return " && ".join(clauses)


class SpotlightSearch:
    """Ask the macOS metadata index for candidate files under one designated root."""

    def __init__(
        self,
        root: Path,
        *,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        available: Callable[[], bool] | None = None,
    ) -> None:
        self.root = root
        self._run = runner
        self._available = available or (lambda: os.uname().sysname == "Darwin")

    def search(self, query: str, *, limit: int = _MAX_RESULTS) -> list[Path]:
        if not 1 <= limit <= _MAX_RESULTS:
            raise ValueError("spotlight_limit_invalid")
        if not self._available():
            raise SpotlightUnavailable("spotlight_unavailable")
        root = self.root.resolve(strict=True)
        if not root.is_dir():
            raise SpotlightUnavailable("spotlight_root_unavailable")
        try:
            result = self._run(
                [_MDFIND, "-onlyin", str(root), spotlight_query(query)],
                capture_output=True,
                text=True,
                check=False,
                timeout=_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise SpotlightUnavailable("spotlight_unavailable") from None
        if result.returncode != 0 or not isinstance(result.stdout, str):
            raise SpotlightUnavailable("spotlight_unavailable")
        found: list[Path] = []
        seen: set[str] = set()
        for line in result.stdout.splitlines():
            if not line or len(found) >= limit:
                continue
            candidate = Path(line)
            try:
                # Resolve first to reject paths that escaped through a symlink;
                # callers still perform a descriptor-relative no-follow read.
                resolved = candidate.resolve(strict=True)
                relative = resolved.relative_to(root)
                info = resolved.lstat()
            except (OSError, ValueError):
                continue
            if not relative.parts or not resolved.is_file() or resolved.is_symlink():
                continue
            key = str(resolved)
            if key not in seen:
                seen.add(key)
                found.append(resolved)
        return found
