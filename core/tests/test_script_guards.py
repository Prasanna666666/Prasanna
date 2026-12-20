"""Guards in the release and status scripts: a failed check must fail, never print a pass (audit, scripts/)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core" / "src"))


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_contract_merge_that_does_not_match_fails_even_under_python_O(monkeypatch):
    from atlas_core import contracts

    release = _load("verify_release_slice_under_test", "verify_release_slice.py")
    monkeypatch.setattr(contracts, "build_1_1", lambda base, delta: {"not": "the release"})
    with pytest.raises(RuntimeError, match="does not reproduce"):
        release._verify_contract_merge()


def test_requirements_update_refuses_when_the_counts_block_is_missing(tmp_path, monkeypatch):
    status = _load("requirements_status_under_test", "requirements_status.py")
    doc = tmp_path / "REQUIREMENTS.md"
    doc.write_text("# Requirements\n\nNo counts block here.\n", encoding="utf-8")
    monkeypatch.setattr(status, "DOC", doc)
    assert status.main(["--update"]) == 1
    assert doc.read_text(encoding="utf-8") == "# Requirements\n\nNo counts block here.\n"


def test_test_inventory_refuses_to_print_zero_for_a_collection_error(tmp_path, monkeypatch):
    inventory = _load("test_inventory_under_test", "test-inventory.py")
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "test_broken.py").write_text("def test_x(:\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(inventory, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="collection failed"):
        inventory.collect("pkg", sys.executable)
