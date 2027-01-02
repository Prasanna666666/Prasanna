"""UC-063: dismiss, snooze and restore, renewals, goal steps and return windows on Today, and noise kept out of it. Real Core, synthetic data only."""

from __future__ import annotations

import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web
import atlas_home_web
import atlas_independent_web
from test_today_web import EMPTY_CHANGES, TODAY, FakeLink, comparison, lead_of, make, money, site, today

__all__ = ["site"]  # the shared real-Core fixture


def ref_for(page: str, title: str) -> str:
    """The item reference in the Not now control of one title."""
    return re.search(rf"aria-label='Snooze or dismiss: {title}'>Not now</summary><form[^>]*><input type='hidden' name='ref' value='([0-9a-f]{{32}})'", page)[1]


def post(link, choice: str, ref: str) -> tuple[int, bytes, dict]:
    """The real POST route, without a socket."""
    sent = []
    handler = SimpleNamespace(site=SimpleNamespace(core_link=link), _send=lambda status, body, *rest: sent.append((status, body, *rest)))
    assert atlas_independent_web.post(handler, "/today/choose", lambda h, limit: {"choice": choice, "ref": ref})
    status, body, *rest = sent[0]
    return status, body, rest[1] if len(rest) > 1 else {}


def at(monkeypatch, day: date) -> None:
    """The route reads today's date itself; fix it."""
    moment = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    monkeypatch.setattr(atlas_independent_web, "datetime", SimpleNamespace(now=lambda: moment))


def test_dismiss_and_restore_are_stored_through_the_record_store(site, monkeypatch):
    world, link = site
    at(monkeypatch, TODAY)
    make(world, "admin", "one", "Synthetic visa", status="open", due_on="2026-12-09")
    make(world, "admin", "two", "Synthetic permit", status="open", due_on="2026-12-16")
    ref = ref_for(today(link), "Synthetic visa")
    status, _, headers = post(link, "dismiss", ref)
    assert status == 303 and headers == {"Location": "/today"}
    stored = world.client().get("/v1/records/notes")["records"]
    assert [(r["id"], r["fields"]) for r in stored] == [(f"today-{ref}", {"text": "dismissed"})]
    page = today(link)
    assert "Synthetic permit" in lead_of(page) and "Hidden by you (1)" in page and ">dismissed<" in page
    assert page.count("Synthetic visa") == page[page.index("Hidden by you") :].count("Synthetic visa") > 0
    assert post(link, "restore", ref)[0] == 303
    assert "Synthetic visa" in lead_of(today(link)) and "Hidden by you" not in today(link)
    assert post(link, "dismiss", ref)[0] == 303 and "Synthetic visa" not in lead_of(today(link))  # the same note is edited again


def test_snooze_hides_for_a_week_and_then_shows_again(site, monkeypatch):
    world, link = site
    at(monkeypatch, TODAY)
    make(world, "admin", "one", "Synthetic visa", status="open", due_on="2026-12-09")
    assert post(link, "snooze", ref_for(today(link), "Synthetic visa"))[0] == 303
    during = atlas_briefing_web.today_page(link, date(2026, 12, 20)).decode()
    assert "comes back 2026-12-21" in during and "class='lead-item'" not in during
    assert "Synthetic visa" in lead_of(atlas_briefing_web.today_page(link, date(2026, 12, 21)).decode())


def test_a_changed_date_is_a_new_item_and_unknown_or_approval_items_cannot_be_hidden(site, monkeypatch):
    world, link = site
    at(monkeypatch, TODAY)
    make(world, "admin", "one", "Synthetic visa", status="open", due_on="2026-12-09")
    ref = ref_for(today(link), "Synthetic visa")
    assert post(link, "dismiss", ref)[0] == 303
    row = world.client().get("/v1/records/admin")["records"][0]
    edit = {"id": "one", "expected_version": row["version"], "fields": {"status": "open", "due_on": "2026-12-18"}}
    assert world.client().act("admin.edit", edit)["status"] == "done"
    assert "Synthetic visa" in lead_of(today(link))
    status, body, _ = post(link, "dismiss", "0" * 32)
    assert status == 200 and b"Nothing was changed" in body
    waiting = {**EMPTY_CHANGES, "/v1/actions/pending": {"items": [{"action": "mail.send", "expires_at": "2026-12-15T00:00:00+00:00"}]}}
    page = atlas_briefing_web.today_page(FakeLink(waiting), TODAY).decode()
    assert "Waiting for your decision" in lead_of(page) and "class='choose'" not in page
    assert link.today_choice("notes.create", {"id": "diary-1"}) is None and link.today_choice("admin.create", {"id": "today-" + "0" * 32}) is None


def test_renewals_and_return_windows_appear_from_stored_records(site):
    world, link = site
    make(world, "admin", "ins", "Synthetic insurance", status="open", renewal_on="2026-12-28", renewal_every_months="12")
    make(world, "inventory", "kettle", "Synthetic kettle", return_by="2026-12-19", ownership_status="owned")
    make(world, "inventory", "old", "Synthetic sold lamp", return_by="2026-12-19", ownership_status="sold")
    page = today(link)
    for expected in ("Paperwork: renews 2026-12-28", "Opportunity: it can be returned until 2026-12-19"):
        assert expected in page
    assert "Synthetic sold lamp" not in page
    assert page.index("Synthetic kettle") < page.index("Synthetic insurance")  # by date


def test_open_goal_steps_that_are_due_appear_as_decisions():
    steps = [
        {"title": "Synthetic first run", "due": "2026-12-17", "state": "open"},
        {"title": "Synthetic late step", "due": "2026-12-10", "state": "open"},
        {"title": "Synthetic done step", "due": "2026-12-15", "state": "done"},
        {"title": "Synthetic far step", "due": "2027-06-01", "state": "open"},
    ]
    link = FakeLink({**EMPTY_CHANGES, atlas_briefing_web.GOALS: {"goals": [{"text": "Synthetic fitness", "milestones": steps}]}})
    page = atlas_briefing_web.today_page(link, TODAY).decode()
    assert "Synthetic late step" in lead_of(page) and "Goal step: due 2026-12-17, for: Synthetic fitness." in page
    assert "Synthetic done step" not in page and "Synthetic far step" not in page


def test_a_renewal_prepares_a_comparison_with_only_recorded_figures(site):
    world, link = site
    make(world, "admin", "ins", "Synthetic insurance", status="open", renewal_on="2026-12-28", renewal_every_months="12")
    ref = re.search(r"prepare=([0-9a-f]{32})", today(link))[1]
    draft, note = atlas_briefing_web.prepared_decision(link, ref, TODAY)
    assert draft["months"] == "12" and draft["name1"] == "Renew as recorded" and "upfront1" not in draft and draft["currency"] == ""
    assert "no recorded amount, so none is filled in" in note and "/today/source?kind=admin&amp;id=ins" in note
    assert "Renew as recorded" in comparison(link, ref)


def test_a_dated_record_takes_the_amount_of_the_one_planned_bill_with_its_name():
    renewal = {"id": "ins", "title": "Synthetic cover", "fields": {"status": "open", "renewal_on": "2026-12-16", "renewal_every_months": "6"}}
    due = {"id": "gym", "title": "Synthetic club", "fields": {"status": "open", "due_on": "2026-12-15"}}
    replies = money(description="Synthetic cover", amount="120.00", due_date="2027-02-01")
    bills = replies["/v1/finance/summary"]["planned_bills"]
    bills.append({"description": "SYNTHETIC CLUB", "due_date": "2027-03-01", "amount": "30.00", "currency": "EUR", "payment_state": "planned"})
    link = FakeLink({**replies, "/v1/records/admin": {"records": [renewal, due]}})
    lead = lead_of(atlas_briefing_web.today_page(link, TODAY).decode())
    assert "Synthetic club" in lead
    draft, note = atlas_briefing_web.prepared_decision(link, re.search(r"prepare=([0-9a-f]{32})", lead)[1], TODAY)
    assert (draft["upfront1"], draft["currency"]) == ("30.00", "EUR") and "planned bill</a> of the same name" in note
    bills.append(dict(bills[-1], amount="31.00"))  # two bills with the name: which figure is not known, so none is offered
    assert "Compare options" not in lead_of(atlas_briefing_web.today_page(link, TODAY).decode())


def test_many_trivial_records_do_not_bury_the_material_one(site):
    world, link = site
    for n in range(30):
        make(world, "admin", f"later{n}", f"Synthetic trivial later {n}", status="open", due_on=f"2027-{3 + n % 6:02d}-{1 + n % 27:02d}")
        make(world, "commitments", f"done{n}", f"Synthetic finished {n}", status="resolved", person="Synthetic", due_on="2026-12-15")
        make(world, "admin", f"undated{n}", f"Synthetic undated {n}", status="open")
    make(world, "admin", "urgent", "Synthetic material form", status="open", due_on="2026-12-12")
    page = today(link)
    assert "Synthetic material form" in lead_of(page)
    assert "Synthetic finished" not in page and "Synthetic undated" not in page
    assert page.count("data-bucket=") <= atlas_briefing_web.COMING_SHOWN + 1
    assert "22 later dated items are not listed here." in page


def test_hide_choices_do_not_show_as_changes_in_today_or_the_changes_page(site, monkeypatch):
    world, link = site
    at(monkeypatch, TODAY)
    make(world, "admin", "one", "Synthetic visa", status="open", due_on="2026-12-09")
    first = world.client().get("/v1/changes")
    world.client().post_json("/v1/changes/seen", {"through_seq": first["through_seq"], "sources_digest": first["sources_digest"]})
    assert post(link, "dismiss", ref_for(today(link), "Synthetic visa"))[0] == 303
    summary = world.client().get("/v1/changes")
    assert summary["state"] == "no_changes" and summary["counts"] == {"added": 0, "edited": 0, "removed": 0} and summary["records"] == []
    assert "0 added, 0 edited, 0 removed" in today(link)
    assert "Atlas Today choice" not in atlas_home_web.changes_page(link, world.docs).decode()


def test_a_whole_kind_of_opportunity_can_be_muted_and_unmuted_but_a_passed_item_still_shows(site, monkeypatch):
    world, link = site
    at(monkeypatch, TODAY)
    make(world, "inventory", "kettle", "Synthetic kettle", return_by="2026-12-19", ownership_status="owned")
    make(world, "inventory", "lamp", "Synthetic lamp", return_by="2026-12-20", ownership_status="owned")
    make(world, "admin", "late", "Synthetic lapsed cover", status="open", renewal_on="2026-12-01")
    assert "Mute all return windows" in today(link)
    assert post(link, "mute", "return")[0] == 303 and post(link, "mute", "renewal")[0] == 303
    page = today(link)
    assert "Synthetic lapsed cover" in lead_of(page)  # it has passed: muting its kind does not bury it
    shown = page[: page.index("Hidden by you")]
    assert "Synthetic kettle" not in shown and "Synthetic lamp" not in shown and "All return windows" in page
    make(world, "inventory", "new", "Synthetic radio", return_by="2026-12-18", ownership_status="owned")
    assert "Synthetic radio" not in today(link)[: today(link).index("Hidden by you")]  # a later one of the kind is muted too
    assert post(link, "unmute", "return")[0] == 303 and "Synthetic radio" in today(link)[: today(link).index("Hidden by you")]
    assert post(link, "mute", "bill")[0] == 200  # only the listed kinds can be muted
