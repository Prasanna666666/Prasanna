"""The website's Today page over a real Core: real records only, a truthful empty state, and Home kept to the chat. Synthetic data only."""

from __future__ import annotations

import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web
import atlas_core_link
import atlas_decision_web
import atlas_home_web
import atlas_independent_web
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


def unclocked(page: str) -> str:
    """The page without the time it was drawn at, which moves between two renders."""
    return re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \w+", "", page)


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
    assert "href='/pages/today'" in page and "Daily briefing" not in page  # Home is the chat only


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


class FakeLink:
    """A Core stand-in for the Today renderer: each path answers with the reply given for it, and an unlisted path has no reply."""

    def __init__(self, replies):
        self.replies = replies

    def fetch(self, path):
        return self.replies.get(path)

    def post(self, path, body):
        return self.replies.get(path)


EMPTY_CHANGES = {"/v1/changes/page": {"summary": {"state": "no_baseline"}}, "/v1/actions/pending": {"items": []}}


def test_today_says_on_its_own_line_when_the_core_cut_the_attention_list():
    """The Core sets `more` when items past its bound were cut; ordinary Today says so in its visible 'Not complete' box."""
    cut = {**EMPTY_CHANGES, atlas_briefing_web.ATTENTION: {"items": [], "more": True}}
    page = atlas_briefing_web.today_page(FakeLink(cut), TODAY).decode()
    gaps = page[page.index("class='gaps'") : page.index("</div>", page.index("class='gaps'"))]
    assert "Conflicts and duplicates: the list is longer than shown, so more are not listed." in gaps
    full = {**EMPTY_CHANGES, atlas_briefing_web.ATTENTION: {"items": [], "more": False}}
    assert "more are not listed" not in atlas_briefing_web.today_page(FakeLink(full), TODAY).decode()


def test_an_unpaid_invoice_is_counted_on_its_own_due_day_in_the_fourteen_day_strip():
    """The invoice's due date (not an unknown day) places it in the strip, both when it is not the lead and when it is the lead."""
    invoice = {
        "kind": "unpaid_invoice",
        "record_id": "doc-1",
        "title": "Synthetic Energy: EUR 412.30 due 2026-12-20; no recorded payment found. Source: bill.txt",
        "priority": "normal",
        "due_on": "2026-12-20",
        "area": "documents",
    }
    alone = {**EMPTY_CHANGES, atlas_briefing_web.ATTENTION: {"items": [invoice], "more": False}}
    page = atlas_briefing_web.today_page(FakeLink(alone), TODAY).decode()
    assert "aria-label='20 December: 1 listed'" in page and "class='lead-item'" in page
    assert "data-day='2026-12-20'" in page and "Synthetic Energy: EUR 412.30 due 2026-12-20" in page
    with_lead = {
        "/v1/finance/summary": {
            "state": "ready",
            "planned_bills": [{"due_date": "2026-12-31", "amount": "9", "currency": "EUR", "description": "Synthetic gym", "payment_state": "planned"}],
        }
    }
    later = {**EMPTY_CHANGES, **with_lead, atlas_briefing_web.ATTENTION: {"items": [invoice], "more": False}}
    page = atlas_briefing_web.today_page(FakeLink(later), TODAY).decode()
    assert "aria-label='20 December: 1 listed'" in page and "Synthetic gym" in page
    assert "Invoice with no recorded payment" in page and "data-day='2026-12-20'" in page


def test_a_conflict_held_in_quiet_hours_is_delivered_after_them_and_not_before(tmp_path):
    """UC-L25 on the website: a conflict offered at 23:00 is held (not on the notifications page), and after quiet hours the next watch delivers it once."""
    world = OpsWorld(tmp_path, timezone=UTC)
    world.clock.now = datetime(2026, 12, 14, 23, 0, tzinfo=UTC)
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())
        for record_id, title in (("ev-a", "Synthetic standup"), ("ev-b", "Synthetic dentist")):
            make(world, "calendar", record_id, title, starts="2026-12-15T10:00:00+00:00", ends="2026-12-15T11:00:00+00:00")
        core.watch()
        assert "No notifications." in atlas_briefing_web.notifications_page(link).decode()  # held during quiet hours
        world.clock.advance(8 * 3600 + 60)  # 07:01 UTC, quiet hours are over
        core.watch()
        core.watch()
        page = atlas_briefing_web.notifications_page(link).decode()
        assert page.count("<strong>Calendar conflict</strong>") == 1 and "Synthetic standup" not in page  # delivered once, content-free
    finally:
        core.close()
        world.close()


def lead_of(page: str) -> str:
    start = page.index("aria-label='Needs you now'")
    return page[start : page.index("</section>", start)]


def test_uc063_a_new_synthetic_event_changes_the_lead_and_the_ordering(site):
    world, link = site
    make(world, "admin", "form-b", "Synthetic permit", status="open", due_on="2026-12-22")
    before = today(link)
    assert "Synthetic permit" in lead_of(before)
    make(world, "admin", "form-a", "Synthetic visa", status="open", due_on="2026-12-09")
    after = today(link)
    assert "Synthetic visa" in lead_of(after) and "Synthetic permit" not in lead_of(after)
    assert after.index("Synthetic visa") < after.index("Synthetic permit")
    assert unclocked(today(link)) == unclocked(after)  # the same records give the same page


BILL = {"description": "Synthetic <gym>", "due_date": "2026-12-16", "amount": "49.90", "currency": "EUR", "payment_state": "planned"}


def money(**changes):
    return {**EMPTY_CHANGES, "/v1/finance/summary": {"state": "ready", "planned_bills": [{**BILL, **changes}]}}


def comparison(link, ref: str) -> str:
    """The real GET route of the comparison page, without a socket."""
    sent = []
    handler = SimpleNamespace(site=SimpleNamespace(core_link=link), _send=lambda status, body, *rest: sent.append((status, body)))
    assert atlas_independent_web.get(handler, "/today/decision", {"prepare": [ref]})
    assert sent[0][0] == 200
    return sent[0][1].decode()


def test_uc063_the_leading_payment_offers_a_prepared_comparison_with_evidence_that_recomputes():
    link = FakeLink(money())
    lead = lead_of(atlas_briefing_web.today_page(link, TODAY).decode())
    ref = re.search(r"/today/decision\?prepare=([0-9a-f]{32})'>Compare options", lead).group(1)
    page = comparison(link, ref)
    assert "value='49.90'" in page and "Synthetic &lt;gym&gt;: due 2026-12-16" in page and "<gym>" not in page
    assert "<a href='/pages/money'>Show source</a>" in page and "assumptions you can edit" in page
    draft, _ = atlas_briefing_web.prepared_decision(link, ref, TODAY)
    assert "upfront2" not in draft  # no alternative figure is made up
    edited = {**draft, "months": "6", "time1": "0", "upfront2": "10", "monthly2": "5", "time2": "0"}
    first = atlas_decision_web.page(edited).decode()
    again = atlas_decision_web.page({**edited, "monthly2": "20"}).decode()
    for figure in ("<strong>49.90 EUR</strong>", "<strong>40.00 EUR</strong>"):
        assert figure in first
    assert "<strong>130.00 EUR</strong>" in again and "<strong>40.00 EUR</strong>" not in again


def test_uc063_a_changed_or_unusable_payment_prepares_nothing():
    lead = lead_of(atlas_briefing_web.today_page(FakeLink(money()), TODAY).decode())
    ref = re.search(r"prepare=([0-9a-f]{32})", lead).group(1)
    changed = comparison(FakeLink(money(amount="59.90")), ref)
    assert "nothing is filled in" in changed and "value='59.90'" not in changed and "value='49.90'" not in changed
    assert "nothing is filled in" in comparison(None, ref)
    for bad in (money(currency="XXX"), money(amount="about 50")):
        assert "Compare options" not in atlas_briefing_web.today_page(FakeLink(bad), TODAY).decode()


def test_uc063_an_unpaid_invoice_lead_offers_its_own_figures():
    invoice = {
        "kind": "unpaid_invoice",
        "record_id": "doc-1",
        "title": "Synthetic Water: GBP 18.00 due 2026-12-15; no recorded payment found. Source: water.txt",
        "priority": "urgent",
        "due_on": "2026-12-15",
    }
    link = FakeLink({**EMPTY_CHANGES, atlas_briefing_web.ATTENTION: {"items": [invoice], "more": False}})
    ref = re.search(r"prepare=([0-9a-f]{32})", atlas_briefing_web.today_page(link, TODAY).decode()).group(1)
    page = comparison(link, ref)
    assert "value='18.00'" in page and "unpaid invoice" in page and "/today/source?kind=documents&amp;id=doc-1" in page


def test_uc063_the_change_timeline_is_dated_newest_first_and_filters_by_kind():
    rows = [
        {"id": "a", "domain": "admin", "change": "added", "title": "Synthetic older", "at": "2026-12-02T09:00:00+00:00"},
        {"id": "b", "domain": "travel", "change": "edited", "title": "Synthetic newer", "at": "2026-12-12T09:00:00+00:00"},
    ]
    summary = {"state": "changes", "since": "2026-12-01", "counts": {"added": 1, "edited": 1, "removed": 0}, "records": rows}
    link = FakeLink({**EMPTY_CHANGES, "/v1/changes/page": {"summary": summary}})
    page = atlas_briefing_web.today_page(link, TODAY).decode()
    timeline = page[page.index("<h2>What changed</h2>") :]
    assert timeline.index("Synthetic newer") < timeline.index("Synthetic older") and "2026-12-12" in timeline
    assert "data-change='added'" in timeline and "data-change='edited'" in timeline
    assert "data-change-filter='added' aria-pressed='false'>Added (1)" in timeline
    assert "data-change-filter='removed' aria-pressed='false' disabled>Removed (0)" in timeline
    assert atlas_briefing_web.CHANGE_SCRIPT in page


def test_uc063_a_quiet_day_shows_no_card_comparison_filter_or_chart():
    page = atlas_briefing_web.today_page(FakeLink(EMPTY_CHANGES), TODAY).decode()
    body = page[page.index("<div class='today'>") :]
    for absent in ("lead-item", "Compare options", "data-change-filter", "class='strip'", "<svg class='chart'"):
        assert absent not in body
    assert atlas_briefing_web.TODAY_SCRIPT not in page and atlas_briefing_web.CHANGE_SCRIPT not in page
