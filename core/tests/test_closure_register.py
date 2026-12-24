"""The closure register keeps an independent sign-off only while its row and cited files are unchanged (R6 P1).
Synthetic rows and files only; the real register is not touched."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import closure_register as cr  # noqa: E402

REAL_SHA = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def _repo(tmp_path, notes="Synthetic note."):
    (tmp_path / "core" / "tests").mkdir(parents=True)
    (tmp_path / "core" / "src" / "atlas_core").mkdir(parents=True)
    (tmp_path / "receipt.txt").write_text("synthetic receipt\n", encoding="utf-8")
    (tmp_path / "core" / "tests" / "test_x.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    (tmp_path / "core" / "src" / "atlas_core" / "x.py").write_text("X = 1\n", encoding="utf-8")
    doc = tmp_path / "REQUIREMENTS.md"
    doc.write_text(
        "| ID | Category | Requirement | Source | Status | Evidence | Notes |\n"
        "|---|---|---|---|---|---|---|\n"
        f"| SYN-01 | Test | Synthetic requirement. | Test | Built | `core/tests/test_x.py` code: `core/src/atlas_core/x.py` | {notes} |\n",
        encoding="utf-8",
    )
    return doc


def _signoff(tmp_path, root, doc):
    row = cr.rs.rows(doc.read_text(encoding="utf-8"))[0]
    return {
        "SYN-01": {
            "reviewer": "Synthetic Reviewer",
            "date": "2026-12-22",
            "reviewed_sha": REAL_SHA,
            "test_receipt": "receipt.txt",
            "fingerprint": cr.fingerprint(row, root),
        }
    }


def test_no_signoff_means_not_accepted(tmp_path):
    doc = _repo(tmp_path)
    text = cr.build({}, tmp_path, doc)
    assert "not accepted" in text and "0 of 1 accepted; 1 pending." in text


def test_an_accepted_row_survives_regeneration_and_check(tmp_path):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    text = cr.build(signoffs, tmp_path, doc)
    assert "accepted by Synthetic Reviewer on 2026-12-22" in text and "1 of 1 accepted; 0 pending." in text
    assert cr.build(signoffs, tmp_path, doc) == text  # regeneration is stable and does not erase the sign-off


def test_a_changed_cited_file_makes_the_signoff_stale_not_accepted(tmp_path):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    (tmp_path / "core" / "src" / "atlas_core" / "x.py").write_text("X = 2\n", encoding="utf-8")
    text = cr.build(signoffs, tmp_path, doc)
    assert "STALE" in text and "accepted by" not in text and "0 of 1 accepted; 1 pending." in text


def test_a_changed_requirement_row_makes_the_signoff_stale(tmp_path):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    doc.write_text(doc.read_text(encoding="utf-8").replace("Synthetic note.", "A changed note."), encoding="utf-8")
    assert "STALE" in cr.build(signoffs, tmp_path, doc)


def test_a_missing_cited_file_changes_the_fingerprint(tmp_path):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    (tmp_path / "core" / "src" / "atlas_core" / "x.py").unlink()
    assert "STALE" in cr.build(signoffs, tmp_path, doc)


def test_notes_are_not_truncated(tmp_path):
    long = "word " * 200
    doc = _repo(tmp_path, notes=long.strip())
    assert long.strip() in cr.build({}, tmp_path, doc)


def test_signoffs_are_read_from_the_durable_file(tmp_path):
    path = tmp_path / "signoffs.json"
    assert cr.load_signoffs(path) == {}
    path.write_text(json.dumps({"accepted": {"SYN-01": {"reviewer": "R", "date": "2026-12-22", "fingerprint": "f"}}}), encoding="utf-8")
    assert cr.load_signoffs(path)["SYN-01"]["reviewer"] == "R"


@pytest.mark.parametrize("status", ["Built", "Partly built", "Blocked"])
def test_the_status_is_shown_as_recorded(tmp_path, status):
    doc = _repo(tmp_path)
    doc.write_text(doc.read_text(encoding="utf-8").replace("| Built |", f"| {status} |"), encoding="utf-8")
    assert f"| SYN-01 | Test | {status} |" in cr.build({}, tmp_path, doc)


def test_a_changed_requirement_wording_makes_the_signoff_stale(tmp_path):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    doc.write_text(doc.read_text(encoding="utf-8").replace("Synthetic requirement.", "Synthetic requirement, now edited."), encoding="utf-8")
    assert "STALE" in cr.build(signoffs, tmp_path, doc)


def test_a_changed_source_or_category_makes_the_signoff_stale(tmp_path):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    doc.write_text(doc.read_text(encoding="utf-8").replace("Synthetic requirement. | Test | Built", "Synthetic requirement. | Other | Built"), encoding="utf-8")
    assert "STALE" in cr.build(signoffs, tmp_path, doc)


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"reviewer": " "}, "no reviewer"),
        ({"reviewer": "null"}, "no reviewer"),
        ({"date": "2026-13-45"}, "no valid date"),
        ({"reviewed_sha": ""}, "reviewed commit does not exist"),
        ({"reviewed_sha": "0" * 40}, "reviewed commit does not exist"),
        ({"reviewed_sha": "1234567890abcdef1234567890abcdef12345678"}, "reviewed commit does not exist"),
        ({"test_receipt": ""}, "receipt is not a file in the repository or a PR comment link"),
        ({"test_receipt": "placeholder"}, "receipt is not a file in the repository or a PR comment link"),
        ({"test_receipt": "missing-file.log"}, "receipt is not a file in the repository or a PR comment link"),
    ],
)
def test_an_incomplete_signoff_is_invalid_and_not_counted(tmp_path, change, reason):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    signoffs["SYN-01"].update(change)
    text = cr.build(signoffs, tmp_path, doc)
    assert f"INVALID sign-off ({reason})" in text and "accepted by" not in text and "0 of 1 accepted; 1 pending." in text


def test_a_blocked_row_cannot_be_accepted(tmp_path):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    doc.write_text(doc.read_text(encoding="utf-8").replace("| Built |", "| Blocked |"), encoding="utf-8")
    text = cr.build(signoffs, tmp_path, doc)
    assert "INVALID sign-off (row is not Built with evidence)" in text and "0 of 1 accepted; 1 pending." in text


def test_a_pr_comment_link_is_an_accepted_receipt(tmp_path):
    doc = _repo(tmp_path)
    signoffs = _signoff(tmp_path, tmp_path, doc)
    signoffs["SYN-01"]["test_receipt"] = "https://github.com/Prasanna666666/Prasanna/pull/8#issuecomment-7967761054"
    assert "accepted by Synthetic Reviewer" in cr.build(signoffs, tmp_path, doc)


def test_a_change_to_an_imported_local_module_makes_the_signoff_stale(tmp_path):
    doc = _repo(tmp_path)
    (tmp_path / "core" / "src" / "atlas_core" / "helper.py").write_text("H = 1\n", encoding="utf-8")
    (tmp_path / "core" / "src" / "atlas_core" / "x.py").write_text("import atlas_core.helper\nX = 1\n", encoding="utf-8")
    signoffs = _signoff(tmp_path, tmp_path, doc)
    (tmp_path / "core" / "src" / "atlas_core" / "helper.py").write_text("H = 2\n", encoding="utf-8")
    assert "STALE" in cr.build(signoffs, tmp_path, doc)


def test_a_change_to_a_relatively_imported_module_makes_the_signoff_stale(tmp_path):
    # R10 finding: `from . import x` and `from .x import y` must count as dependencies (they were missed by a regex scan).
    doc = _repo(tmp_path)
    package = tmp_path / "core" / "src" / "atlas_core"
    (package / "helper.py").write_text("H = 1\n", encoding="utf-8")
    (package / "other.py").write_text("O = 1\n", encoding="utf-8")
    (package / "x.py").write_text("from . import helper\nfrom .other import O\nX = 1\n", encoding="utf-8")
    signoffs = _signoff(tmp_path, tmp_path, doc)
    (package / "helper.py").write_text("H = 2\n", encoding="utf-8")
    assert "STALE" in cr.build(signoffs, tmp_path, doc)


def test_a_relatively_imported_module_is_in_the_dependency_set(tmp_path):
    _repo(tmp_path)
    package = tmp_path / "core" / "src" / "atlas_core"
    (package / "helper.py").write_text("H = 1\n", encoding="utf-8")
    (package / "x.py").write_text("from .helper import H\n", encoding="utf-8")
    assert "core/src/atlas_core/helper.py" in cr.dependencies("core/src/atlas_core/x.py", tmp_path)


def test_live_view_excludes_retired_rows_and_counts_only_active_feature_scenarios(tmp_path):
    doc = _repo(tmp_path)
    doc.write_text(doc.read_text().replace("SYN-01", "UC-001") + "| UC-002 | Test | Retired. | Test | Dropped |  | Superseded. |\n")
    scenarios = tmp_path / "docs/genesis/USE_CASE_REGISTER.md"
    scenarios.parent.mkdir(parents=True)
    scenarios.write_text("| UC-001 | Active | Example |\n| UC-002 | Retired | Example |\n")
    text = cr.build({}, tmp_path, doc)
    assert "**Requirements:** 0 of 1 accepted; 1 pending." in text
    assert "**Features:** 0 of 1 accepted within their recorded scope; 1 pending." in text
    assert "| UC-002 |" not in text
