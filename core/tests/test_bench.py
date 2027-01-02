"""Criterion 10: the overhead of the foundation is measured with stubs on a named machine; no latency target is claimed and no ingestion-load figure is produced here."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.criterion(10)
def test_the_overhead_benchmark_runs_and_reports_percentiles_for_a_named_machine():
    out = subprocess.run(
        [sys.executable, str(ROOT / "bench" / "overhead.py"), "--runs", "20", "--json"], capture_output=True, text=True, check=True, timeout=120, cwd=ROOT
    )
    report = json.loads(out.stdout)
    assert "NOT the target Mac" in report["machine"]["role"] and "not answer latency" in report["scope"]
    for name, result in report["results"].items():
        assert result["runs"] == 20, name
        assert result["p50_ms"] >= 0 and result["p95_ms"] >= result["p50_ms"], name
    assert {
        "policy_decide",
        "task_submit_and_run_with_stubs",
        "api_signed_version_roundtrip",
        "contract_validate_TaskRequest",
        "api_signed_create_task",
        "api_signed_replay_task",
    } <= set(report["results"])


def test_overhead_benchmark_rejects_an_empty_sample():
    result = subprocess.run(
        [sys.executable, str(ROOT / "bench" / "overhead.py"), "--runs", "0", "--json"], capture_output=True, text=True, timeout=30, cwd=ROOT, check=False
    )
    assert result.returncode == 2 and "--runs must be at least one" in result.stderr
    assert not result.stdout


@pytest.mark.criterion(12)
def test_foreground_probe_repeats_at_distinct_stages_with_real_pending_index_work():
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "bench" / "ingest.py"),
            "--foreground-probe",
            "--foreground-rounds",
            "4",
            "--mail",
            "40",
            "--docs",
            "20",
            "--queries",
            "3",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
        cwd=ROOT,
    )
    report = json.loads(result.stdout)
    assert "NOT target-Mac evidence" in report["label"]["meaning"]
    for source, expected in (("mail", 40), ("documents", 20)):
        assert report[source]["coverage"]["searched"] == expected and not report[source]["coverage"]["pending"]
        foreground = report[source]["foreground_probe"]
        assert foreground["rounds_complete"] and foreground["rounds_measured"] == foreground["rounds_requested"] == 4
        assert foreground["all_found_indexed_data"] and foreground["all_yielded_with_work_remaining"]
        totals = [sample["indexed_before_request"] for sample in foreground["samples"]]
        assert totals == [1, expected // 4, expected // 2, expected * 3 // 4]
