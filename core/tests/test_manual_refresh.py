"""Pages that wait for the Core or a comparison show a visible Refresh link and never reload by themselves, so typed input is kept. Synthetic data only."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_compare_web
import atlas_goals_web
import atlas_page_web


class RunningLink:
    def task(self, task_id, part):
        return {"task_id": task_id, "state": "running"}


def test_a_running_comparison_offers_a_refresh_link_and_no_automatic_reload():
    comparisons = atlas_compare_web.Comparisons()
    comparisons.jobs["key-1"] = atlas_compare_web.Job(("https://shop-a.example/item",))
    shown = comparisons.block("key-1")
    assert "http-equiv" not in shown and "Reading pages: 0 of 1 done." in shown
    assert "<a href='/home?compare=key-1'>Refresh</a>" in shown and "Stop the comparison" in shown


def test_a_prepared_goal_step_that_is_still_running_offers_a_refresh_link_and_no_automatic_reload():
    goal = {"text": "Renew the lease", "milestones": [], "prepared": {"task_id": "task-goal1", "milestone_id": None}}
    shown = atlas_goals_web._prepared(RunningLink(), {"goals": [goal]}, goal)
    assert "http-equiv" not in shown and "Atlas is reading your sources and preparing this." in shown
    assert "<a href='/goals'>Refresh</a>" in shown


def test_open_dashboard_reloads_live_evidence_on_a_bounded_visible_only_poll():
    shown = atlas_page_web.page(None, "today").decode()
    assert "setTimeout(refresh,ms)" in shown
    assert "delay=3600000" in shown
    assert "Last updated " in shown
    assert "document.visibilityState==='visible'" in shown
    assert "window.location.reload()" in shown


def test_non_dashboard_pages_do_not_poll_for_live_mail():
    shown = atlas_page_web.page(None, "photos").decode()
    assert "window.location.reload()" not in shown
