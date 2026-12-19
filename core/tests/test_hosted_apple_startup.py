import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_hosted_startup_diagnostic_reports_fixed_milestones_not_worker_output():
    script = runpy.run_path(str(ROOT / "tools" / "hosted_apple_startup.py"))
    summarize = script["startup_result"]
    assert summarize(b"private-path\n", -6) == {"phase": "before interpreter", "exit": -6}
    assert summarize(b"interpreter\nimports\nprivate-path\n", 1) == {"phase": "imports", "exit": 1}
    assert summarize(b"interpreter\nimports\nattested\n", 0) == {"phase": "attested", "exit": 0}
