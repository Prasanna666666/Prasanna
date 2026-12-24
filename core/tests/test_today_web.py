"""The website's Today page over a real Core: real records only, a truthful empty state, and Home kept to the chat. Synthetic data only."""

from __future__ import annotations

import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web
import atlas_core_link
import atlas_home_web
import pytest
from test_operations_api import OpsWorld

TODAY = date(2026, 12, 14)


@pytest.fixture
def site(tmp_path):
    world = OpsWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 14, 11, tzinfo=UTC)
    core = world.build()
    core.start()
    try:
        yield world, atlas_core_link.CoreLink(world.client())
    finally:
        world.close()


def make(world, domain, ident, title, **fields):
    reply = world.client().act(f"{domain}.create", {"id": ident, "date": "2026-12-01", "title": title, "fields": fields})
    assert reply["status"] == "done", reply


def today(link) -> str:
    return atlas_briefing_web.today_page(link, TODAY).decode()


def test_today_with_no_records_says_so_and_shows_no_invented_item(site):
    _, link = site
    page = today(link)
    assert "No coming commitment was found." in page and "class='btn'" not in page
    assert "Money: not connected or not allowed" in page and "Nothing was found in what could be read." in page


def test_today_leads_with_the_overdue_record_and_lists_the_next_commitment_with_its_source(site):
    world, link = site
    make(world, "admin", "late1", "Synthetic <tax> form", status="open", due_on="2026-12-10")
    make(world, "travel", "trip1", "Synthetic Lisbon trip", starts="2027-01-10T09:00:00+00:00", ends="2027-01-14T18:00:00+00:00")
    make(world, "admin", "done1", "Synthetic closed form", status="resolved", due_on="2026-12-11")
    page = today(link)
    lead = page[page.index("class='lead-item'") : page.index("</section>")]
    assert "Synthetic &lt;tax&gt; form" in lead and "which has passed" in lead and "<tax>" not in page
    assert "Synthetic Lisbon trip" in page[page.index("Coming up") :] and "Synthetic closed form" not in page
    source = atlas_briefing_web.today_source(link, {"kind": ["admin"], "id": ["late1"]}).decode()
    assert "Synthetic &lt;tax&gt; form" in source and "2026-12-10" in source


def test_today_without_the_core_shows_nothing_from_records():
    page = atlas_briefing_web.today_page(None, TODAY).decode()
    assert "The Core is not connected" in page and "Coming up" not in page
    assert "not there, or is not allowed" in atlas_briefing_web.today_source(None, {"kind": ["admin"], "id": ["x"]}).decode()


def test_home_is_the_chat_and_its_tools_are_collapsed():
    page = atlas_home_web.home_page(object()).decode()
    assert "<details class='tools'>" in page and "href='/today'" in page and "Daily briefing" not in page


def test_today_filters_are_named_buttons_with_pressed_state_and_no_touch_only_wording(site):
    """PRD-4-01 and PRD-Q06, the Today side only: every control has an accessible name, the filters report pressed state, and the hint names no touch gesture."""
    world, link = site
    make(world, "admin", "late2", "Synthetic overdue form", status="open", due_on="2026-12-10")
    make(world, "admin", "soon2", "Synthetic soon form", status="open", due_on="2026-12-18")
    make(world, "travel", "trip2", "Synthetic Porto trip", starts="2027-01-10T09:00:00+00:00", ends="2027-01-14T18:00:00+00:00")
    page = today(link)
    glance = page[page.index("<section class='glance'") : page.index("</section>", page.index("<section class='glance'"))]
    tiles = [tag for tag in glance.split("<button")[1:] if "tile-filter" in tag]
    assert len(tiles) == 3 and all("type='button'" in t and "aria-pressed='false'" in t for t in tiles)
    assert "<b>1</b><span>Next 7 days</span>" in glance and "<span>Later</span>" in glance
    days = [tag for tag in glance.split("<button")[1:] if "class='day'" in tag]
    assert len(days) == atlas_briefing_web.STRIP_DAYS
    assert any("aria-label='18 December: 1 listed'" in d for d in days)
    assert "Tap" not in page and "Choose a number or a day" in page
    status = page[page.index("class='showing'") : page.index("</p>", page.index("class='showing'"))]
    assert "role='status'" in status and "hidden" in status and "data-filter='all'" in status
    for match in re.finditer(r"<button\b([^>]*)>(.*?)</button>", page, re.S):
        attrs, inner = match.group(1), re.sub(r"<[^>]+>", "", match.group(2)).strip()
        assert "aria-label=" in attrs or inner, match.group(0)[:120]
