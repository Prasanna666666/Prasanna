"""R3: a browser worker home is always removed, and the homes an earlier process left behind are swept at the next start."""

from __future__ import annotations

import json
import os

import pytest

import atlas_core.browser_engine as browser_engine


class _Captured(Exception):
    pass


class _FakeProcess:
    def __init__(self) -> None:
        self.killed = 0

    def kill(self) -> None:
        self.killed += 1

    def wait(self, timeout=None) -> int:
        return 0


def test_stale_worker_homes_from_an_earlier_process_are_swept_and_nothing_else_is(tmp_path):
    old = browser_engine._PROCESS_STARTED - 3600
    stale = tmp_path / "atlas-worker-home-stale"
    stale.mkdir()
    (stale / "chromium-profile").write_text("left behind")
    os.utime(stale, (old, old))
    other = tmp_path / "unrelated-folder"
    other.mkdir()
    os.utime(other, (old, old))
    current = tmp_path / "atlas-worker-home-current"  # made by this process: not older than it
    current.mkdir()

    assert browser_engine._sweep_stale_worker_homes(tmp_path) == 1
    assert not stale.exists()
    assert other.exists()
    assert current.exists()


def test_a_worker_start_runs_the_sweep_once_before_it_makes_its_home(monkeypatch):
    calls = []
    browser_engine._sweep_once.cache_clear()
    monkeypatch.setattr(browser_engine, "_sweep_stale_worker_homes", lambda *a, **k: calls.append(1) or 0)

    def fake_popen(argv, **kwargs):
        raise _Captured

    monkeypatch.setattr(browser_engine.subprocess, "Popen", fake_popen)
    for _ in range(2):
        with pytest.raises(_Captured):
            browser_engine.WorkerBrowser(["example.org"])
    assert calls == [1]


def test_close_removes_the_home_and_stops_the_worker_even_when_the_worker_sends_a_garbled_reply(tmp_path, monkeypatch):
    home = tmp_path / "atlas-worker-home-x"
    home.mkdir()
    (home / "profile").write_text("chromium data")
    browser = object.__new__(browser_engine.WorkerBrowser)
    browser._home = str(home)
    browser._proc = _FakeProcess()

    def garbled(self, op, *args):
        return json.loads("not json")  # raises JSONDecodeError, a ValueError

    monkeypatch.setattr(browser_engine.WorkerBrowser, "_call", garbled)
    browser.close()  # must not raise
    assert browser._proc.killed == 1
    assert not home.exists()
