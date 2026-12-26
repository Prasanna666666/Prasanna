"""UC-012: a long background task (the photo scan on the local website) shows an acknowledgement, progress, a time
estimate only once one is supportable, a way to stop, and a final result. SYNTHETIC folders only."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_index  # noqa: E402
import atlas_web  # noqa: E402


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _running(total: int, clock: Clock) -> atlas_index.ScanJob:
    job = atlas_index.ScanJob(clock=clock)
    assert job.begin()
    job.update(total=total)
    return job


def test_no_estimate_is_given_before_a_full_chunk_has_been_measured():
    clock = Clock()
    job = _running(320, clock)
    assert job.snapshot()["eta_seconds"] is None
    job.update(done=atlas_index.CHUNK - 1)
    clock.now += 30
    assert job.snapshot()["eta_seconds"] is None  # under one chunk: a guess, not an estimate


def test_no_estimate_is_given_before_enough_time_has_passed():
    clock = Clock()
    job = _running(320, clock)
    job.update(done=atlas_index.CHUNK)
    clock.now += 1
    assert job.snapshot()["eta_seconds"] is None


def test_the_estimate_follows_the_rate_measured_in_this_run():
    clock = Clock()
    job = _running(320, clock)
    job.update(done=64)
    clock.now += 32  # two chunks in 32 s: half a second a photo
    assert job.snapshot()["eta_seconds"] == 128  # 256 left
    job.update(done=160)
    clock.now += 128  # it slowed down: 160 photos in 160 s
    assert job.snapshot()["eta_seconds"] == 160


def test_a_small_scan_gets_an_estimate_once_it_has_done_all_but_nothing_is_left():
    clock = Clock()
    job = _running(10, clock)
    job.update(done=5)
    clock.now += 5
    assert job.snapshot()["eta_seconds"] is None  # under min(chunk, total)
    job.update(done=10)
    assert job.snapshot()["eta_seconds"] == 0


def test_a_finished_or_stopped_scan_has_no_estimate():
    clock = Clock()
    job = _running(64, clock)
    job.update(done=64)
    clock.now += 10
    for status in ("done", "stopped", "failed"):
        job.update(status=status)
        assert job.snapshot()["eta_seconds"] is None


def test_the_time_left_is_said_in_words():
    assert atlas_web.time_left(None) == "Working out how long this will take."
    assert atlas_web.time_left(20) == "Less than a minute left."
    assert atlas_web.time_left(70) == "About 1 minute left."
    assert atlas_web.time_left(600) == "About 10 minutes left."


def _page(tmp_path: Path, job: atlas_index.ScanJob) -> str:
    site = atlas_web.Site(tmp_path, save_topics=False)
    site.scan = job
    return atlas_web.render_index(site).decode()


def test_the_library_page_shows_progress_the_estimate_and_stop_while_running_then_the_result(tmp_path):
    clock = Clock()
    job = _running(320, clock)
    page = _page(tmp_path, job)
    assert "Scan: running" in page and "0 of 320 photos checked" in page
    assert "Working out how long this will take." in page and "Stop scan" in page and "http-equiv='refresh'" in page
    job.update(done=64, computed=60, reused=4)
    clock.now += 32
    page = _page(tmp_path, job)
    assert "64 of 320 photos checked" in page and "About 2 minutes left." in page
    job.update(done=320, status="done", finished="2026-12-21T05:00:00+00:00")
    page = _page(tmp_path, job)
    assert "Scan: done" in page and "320 of 320" in page and "finished 2026-12-21" in page
    assert "left." not in page and "Stop scan" not in page and "Scan all photos" in page


def test_a_scan_is_acknowledged_runs_in_the_background_and_stops_when_asked(tmp_path, monkeypatch):
    release = threading.Event()

    def slow_scan(folder, job, use_clip):
        job.update(total=96)
        while not job.stop_requested.is_set():
            release.wait(0.01)
        job.update(done=32, status="stopped", finished="now")

    monkeypatch.setattr(atlas_index, "run_scan", slow_scan)
    job = atlas_index.ScanJob()
    assert atlas_index.start_scan(tmp_path, job, use_clip=False)  # returns at once: the acknowledgement
    assert job.snapshot()["status"] == "running"
    assert not atlas_index.start_scan(tmp_path, job, use_clip=False)  # a second one is refused, not queued twice
    job.stop_requested.set()
    for _ in range(500):
        if job.snapshot()["status"] != "running":
            break
        release.wait(0.01)
    assert job.snapshot()["status"] == "stopped" and job.snapshot()["done"] == 32
