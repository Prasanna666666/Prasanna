"""The browser worker never inherits a caller's PYTHONPATH: it gets only this package's parent directory."""

from __future__ import annotations

from pathlib import Path

import pytest

import atlas_core.browser_engine as browser_engine


class _Captured(Exception):
    pass


def test_worker_environment_ignores_a_hostile_pythonpath(monkeypatch, tmp_path):
    evil = tmp_path / "evil"
    evil.mkdir()
    monkeypatch.setenv("PYTHONPATH", str(evil))
    seen = {}

    def fake_popen(argv, **kwargs):
        seen["env"] = kwargs["env"]
        raise _Captured

    monkeypatch.setattr(browser_engine.subprocess, "Popen", fake_popen)
    with pytest.raises(_Captured):
        browser_engine.WorkerBrowser(["example.org"])
    env = seen["env"]
    assert env["PYTHONPATH"] == str(Path(browser_engine.__file__).resolve().parent.parent)
    assert str(evil) not in env["PYTHONPATH"]
    assert "PYTHONPATH" not in browser_engine.SAFE_ENV
