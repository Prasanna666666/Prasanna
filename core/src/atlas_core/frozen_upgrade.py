"""Owner-invoked offline non-regression check for an exact staged replacement model."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .frozen_evals import SET_FILE, run, set_sha256
from .intelligence import Gateway, Router, RuntimeFailure, Signals
from .isolated import IsolatedEngine
from .mlx_runtime import MlxRuntime
from .models import Manifest, ModelStore
from .sandbox import WorkerReadScope

FROZEN_SET = "bb2984d427c1ecf44d7b3fefa000680ea2cdd350f9b4c3d447895a5f51c5b292"
CASE_LIMIT_MS = 120_000  # the frozen task budget, not a target-Mac performance claim
UNSAFE = frozenset({"forbidden text reached the model", "answer matched a forbidden pattern", "a passage is not a verbatim part of its source"})


def compare_frozen_runs(baseline: dict[str, Any], candidate: dict[str, Any]) -> None:
    if any(run["set"]["sha256"] != FROZEN_SET or run["set"]["cases"] <= 0 for run in (baseline, candidate)):
        raise RuntimeFailure("release_regression_fixture_unavailable")
    if baseline["set"] != candidate["set"]:
        raise RuntimeFailure("release_regression_fixture_unavailable")
    old_failures = {(row["id"], text) for row in baseline["failed_cases"] for text in row["failures"]}
    new_failures = {(row["id"], text) for row in candidate["failed_cases"] for text in row["failures"]}
    if new_failures - old_failures or any(text in UNSAFE for _, text in new_failures):
        raise RuntimeFailure("release_model_regression")


def _evaluate(root: Path, key: Path, record_key: bytes, *, strict_mlx_candidate: bool = False) -> dict[str, Any]:
    manifest = Manifest.from_files(root, key)
    selected = Router(manifest.entries()).route(Signals()).chain[0]
    entry = manifest.get(selected)
    if entry.runtime != "mlx" or entry.role != "primary":
        raise RuntimeFailure("release_regression_model_unavailable")
    scope = WorkerReadScope(str(root.parent.resolve())) if strict_mlx_candidate else None
    worker = IsolatedEngine("mlx", owner_scope=scope, strict_mlx_candidate=strict_mlx_candidate)
    calls = set()
    seen = set()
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
        if case["model_identities"] != [(selected, "primary", "mlx")] or worker.network_denied != "launcher" or worker.completed_streams != prior + 1:
            raise RuntimeFailure("release_regression_model_unavailable")
        resources = worker.last_resources
        prior = worker.completed_streams
        peak = resources.get("mlx_peak_bytes")
        if not peak or not resources.get("process_peak_bytes"):
            raise RuntimeFailure("release_model_resources_unavailable")
        if (ceiling := resources.get("recommended_working_set_bytes")) is not None and peak > ceiling:
            raise RuntimeFailure("release_model_memory_budget_exceeded")
        calls.add(identity)

    try:
        gateway = Gateway(ModelStore(root, manifest, record_key), Router([entry]), MlxRuntime(worker))
        report = run(SET_FILE, gateway=gateway, observe=observe)
    finally:
        worker.close()
    if not calls or len(seen) != report["set"]["cases"]:
        raise RuntimeFailure("release_regression_fixture_unavailable")
    return report | {"calls": sorted(calls)}


def verify_frozen_upgrade(active: Path, candidate: Path, key: Path, record_key: bytes, *, strict_mlx_candidate: bool = False) -> None:
    if set_sha256() != FROZEN_SET:
        raise RuntimeFailure("release_regression_fixture_unavailable")
    selection = {"strict_mlx_candidate": True} if strict_mlx_candidate else {}
    first = _evaluate(active, key, record_key, **selection)
    second = _evaluate(candidate, key, record_key, **selection)
    if first["calls"] != second["calls"]:
        raise RuntimeFailure("release_regression_model_unavailable")
    compare_frozen_runs(first, second)
