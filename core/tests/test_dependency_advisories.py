"""The CI dependency audit ignores one Pillow advisory, GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940), because Atlas never uses the affected
part: ImageMath's integer divide and modulo. This test keeps that true. If any Atlas module mentions ImageMath, the ignore no longer
holds and must be removed (DECISIONS.md, 22 Dec 2026)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("core/src", "core/tools", "core/client", "kit/src")
IGNORED = "GHSA-rr9w-vmjp-9cg9"


def test_no_atlas_module_uses_pillow_imagemath():
    users = [
        str(path.relative_to(ROOT))
        for folder in SCANNED
        for path in (ROOT / folder).rglob("*.py")
        if re.search(r"\bImageMath\b|PIL\.ImageMath|lambda_eval|unsafe_eval", path.read_text(encoding="utf-8"))
    ]
    assert users == []


def test_the_ci_audit_ignores_only_that_one_advisory():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.findall(r"--ignore-vuln\s+(\S+)", workflow) == [IGNORED]
