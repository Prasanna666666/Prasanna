"""Criterion 9: CI artefacts are scanned for personal-content sentinels (the scanner, and that CI runs it)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from conftest import SENTINEL_DOC, SENTINEL_FIN

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "scan_artefacts.py"


def run(*paths: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(TOOL), *map(str, paths)], capture_output=True, text=True, check=False)


@pytest.mark.criterion(9)
def test_the_scanner_passes_clean_artefacts_and_fails_on_any_sentinel_without_printing_it(tmp_path):
    (tmp_path / "ok.log").write_text("1082 passed in 90s\n")
    assert run(tmp_path).returncode == 0
    (tmp_path / "junit.xml").write_text(f"<testcase>{SENTINEL_FIN}</testcase>")
    done = run(tmp_path)
    assert done.returncode == 1 and "junit.xml" in done.stdout and SENTINEL_FIN not in done.stdout + done.stderr


@pytest.mark.criterion(9)
def test_the_scanner_fails_closed_when_there_is_nothing_to_scan(tmp_path):
    assert run(tmp_path / "missing").returncode == 2 and run().returncode == 2


@pytest.mark.criterion(9)
def test_the_ci_core_job_saves_its_artefacts_scans_them_and_uploads_them():
    action = (ROOT.parent / ".github" / "actions" / "core-tests" / "action.yml").read_text()
    assert "tools/scan_artefacts.py" in action and "junit" in action and "upload-artifact" in action
    core = _job("core", "core-failure-paths")
    assert "uses: ./.github/actions/core-tests" in core and "pytest" not in core  # no second, divergent copy of the steps


def _job(name: str, following: str) -> str:
    workflow = (ROOT.parent / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    return workflow.split(f"\n  {name}:\n", 1)[1].split(f"\n  {following}:", 1)[0]


def test_a_known_sentinel_in_a_log_is_caught(tmp_path):
    (tmp_path / "pytest.log").write_text(f"FAILED ... {SENTINEL_DOC}")
    assert run(tmp_path).returncode == 1


def test_the_ci_failure_paths_job_runs_the_core_jobs_own_steps_and_asserts_both_gates():
    """MAC-07: the hosted proof runs the very steps the core job publishes with (the shared action, unchanged), not a copy of them: a failing
    test fails those steps with its report published and read back, and a sentinel log fails them with nothing published."""
    action = (ROOT.parent / ".github" / "actions" / "core-tests" / "action.yml").read_text(encoding="utf-8")
    steps = action.split("\n    - name: ")
    order = [next(n for n in ("Tests", "Scan", "Publish", "Fail") if step.startswith(n)) for step in steps[1:]]
    assert order == ["Tests", "Scan", "Publish", "Fail"]
    tests, scan, publish, final = steps[1:]
    assert "set -o pipefail" in tests and "|| status=$?" in tests and "--junitxml=" in tests
    assert "python tools/scan_artefacts.py" in scan and "continue-on-error" not in scan
    assert "upload-artifact" in publish and "if:" not in publish.split("with:")[0]  # the default success(): never after a failed scan
    assert ".." not in publish and ".." not in action.split("artefacts:", 1)[1].split("outputs:", 1)[0]  # upload-artifact rejects ".." (run 46156119549)
    assert "always()" in final and "exit 1" in final
    job = _job("core-failure-paths", "macos")
    assert job.count("uses: ./.github/actions/core-tests") == 2
    for needle in ('test "${{ steps.a.outcome }}" = "failure"', 'test "${{ steps.a.outputs.published }}" = "success"',
                   "grep -q 'failures=\"1\"' fetched-a/junit-failpath-a.xml", 'test "${{ steps.b.outputs.status }}" = "0"',
                   'test "${{ steps.b.outputs.scan }}" = "failure"', 'test "${{ steps.b.outputs.published }}" != "success"',
                   'test "${{ steps.b.outcome }}" = "failure"', 'test -z "${{ steps.b.outputs.artifact-id }}"',
                   'ARTIFACT_ID: ${{ steps.a.outputs.artifact-id }}', '/artifacts/$ARTIFACT_ID/zip', 'test "$count" = "0"',
                   '?name=core-test-artefacts-failpath-b" --jq .total_count'):  # fmt: skip
        assert needle in job, needle


def test_every_artefact_the_workflow_publishes_is_scanned_first_and_held_back_when_the_scan_fails():
    """S3-C09: every upload in the workflow comes after a sentinel scan of what it publishes and runs only if that scan passed: the core jobs
    through the shared action (the default success() condition), the macOS and phone UI result bundles and the SBOM through an explicit
    `steps.scan.outcome == 'success'` gate. Before this, the UI result bundles were published with `if: always()` and the SBOM unscanned."""
    import yaml

    workflow = yaml.safe_load((ROOT.parent / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    unscanned = []
    for job_name, job in workflow["jobs"].items():
        steps = job.get("steps", [])
        for index, step in enumerate(steps):
            if not str(step.get("uses", "")).startswith("actions/upload-artifact"):
                continue
            name = step.get("with", {}).get("name", "")
            if name.startswith("seeded-") or job_name == "core-failure-paths":
                continue
            scans = [s for s in steps[:index] if "scan_artefacts.py" in str(s.get("run", "")) and s.get("id")]
            gated = bool(scans) and f"steps.{scans[-1]['id']}.outcome == 'success'" in str(step.get("if", ""))
            if not gated:
                unscanned.append(f"{job_name}:{name}")
    assert unscanned == []


def test_app_smoke_keeps_the_raw_launch_log_private_and_scans_the_bundle_before_compression():
    job = _job("app", "security")
    assert "cat /tmp/atlas-app.log" not in job and "ps aux" not in job
    assert job.index("scan_artefacts.py build/Atlas.app") < job.index("ditto -c -k")
    assert "files=(/tmp/atlas-app.log)" in job
    assert "steps.scan_launch.outcome" in job and "steps.scan_bundle.outcome" in job
