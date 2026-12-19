import runpy
from pathlib import Path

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
