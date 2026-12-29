"""Continuous Intelligence: private, evidence-based workflow learning.

Only bounded workflow/strategy labels and the owner's explicit outcome signal are
stored. Prompts, answers, source content and personal text are never retained.
Recommendations require repeated observations and are advisory; this module
never changes permissions, executes actions or modifies Atlas code.
"""

from __future__ import annotations

import math
import re
import secrets
import threading
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kit.db import connect

from .errors import CoreError

SCHEMA_VERSION = 1
MIN_PER_STRATEGY = 3
MIN_TOTAL = 8
MIN_STRATEGIES = 2
MAX_LABEL = 48
_LABEL = re.compile(r"[a-z][a-z0-9_.-]{0,47}\\Z")
SIGNALS = frozenset({"helpful", "unhelpful", "corrected", "abandoned"})
_SCHEMA = """
CREATE TABLE IF NOT EXISTS workflow_feedback (
  event_id TEXT PRIMARY KEY,
  workflow TEXT NOT NULL,
  strategy TEXT NOT NULL,
  signal TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS workflow_feedback_lookup
  ON workflow_feedback(workflow, strategy, created_at);
"""


def _now() -> datetime:
    return datetime.now(UTC)


def _valid_label(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= MAX_LABEL and _LABEL.fullmatch(value) is not None


def _wilson_lower(successes: int, total: int) -> float:
    """95% Wilson lower confidence bound; conservative with small samples."""
    if total <= 0:
        return 0.0
    z = 1.96
    p = successes / total
    denominator = 1 + z * z / total
    centre = p + z * z / (2 * total)
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total)
    return max(0.0, (centre - margin) / denominator)


class LearningStore:
    """Encrypted-at-rest ledger of explicit, content-free workflow feedback."""

    def __init__(self, path: Path, key: str, clock: Callable[[], datetime] = _now) -> None:
        if not key:
            raise CoreError("invalid_request")
        self._clock = clock
        self._lock = threading.RLock()
        self._conn = connect(path, key)
        self._conn.isolation_level = None
        with self._lock:
            version = self._conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                self._conn.close()
                raise CoreError("conflict")
            self._conn.executescript(_SCHEMA)
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self._conn.close()

    def observe(
        self,
        workflow: str,
        strategy: str,
        signal: str,
        owner_active: Callable[[], bool],
    ) -> dict[str, str]:
        """Record one owner-authorized outcome without storing task or answer content."""
        if not owner_active():
            raise CoreError("forbidden")
        if not _valid_label(workflow) or not _valid_label(strategy) or signal not in SIGNALS:
            raise CoreError("invalid_request")
        event_id = "learn-" + secrets.token_hex(12)
        created_at = self._clock().astimezone(UTC).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO workflow_feedback(event_id, workflow, strategy, signal, created_at) VALUES (?,?,?,?,?)",
                (event_id, workflow, strategy, signal, created_at),
            )
        return {"event_id": event_id, "recorded_at": created_at}

    def report(self, workflow: str | None = None) -> dict[str, Any]:
        """Return aggregate counts only; never returns individual events."""
        if workflow is not None and not _valid_label(workflow):
            raise CoreError("invalid_request")
        with self._lock:
            rows = self._conn.execute(
                "SELECT workflow, strategy, signal, count(*) AS n FROM workflow_feedback "
                "WHERE (? IS NULL OR workflow=?) GROUP BY workflow, strategy, signal "
                "ORDER BY workflow, strategy, signal",
                (workflow, workflow),
            ).fetchall()
        grouped: dict[str, dict[str, dict[str, int]]] = defaultdict(lambda: defaultdict(dict))
        for row in rows:
            grouped[row["workflow"]][row["strategy"]][row["signal"]] = row["n"]
        workflows = []
        for name in sorted(grouped):
            strategies = []
            for strategy in sorted(grouped[name]):
                counts = grouped[name][strategy]
                total = sum(counts.values())
                positive = counts.get("helpful", 0)
                negative = counts.get("unhelpful", 0) + counts.get("corrected", 0)
                strategies.append(
                    {
                        "strategy": strategy,
                        "observations": total,
                        "helpful": positive,
                        "unhelpful": counts.get("unhelpful", 0),
                        "corrected": counts.get("corrected", 0),
                        "abandoned": counts.get("abandoned", 0),
                        "success_rate": round(positive / (positive + negative), 4) if positive + negative else None,
                        "confidence_floor": round(_wilson_lower(positive, positive + negative), 4) if positive + negative else None,
                    }
                )
            workflows.append({"workflow": name, "strategies": strategies})
        return {"workflows": workflows}

    def recommend(self, workflow: str) -> dict[str, Any] | None:
        """Recommend a strategy only with enough repeated feedback; never applies it."""
        if not _valid_label(workflow):
            raise CoreError("invalid_request")
        report = self.report(workflow)["workflows"]
        if not report:
            return None
        strategies = report[0]["strategies"]
        eligible = [
            item
            for item in strategies
            if item["observations"] >= MIN_PER_STRATEGY and item["helpful"] + item["unhelpful"] + item["corrected"] >= MIN_PER_STRATEGY
        ]
        if len(eligible) < MIN_STRATEGIES or sum(item["observations"] for item in eligible) < MIN_TOTAL:
            return None
        ranked = sorted(
            eligible,
            key=lambda item: (item["confidence_floor"] if item["confidence_floor"] is not None else -1, item["observations"], item["strategy"]),
            reverse=True,
        )
        winner, runner_up = ranked[0], ranked[1]
        if (
            winner["confidence_floor"] is None
            or runner_up["confidence_floor"] is None
            or winner["confidence_floor"] <= runner_up["confidence_floor"]
        ):
            return None
        return {
            "workflow": workflow,
            "recommended_strategy": winner["strategy"],
            "observations": winner["observations"],
            "confidence_floor": winner["confidence_floor"],
            "compared_with": runner_up["strategy"],
            "advisory_only": True,
            "requires_owner_approval": True,
        }
