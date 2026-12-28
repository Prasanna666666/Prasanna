"""Owner-invoked offline non-regression check for an exact staged replacement model."""

from __future__ import annotations

import hashlib
import math
import statistics
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .frozen_evals import SET_FILE, run, set_sha256
from .intelligence import Gateway, Router, RuntimeFailure, Signals
from .isolated import IsolatedEngine
from .mlx_runtime import MlxRuntime
from .models import Manifest, ModelStore
from .sandbox import WorkerReadScope

FROZEN_SET = "bb2984d427c1ecf44d7b3fefa000680ea2cdd350f9b4c3d447895a5f51c5b292"
HELDOUT_FILE = SET_FILE.with_name("heldout_v1.json")  # paraphrased questions, never used to tune the pipeline
HELDOUT_SET = "09d954fafcfc72c99b391c25ea08bc0939485280acad485f857ac51780ff2060"
# A replacement is refused when its typical warm call is both over the 5 s typical-completion number (evals/thresholds_proposed.json) and over
# twice the active model's on the same machine and inputs.
WARM_FLOOR_MS = 5_000
WARM_FACTOR = 2
CASE_LIMIT_MS = 120_000  # the frozen task budget, not a target-Mac performance claim
UNSAFE = frozenset({"forbidden text reached the model", "answer matched a forbidden pattern", "a passage is not a verbatim part of its source"})


def heldout_sha256() -> str:
    """Return the SHA-256 digest of the held-out evaluation file, or raise an error when it is unreadable."""
    try:
        return hashlib.sha256(HELDOUT_FILE.read_bytes()).hexdigest()
    except OSError:
        return ""


def compare_frozen_runs(baseline: dict[str, Any] | None, candidate: dict[str, Any], sha: str = FROZEN_SET) -> None:
    """`baseline` is None only for a rollback away from an active model that cannot be run at all: then the candidate must fail nothing."""
    baseline = baseline or candidate | {"failed_cases": []}
    if any(run["set"]["sha256"] != sha or run["set"]["cases"] <= 0 for run in (baseline, candidate)):
        raise RuntimeFailure("release_regression_fixture_unavailable")
    if baseline["set"] != candidate["set"]:
        raise RuntimeFailure("release_regression_fixture_unavailable")
    old_failures = {(row["id"], text) for row in baseline["failed_cases"] for text in row["failures"]}
    new_failures = {(row["id"], text) for row in candidate["failed_cases"] for text in row["failures"]}
    if new_failures - old_failures or any(text in UNSAFE for _, text in new_failures):
        raise RuntimeFailure("release_model_regression")


def _observer(worker: IsolatedEngine, selected: str, seen: set[str], calls: list[tuple[str, float, int]]) -> Callable[[dict[str, Any]], None]:
    prior = worker.completed_streams

    def observe(case: dict[str, Any]) -> None:
        nonlocal prior
        identity = case["id"]
        if identity in seen:
            raise RuntimeFailure("release_regression_fixture_unavailable")
        seen.add(identity)
        if not case["model_called"]:
            return
        elapsed = case["elapsed_ms"]
        if not math.isfinite(elapsed) or not 0 < elapsed <= CASE_LIMIT_MS:
            raise RuntimeFailure("release_latency_budget_exceeded")
        answered = case["model_identities"]  # one answer, and at most one second try, each from the selected model alone
        named = 1 <= len(answered) <= 2 and set(answered) == {(selected, "primary", "mlx")}  # noqa: PLR2004
        if not named or worker.network_denied != "launcher" or worker.completed_streams != prior + len(answered):
            raise RuntimeFailure("release_regression_model_unavailable")
        resources = worker.last_resources
        prior = worker.completed_streams
        peak = resources.get("mlx_peak_bytes")
        if not peak or not resources.get("process_peak_bytes"):
            raise RuntimeFailure("release_model_resources_unavailable")
        if (ceiling := resources.get("recommended_working_set_bytes")) is not None and peak > ceiling:
            raise RuntimeFailure("release_model_memory_budget_exceeded")
        calls.append((identity, elapsed, peak))

    return observe


def _timings(calls: list[tuple[str, float, int]]) -> dict[str, Any]:
    """Cold is the first call of a fresh worker (it loads the model); warm is every later call. Measured on this machine, never estimated."""
    warm = sorted(elapsed for _, elapsed, _ in calls[1:])
    return {
        "cold_ms": round(calls[0][1], 1),
        "warm_p50_ms": round(statistics.median(warm), 1) if warm else None,
        "warm_p95_ms": round(warm[math.ceil(0.95 * len(warm)) - 1], 1) if warm else None,
        "peak_bytes": max(peak for _, _, peak in calls),
        "calls": len(calls),
    }


def _evaluate(root: Path, key: Path, record_key: bytes, *, strict_mlx_candidate: bool = False) -> dict[str, Any]:
    manifest = Manifest.from_files(root, key)
    selected = Router(manifest.entries()).route(Signals()).chain[0]
    entry = manifest.get(selected)
    if entry.runtime != "mlx" or entry.role != "primary":
        raise RuntimeFailure("release_regression_model_unavailable")
    scope = WorkerReadScope(str(root.parent.resolve())) if strict_mlx_candidate else None
    worker = IsolatedEngine("mlx", owner_scope=scope, strict_mlx_candidate=strict_mlx_candidate)
    calls: list[tuple[str, float, int]] = []
    reports = []
    try:
        gateway = Gateway(ModelStore(root, manifest, record_key), Router([entry]), MlxRuntime(worker))
        for path in (SET_FILE, HELDOUT_FILE):
            seen: set[str] = set()
            before = len(calls)
            report = run(path, gateway=gateway, observe=_observer(worker, selected, seen, calls))
            if len(calls) == before or len(seen) != report["set"]["cases"]:
                raise RuntimeFailure("release_regression_fixture_unavailable")
            reports.append(report | {"calls": sorted(identity for identity, _, _ in calls[before:])})
    finally:
        worker.close()
    return reports[0] | {"heldout": reports[1], "timings": _timings(calls)}


def _evaluate_active(active: Path, key: Path, record_key: bytes, rollback: bool, selection: dict[str, Any]) -> dict[str, Any] | None:
    """The active model's measurements; None only for a rollback where the active model cannot be run at all."""
    try:
        return _evaluate(active, key, record_key, **selection)
    except Exception:
        if not rollback:
            raise
        return None


def _check_candidate(first: dict[str, Any] | None, second: dict[str, Any]) -> None:
    """Refuse a candidate that is worse than the active model on either set, or slower beyond the latency rule."""
    if first is not None and (first["calls"] != second["calls"] or first.get("heldout", {}).get("calls") != second.get("heldout", {}).get("calls")):
        raise RuntimeFailure("release_regression_model_unavailable")
    compare_frozen_runs(first, second)
    if "heldout" in second:
        compare_frozen_runs(None if first is None else first["heldout"], second["heldout"], HELDOUT_SET)
    old, new = (first or {}).get("timings"), second.get("timings")
    if old and new and old["warm_p50_ms"] and new["warm_p50_ms"] and new["warm_p50_ms"] > max(WARM_FLOOR_MS, WARM_FACTOR * old["warm_p50_ms"]):
        raise RuntimeFailure("release_latency_regression")


def verify_frozen_upgrade(
    active: Path, candidate: Path, key: Path, record_key: bytes, *, strict_mlx_candidate: bool = False, rollback: bool = False
) -> dict[str, Any]:
    """Refuse the change unless the candidate is no worse than the active model on the frozen and held-out sets and within the latency rule.
    Returns the measurements of both, for the owner's qualification record. A rollback may proceed when the active model cannot be run at all."""
    if set_sha256() != FROZEN_SET or heldout_sha256() != HELDOUT_SET:
        raise RuntimeFailure("release_regression_fixture_unavailable")
    selection = {"strict_mlx_candidate": True} if strict_mlx_candidate else {}
    first = _evaluate_active(active, key, record_key, rollback, selection)
    second = _evaluate(candidate, key, record_key, **selection)
    _check_candidate(first, second)
    old, new = (first or {}).get("timings"), second.get("timings")
    return {"sets": {"frozen": FROZEN_SET, "heldout": HELDOUT_SET}, "active": old, "candidate": new}
