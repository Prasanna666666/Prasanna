"""Dashboard refresh cadence and visible freshness timestamp."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_page_web


def test_settled_dashboard_refreshes_hourly_and_shows_local_last_update():
    rendered = atlas_page_web.page(None, "money").decode("utf-8")

    assert "data-live='3600'" in rendered
    assert "data-fresh='1'" in rendered
    assert "Last updated " in rendered
    assert "class='kicker last-updated' datetime='" in rendered


def test_running_dashboard_keeps_fast_completion_refresh_and_last_update():
    rendered = atlas_page_web.page(None, "money", running=True).decode("utf-8")

    assert "data-live='5'" in rendered
    assert "Last updated " in rendered
