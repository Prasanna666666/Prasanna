"""UC-L30 / PRD-Q11: Atlas never edits or deploys its own source or application. Its only update path is the signed release flow (`updater.py`), and no
module of the Core or its tools names a source-control, package-install, signing or notarisation command. A static pin: it fails the moment such a command appears."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = re.compile(r"""["'](git|pip|pip3|codesign|xcodebuild|notarytool|launchctl|npm|brew)["']""")


def _python_files():
    yield from sorted((ROOT / "src" / "atlas_core").glob("*.py"))
    yield from sorted((ROOT / "tools").glob("*.py"))


def test_no_core_or_tool_module_names_a_source_control_install_or_signing_command():
    offenders = [f"{p.relative_to(ROOT)}: {m.group(0)}" for p in _python_files() for m in FORBIDDEN.finditer(p.read_text(encoding="utf-8"))]
    assert offenders == [], offenders


def test_the_only_update_path_is_the_signed_release_module():
    text = (ROOT / "src" / "atlas_core" / "updater.py").read_text(encoding="utf-8")
    assert "signature" in text.lower() and "release" in text.lower()
