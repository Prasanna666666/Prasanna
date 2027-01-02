"""The browser worker never inherits a caller's PYTHONPATH: it gets only this package's parent directory."""

from __future__ import annotations

import json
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


def test_worker_gets_a_fresh_private_home_that_is_removed_when_start_fails(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "owner-home"))
    (tmp_path / "owner-home").mkdir()
    (tmp_path / "owner-home" / "secret.txt").write_text("owner data", encoding="utf-8")  # must never be visible to the worker
    seen = {}

    def fake_popen(argv, **kwargs):
        seen["home"] = kwargs["env"]["HOME"]
        raise _Captured

    monkeypatch.setattr(browser_engine.subprocess, "Popen", fake_popen)
    with pytest.raises(_Captured):
        browser_engine.WorkerBrowser(["example.org"])
    assert seen["home"] != str(tmp_path / "owner-home")
    assert not Path(seen["home"]).exists()  # removed on failed start


def test_worker_still_finds_the_browsers_when_the_caller_sets_no_browser_path(monkeypatch, tmp_path):
    # Without this, the worker's empty home hides the default browser cache: chromium is not found, the worker exits silently, and the call reports worker_stopped.
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "owner-home"))
    seen = {}

    def fake_popen(argv, **kwargs):
        seen["env"] = kwargs["env"]
        raise _Captured

    monkeypatch.setattr(browser_engine.subprocess, "Popen", fake_popen)
    with pytest.raises(_Captured):
        browser_engine.WorkerBrowser(["example.org"])
    assert seen["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "owner-home" / ".cache" / "ms-playwright")


class _SilentWorker:
    """A started worker that never answers: stdin accepts the config, stdout closes at once."""

    def __init__(self) -> None:
        self.stdin = _Pipe()
        self.stdout = _Pipe()
        self.killed = False
        self.waited = False

    def kill(self) -> None:
        self.killed = True

    def wait(self) -> None:
        self.waited = True


class _Pipe:
    def write(self, _text: str) -> None:
        return None

    def flush(self) -> None:
        return None

    def readline(self) -> str:
        return ""


def test_a_worker_that_never_answers_is_killed_and_its_home_removed(monkeypatch, tmp_path):
    # ready-handshake failure: the constructor raises, so nobody holds the object to close(). It must not leave the process or the home behind.
    monkeypatch.setenv("HOME", str(tmp_path / "owner-home"))
    seen = {}

    def fake_popen(argv, **kwargs):
        seen["proc"] = _SilentWorker()
        seen["home"] = kwargs["env"]["HOME"]
        return seen["proc"]

    monkeypatch.setattr(browser_engine.subprocess, "Popen", fake_popen)
    with pytest.raises(browser_engine.BrowserBlocked):
        browser_engine.WorkerBrowser(["example.org"])
    assert seen["proc"].killed and seen["proc"].waited
    assert not Path(seen["home"]).exists()


class _ReplyPipe:
    def __init__(self, line: str = "") -> None:
        self._line = line

    def write(self, _text: str) -> None:
        return None

    def flush(self) -> None:
        return None

    def readline(self) -> str:
        line, self._line = self._line, ""
        return line


class _ConfinementReport:
    """A started worker that answers the ready handshake with the file confinement it reports."""

    def __init__(self, mechanism: str) -> None:
        self.stdin = _ReplyPipe()
        self.stdout = _ReplyPipe(json.dumps({"id": 1, "ok": True, "result": mechanism}) + "\n")
        self.killed = False
        self.waited = False

    def kill(self) -> None:
        self.killed = True

    def wait(self) -> None:
        self.waited = True


@pytest.mark.parametrize("mechanism", ["unconfined", "process_only", "", "landlock-ish"])
def test_a_worker_that_does_not_report_the_qualified_file_confinement_is_refused(monkeypatch, tmp_path, mechanism):
    monkeypatch.setenv("HOME", str(tmp_path / "owner-home"))
    seen = {}

    def fake_popen(argv, **kwargs):
        seen["proc"] = _ConfinementReport(mechanism)
        seen["home"] = kwargs["env"]["HOME"]
        return seen["proc"]

    monkeypatch.setattr(browser_engine.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(browser_engine.sys, "platform", "linux")
    with pytest.raises(browser_engine.BrowserBlocked) as refused:
        browser_engine.WorkerBrowser(["example.org"])
    assert refused.value.code == "unconfined_worker"
    assert seen["proc"].killed and seen["proc"].waited
    assert not Path(seen["home"]).exists()


def test_a_worker_reporting_landlock_on_linux_is_accepted(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "owner-home"))
    monkeypatch.setattr(browser_engine.subprocess, "Popen", lambda argv, **kwargs: _ConfinementReport("landlock"))
    monkeypatch.setattr(browser_engine.sys, "platform", "linux")
    browser = browser_engine.WorkerBrowser(["example.org"])
    browser.close()
