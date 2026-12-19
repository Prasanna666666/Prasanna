"""Portable checks of the no-input hosted probe; no native startup claim."""

import runpy
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("code", "label"),
    [
        (34, "embedded Python initialization failed"),
        (43, "service temp write not denied"),
        (45, None),
        (-6, "worker terminated before confirmed readiness"),
        (0, "worker exited without confirmed readiness"),
    ],
)
def test_empty_probe_classifies_only_fixed_statuses(monkeypatch, code, label):
    probe = runpy.run_path(str(ROOT / "core/tools/hosted_document_reader.py"))["_empty_startup"]

    def fake_run(command, **kwargs):
        assert len(command) == 1
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["stderr"] == subprocess.DEVNULL
        assert "input" not in kwargs
        assert kwargs["timeout"] == 10
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert probe(Path("/candidate/AtlasReaderWorker")) == label
