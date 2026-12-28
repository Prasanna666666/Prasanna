"""The licence gate (scripts/licence_check.py) refuses copyleft and unknown licences and passes the six allowed families.

Synthetic metadata only: no package is installed or read here. The CI security job runs the script itself on the installed set."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("licence_check", ROOT / "scripts" / "licence_check.py")
assert _SPEC is not None and _SPEC.loader is not None
licence_check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(licence_check)
verdict = licence_check.verdict


@pytest.mark.parametrize(
    "declared",
    [
        "MIT",
        "Apache-2.0",
        "Apache-2.0 OR BSD-3-Clause",
        "BSD-3-Clause",
        "BSD-2-Clause",
        "0BSD",
        "MPL-2.0",
        "PSF-2.0",
        "ISC",
        "MIT-CMU",
        "MIT-0",
        "MIT AND BSD-3-Clause",
    ],
)
def test_allowed_families_pass(declared):
    assert verdict("pkg", declared) is None


@pytest.mark.parametrize(
    "declared",
    [
        "GPL-2.0-only",
        "GPL-3.0-or-later",
        "GPLv2",
        "AGPL-3.0-only",
        "SSPL-1.0",
        "MIT AND GPL-3.0-only",
        "GNU General Public License v3 (GPLv3)",
    ],
)
def test_copyleft_is_refused(declared):
    assert verdict("pkg", declared) is not None


def test_lgpl_and_other_unlisted_licences_are_refused_as_not_allowed():
    assert "not on the allow list" in verdict("pkg", "LGPL-2.1-or-later")
    assert verdict("pkg", "GPL-2.0-only") is not None  # copyleft is refused, by its own rule
    # Zlib and CC0 are permissive and allowed since 27 Dec 2026 (numpy): see DECISIONS.md.
    assert verdict("pkg", "Zlib") is None
    assert verdict("pkg", "CC0-1.0") is None


def test_no_declared_licence_is_unknown_and_refused():
    assert verdict("pkg", "") == "no licence declared (unknown)"


def test_classifier_fallback_is_used_when_the_licence_field_is_blank():
    classifiers = ["Programming Language :: Python", "License :: OSI Approved :: MIT License"]
    assert verdict("pkg", "", classifiers) is None
    assert verdict("pkg", "", ["License :: OSI Approved :: Apache Software License"]) is None
    assert verdict("pkg", "", ["License :: OSI Approved :: GNU General Public License v3 (GPLv3)"]) is not None


def test_a_permissive_metadata_licence_does_not_hide_a_bundled_gpl_notice():
    # pillow-heif 1.9.0 declares BSD-3-Clause, but its bundled notice names GPLv2 (libx265).
    bundled = {"pillow_heif-1.9.0.dist-info/licenses/LICENSES_bundled.txt": "License for binary wheels: GPLv2, due to base library licenses."}
    assert verdict("pillow-heif", "BSD-3-Clause", [], bundled) is not None


def test_a_bundled_notice_that_names_no_copyleft_passes():
    bundled = {"pkg-1.0.dist-info/licenses/THIRD_PARTY.txt": "Bundled zlib, licensed under the zlib license."}
    assert verdict("pkg", "MIT", [], bundled) is None


def test_the_reviewed_exception_applies_only_to_its_own_file():
    body = "Secondary License means either the GNU General Public License, Version 2.0"
    own = {"onnxruntime-1.32.0.dist-info/licenses/ThirdPartyNotices.txt": body}
    other = {"onnxruntime-1.32.0.dist-info/licenses/OtherNotices.txt": body}
    assert verdict("onnxruntime", "MIT", [], own) is None
    assert verdict("onnxruntime", "MIT", [], other) is not None
    assert verdict("some-other-package", "MIT", [], own) is not None


def test_the_ci_security_job_runs_the_licence_gate():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "licence_check.py" in workflow


def test_a_metadata_unknown_falls_back_to_the_named_licence():
    assert verdict("pkg", "UNKNOWN", ["License :: OSI Approved :: ISC License (ISCL)"]) is None
    assert verdict("pkg", "UNKNOWN") == "no licence declared (unknown)"
