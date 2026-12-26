"""Offline selected-model preflight on an Apple Silicon Mac; never changes the active model store."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import re
import secrets
import sys
import tempfile
from pathlib import Path
from statistics import median
from typing import Any

from harness import SET_FILE, run, set_sha256

from atlas_core.errors import CoreError
from atlas_core.intelligence import Gateway, Router, RuntimeFailure
from atlas_core.isolated import IsolatedEngine
from atlas_core.mlx_runtime import MlxRuntime
from atlas_core.model_pack import install_fresh_model_pack
from atlas_core.models import Manifest, ModelRejected, ModelStore
from atlas_core.sandbox import SandboxUnavailable, WorkerReadScope

FROZEN_SET = "bb2984d427c1ecf44d7b3fefa000680ea2cdd350f9b4c3d447895a5f51c5b292"
RELEASE_PROFILE = "apple_silicon_strict_mlx"
MAX_OCR_REPORT_BYTES = 65_536
MAX_OCR_FIXTURES = 128


def run_selected(pack: Path, public_key: Path, model_id: str) -> dict[str, Any]:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return {"status": "unavailable", "reason": "requires_apple_silicon"}
    if set_sha256() != FROZEN_SET:
        return {"status": "unavailable", "reason": "dataset_changed"}
    try:
        with tempfile.TemporaryDirectory(prefix="atlas-model-preflight-") as work:
            scratch = Path(work)
            key = secrets.token_bytes(32)
            install_fresh_model_pack(pack, scratch, public_key, key)
            return _evaluate(scratch / "models", public_key, model_id, key)
    except (OSError, ValueError, ModelRejected, RuntimeFailure, CoreError, SandboxUnavailable):
        return {"status": "unavailable", "reason": "preflight_refused"}


def _evaluate(root: Path, public_key: Path, model_id: str, record_key: bytes) -> dict[str, Any]:
    manifest = Manifest.from_files(root, public_key)
    selected = manifest.get(model_id)
    if selected.role != "primary" or selected.runtime != "mlx":
        return {"status": "unavailable", "reason": "not_mlx_primary"}
    observations: list[dict[str, Any]] = []
    worker = IsolatedEngine("mlx", owner_scope=WorkerReadScope(str(root.parent.resolve())), strict_mlx_candidate=True)
    progress, loads = worker.completed_streams, worker.successful_loads

    def observe(observation: dict[str, Any]) -> None:
        nonlocal progress, loads
        fresh = worker.completed_streams > progress
        rows = worker.last_resources if fresh else {}
        progress = worker.completed_streams
        load = worker.successful_loads > loads
        loads = worker.successful_loads
        observations.append(
            {
                **observation,
                "resources": rows,
                "launcher_confined": fresh and worker.network_denied == "launcher",
                "model_start": ("cold" if load else "warm") if fresh else "not_observed",
            }
        )

    try:
        gateway = Gateway(ModelStore(root, manifest, record_key), Router([selected]), MlxRuntime(worker))
        report = run(SET_FILE, gateway=gateway, observe=observe, selected_model_oracle=True)
    finally:
        worker.close()
    identity = (selected.model_id, selected.role, selected.runtime)
    executed = [case for case in observations if case["model_called"]]
    verified = [case for case in executed if case["model_identities"] == [identity] and case["launcher_confined"]]
    return {
        "status": "measured" if executed and len(verified) == len(executed) else "incomplete",
        "worker_profile": RELEASE_PROFILE,
        "launcher_confined_case_count": len(verified),
        "model_id": selected.model_id,
        "manifest_sha256": hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest(),
        "upstream_revision": selected.upstream_revision,
        "quantisation": selected.quantisation,
        "case_timing": "task completion only; includes pipeline and cold model load if needed",
        "cases": observations,
        "completion_latency_ms": _completion_quantiles(verified),
        "resource_coverage": _resource_coverage(verified),
        "language_evidence": _language_evidence(report),
        "first_useful_output": _first_useful_summary(verified),
        "proves_promotion": False,
        "frozen_diagnostics": report,
    }


def _quantiles(elapsed: list[float]) -> dict[str, float]:
    if not elapsed:
        return {}
    order = sorted(elapsed)
    return {f"p{value}": round(order[math.ceil(value * len(order) / 100) - 1], 3) for value in (50, 95, 99)}


def _completion_quantiles(executed: list[dict[str, Any]]) -> dict[str, float]:
    return _quantiles([row["elapsed_ms"] for row in executed if math.isfinite(row["elapsed_ms"]) and row["elapsed_ms"] > 0])


def _first_useful_summary(executed: list[dict[str, Any]]) -> dict[str, Any]:
    """Separately expose unmeasurable cases instead of replacing them with raw generation latency."""
    groups: dict[str, dict[str, Any]] = {}
    for mode in ("warm", "cold"):
        eligible = [row for row in executed if row.get("model_start") == mode]
        elapsed = [row["first_useful_ms"] for row in eligible if row.get("first_useful_ms") is not None]
        groups[mode] = {"observed_cases": len(eligible), "useful_cases": len(elapsed), "latency_ms": _quantiles(elapsed)}
    return {
        "scope": "accepted request to first verified, useful Core answer; not macOS UI or token latency",
        "model_calls_without_timing_class": len(executed) - sum(g["observed_cases"] for g in groups.values()),
        **groups,
    }


def _resource_coverage(cases: list[dict[str, Any]]) -> dict[str, Any]:
    recorded = [row["resources"] for row in cases if row["resources"].get("process_peak_bytes") and row["resources"].get("mlx_peak_bytes")]
    return {
        "model_calls": len(cases),
        "calls_with_process_and_mlx_peak": len(recorded),
        "peak_process_bytes": max((r["process_peak_bytes"] for r in recorded), default=None),
        "peak_mlx_bytes": max((r["mlx_peak_bytes"] for r in recorded), default=None),
        "calls_above_reported_working_set": sum(
            row["mlx_peak_bytes"] > row["recommended_working_set_bytes"] for row in recorded if "recommended_working_set_bytes" in row
        ),
        "calls_with_reported_working_set": sum("recommended_working_set_bytes" in row for row in recorded),
        "scope": "worker high-water marks; not whole-Mac memory or an activation verdict",
    }


def _read_ocr_metrics(path: Path) -> tuple[str, str, dict[str, dict[str, int]]]:
    with path.open("rb") as stream:
        content = stream.read(MAX_OCR_REPORT_BYTES + 1)
    if len(content) > MAX_OCR_REPORT_BYTES:
        raise ValueError("invalid OCR evidence")
    raw = json.loads(content)
    if not isinstance(raw, dict) or set(raw) != {"fixture_sha256", "by_language"}:
        raise ValueError("invalid OCR evidence")
    groups = raw["by_language"]
    if not isinstance(raw["fixture_sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", raw["fixture_sha256"]) or not isinstance(groups, dict):
        raise ValueError("invalid OCR evidence")
    required = {"cases", "exact", "unsupported", "unconfirmed"}
    for language, counts in groups.items():
        if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8}){0,3}", language) or not isinstance(counts, dict) or set(counts) != required:
            raise ValueError("invalid OCR evidence")
        if any(type(n) is not int or n < 0 for n in counts.values()) or not 1 <= counts["cases"] <= MAX_OCR_FIXTURES:
            raise ValueError("invalid OCR evidence")
        if sum(counts[field] for field in required - {"cases"}) > counts["cases"]:
            raise ValueError("invalid OCR evidence")
    if not 1 <= sum(counts["cases"] for counts in groups.values()) <= MAX_OCR_FIXTURES:
        raise ValueError("invalid OCR evidence")
    return raw["fixture_sha256"], hashlib.sha256(content).hexdigest(), groups


def _language_evidence(report: dict[str, Any], ocr: dict[str, dict[str, int]] | None = None) -> dict[str, Any]:
    indexed = report["retrieval_quality"]["by_language"]
    answers = report["answer_quality"]["by_language"]
    readers = report.get("reader_quality", {}).get("by_language", {})
    languages = set(report["set"]["languages"]) | set(ocr or {})
    return {
        language: {
            **({"frozen_readers": readers.get(language)} if readers else {}),
            "frozen_indexed_text": indexed.get(language),
            "frozen_answer_pipeline": answers.get(language),
            "native_ocr": {tag: counts for tag, counts in (ocr or {}).items() if tag == language or tag.split("-")[0] == language} or "not_measured",
            "native_connectors": "not_measured",
            "support": "not_established",
        }
        for language in sorted(languages)
    }


def _comparable_cases(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if report["status"] != "measured" or report.get("worker_profile") != RELEASE_PROFILE or report["frozen_diagnostics"]["set"]["sha256"] != FROZEN_SET:
        return {}
    rows = report["cases"]
    by_id = {row["id"]: row for row in rows}
    return by_id if len(rows) == len(by_id) else {}


def compare(base: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Only compare paired measurements produced by this invocation, on the same host and corpus."""
    before, after = _comparable_cases(base), _comparable_cases(candidate)
    if not before or before.keys() != after.keys():
        return {"status": "incomparable"}
    elapsed = []
    outcomes = []
    for case_id, row in before.items():
        next_row = after[case_id]
        if row["model_called"] != next_row["model_called"]:
            return {"status": "incomparable"}
        if row["outcome"] != next_row["outcome"]:
            outcomes.append({"id": case_id, "before": row["outcome"], "after": next_row["outcome"]})
        if row["model_called"]:
            start, end = row["elapsed_ms"], next_row["elapsed_ms"]
            if not (math.isfinite(start) and math.isfinite(end) and start > 0 and end > 0):
                return {"status": "incomparable"}
            elapsed.append(end - start)
    if not elapsed:
        return {"status": "incomparable"}
    return {
        "status": "compared",
        "matching_model_case_count": len(elapsed),
        "median_task_completion_delta_ms": round(median(elapsed), 3),
        "outcome_changes": outcomes,
        "promotes_default": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path)
    parser.add_argument("public_key", type=Path, help="trusted offline release public key, not one from the model pack")
    parser.add_argument("model_id")
    parser.add_argument("--baseline-pack", type=Path)
    parser.add_argument("--ocr-report", type=Path, help="optional language counts from the offline AtlasOCRCheck utility")
    parser.add_argument("--baseline-model-id")
    args = parser.parse_args()
    try:
        ocr = _read_ocr_metrics(args.ocr_report) if args.ocr_report else None
    except (OSError, ValueError):
        parser.error("could not read a valid offline OCR report")

    def read_pack(pack: Path, model: str) -> dict[str, Any]:
        result = run_selected(pack, args.public_key, model)
        if "frozen_diagnostics" in result and ocr:
            fixture_digest, report_digest, groups = ocr
            result["language_evidence"] = _language_evidence(result["frozen_diagnostics"], groups)
            result["ocr_evidence_identity"] = {"fixture_sha256": fixture_digest, "report_sha256": report_digest}
        return result

    if (args.baseline_pack is None) != (args.baseline_model_id is None):
        parser.error("provide both --baseline-pack and --baseline-model-id")
    if args.baseline_pack is not None:
        baseline = read_pack(args.baseline_pack, args.baseline_model_id)
        candidate = read_pack(args.pack, args.model_id)
        comparison = compare(baseline, candidate)
        print(json.dumps({"baseline": baseline, "candidate": candidate, "comparison": comparison}, ensure_ascii=False))
        return 0 if comparison["status"] == "compared" else 1
    report = read_pack(args.pack, args.model_id)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "measured" else 1


if __name__ == "__main__":
    sys.exit(main())
