import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def test_hosted_startup_diagnostic_reports_fixed_milestones_not_worker_output():
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    summarize = script["startup_result"]
    assert summarize(b"private-path\n", -6) == {"phase": "before interpreter", "exit": -6}
    assert summarize(b"interpreter\nimports\nprivate-path\n", 1) == {"phase": "imports", "exit": 1}
    assert summarize(b"interpreter\nimports\nattested\n", 0) == {"phase": "attested", "exit": 0}


def test_gathering_boot_diagnostics_never_replaces_the_existing_policy():
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    baseline = '(deny network*)(deny file-write*)(allow process-exec* (literal "synthetic-python"))'
    checked = script["paired_policies"](
        baseline,
        '(deny file-read-data)(allow file-read-data (literal "public-runtime"))(deny process-exec*)',
        '(allow sysctl-read (sysctl-name "hw.ncpu"))(allow mach-lookup)',
    )
    assert checked["compatibility_control"] == baseline
    assert all(value.startswith(baseline) for value in checked.values())
    assert checked["plus_document_read_boundary"][len(baseline) :] == ('(deny file-read-data)(allow file-read-data (literal "public-runtime"))')
    assert checked["plus_no_mach_lookup"][len(baseline) :] == "(deny mach-lookup)"
    assert checked["plus_cpu_system_read_boundary"][len(baseline) :] == '(deny sysctl-read)(allow sysctl-read (sysctl-name "hw.ncpu"))'


def test_document_control_variants_only_read_public_system_or_the_running_runtime(monkeypatch, tmp_path):
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    controls = script["document_public_startup_controls"]
    calls = []

    def record(*, exact_files=(), public_roots=()):
        calls.append((exact_files, public_roots))
        return {"phase": "before interpreter", "exit": -6}

    monkeypatch.setitem(controls.__globals__, "document_startup", record)
    monkeypatch.setattr(controls.__globals__["sys"], "prefix", str(tmp_path / "synthetic-runtime"))
    monkeypatch.setattr(controls.__globals__["sys"], "base_prefix", str(tmp_path / "synthetic-runtime"))
    evidence = controls()
    expected_controls = 4
    assert len(evidence) == len(calls) == expected_controls
    assert calls[2] == ((), (str(tmp_path / "synthetic-runtime"),))
    assert set(calls[3][0]) == {"/dev/random", "/dev/urandom"}
    assert set(calls[3][1]) == set(calls[0][1] + calls[1][1] + calls[2][1])
    assert all("/" not in paths for _, paths in calls)


def test_early_signal_reports_only_sanitized_synthetic_child_diagnostics(monkeypatch, tmp_path):
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    seen = []

    def result(root, pid, started):
        seen.append((root, pid, started))
        return "DYLD/5"

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setitem(
        sys.modules,
        "native_crash_summary",
        SimpleNamespace(recent_startup_denials=lambda pid: "file-read-data", recent_termination=result),
    )
    child = SimpleNamespace(pid=4321, returncode=-6, communicate=lambda **_: (b"", b"dyld[4321]: /synthetic/path"))
    assert script["finish"](child, 123.0) == {
        "phase": "before interpreter",
        "exit": -6,
        "stderr_category": "dynamic loader",
        "public_denial_summary": "file-read-data",
        "termination_category": "DYLD/5",
    }
    assert seen == [(tmp_path / "Library" / "Logs" / "DiagnosticReports", 4321, 123.0)]
    child.communicate = lambda **_: (b"interpreter\n", b"private text")
    assert script["finish"](child, 123.0)["stderr_category"] == "unclassified stderr"
    assert len(seen) == 1
