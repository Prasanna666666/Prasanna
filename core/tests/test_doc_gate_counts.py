"""The doc gate's count check (owner rule, 22 Dec 2026): undated counts in current docs must match the register."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("doc_gate", ROOT / "scripts" / "doc_gate.py")
doc_gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doc_gate)
EXPECTED = {"total": 225, "in_scope": 209, "Built": 177, "Partly built": 0, "Not built": 0, "Blocked": 32, "Dropped": 16}


def _check(tmp_path, monkeypatch, text):
    doc = tmp_path / "current.md"
    doc.write_text(text, encoding="utf-8")
    monkeypatch.setattr(doc_gate, "tracked", lambda patterns: [doc])
    monkeypatch.setattr(doc_gate, "ROOT", tmp_path)
    return doc_gate.check_counts(EXPECTED)


def test_a_stale_undated_count_is_reported(tmp_path, monkeypatch):
    problems = _check(tmp_path, monkeypatch, "Today there are 219 rows and Built 176.\n")
    assert len(problems) == 2 and all("does not match" in p for p in problems)


def test_matching_counts_and_dated_lines_pass(tmp_path, monkeypatch):
    text = "# Now\n225 rows; Built 177; Blocked: 32\n\n## Snapshot (21 Dec 2026)\nOld: 219 rows, Built 176\n"
    assert _check(tmp_path, monkeypatch, text) == []


def test_limits_and_requirement_ids_are_not_counts(tmp_path, monkeypatch):
    text = "Up to 250 rows per import. Fixed in SEC-06 Built here.\n"
    assert _check(tmp_path, monkeypatch, text) == []
