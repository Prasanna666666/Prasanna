"""UC-058 on the normal path: signed owner form -> Core -> maintenance wake -> follow-ups with dated evidence, the local model's (scripted) choice of the
next check, feedback, correction, priority, pause, restart and stop. SYNTHETIC documents and goals; a scripted model; nothing leaves this computer."""

from __future__ import annotations

import os
from datetime import timedelta
from functools import partial

import pytest
import test_domains
from atlas_client import ClientError
from atlas_invoice_monitor_web import change, settings
from conftest import KEY
from test_domains import DomainWorld, fin
from test_web_invoice_monitor import SignedClient, poll

from atlas_core import app as core_app
from atlas_core.contracts import validate

PLAN = {"enabled": True, "horizon_days": 30, "duration_days": 90, "zone": "UTC", "review": {"interests": ["pottery"], "budget_minor": 10000}}


class World:
    def __init__(self, tmp_path, monkeypatch, answer=("check-in-7-days", "stop-after-deadline")):
        monkeypatch.setattr(test_domains, "CoreConfig", partial(test_domains.CoreConfig, memory_key=KEY + "y"))  # the owner's goals need memory
        self.world = DomainWorld(tmp_path)
        self.asked: list[str] = []
        self.answer = answer
        monkeypatch.setattr(core_app, "answer_picked_text", self.model)
        self.core = self.world.build()
        self.world.enable(self.core, "documents")
        self.client = SignedClient(self.world, self.core)

    def model(self, text, digest, question, current, gateway, clock, **_):
        self.asked.append(text)
        return {"quotes": list(self.answer)}

    def day(self, days=0):
        return (self.world.clock().date() + timedelta(days=days)).isoformat()

    def put(self, name, text, age=0):
        path = self.world.docs / name
        path.write_text(text, encoding="utf-8")
        stamp = (self.world.clock() - timedelta(days=age)).timestamp()
        os.utime(path, (stamp, stamp))

    def invoice(self, name, amount, due=5, age=0, payee="Synthetic Energy", extra=""):
        self.put(name, f"Invoice\nPayee: {payee}\nAmount due: EUR {amount}\nDue date: {self.day(due)}\n{extra}", age)

    def offer(self, name, price="80.00", age=0, title="Pottery weekend", extra=""):
        self.put(name, f"Event: {title}\nTopic: pottery\nTotal price: EUR {price}\nBook by: {self.day(10)}\n{extra}", age)

    def approve(self, **over):
        self.client.post_json("/v1/watchers/settings", {"watcher_id": "documents", "prepare_review": True})
        self.client.post_json("/v1/invoice-monitor/settings", PLAN | over)

    def change(self, **body):
        return self.client.post_json("/v1/invoice-monitor/settings", {"enabled": True, "change": body})

    def view(self):
        out = self.client.get("/v1/invoice-monitor")
        validate("InvoiceMonitorView", out, "1.1")
        return out

    def wake(self):
        self.core._maintain_without_foreground()
        return self.view()

    def later(self, **delta):
        self.world.clock.advance(timedelta(**delta).total_seconds())

    def rows(self):
        return {row["title"]: row for row in self.view()["follow_ups"] if "title" in row}

    def close(self):
        self.world.close()


@pytest.fixture
def w(tmp_path, monkeypatch):
    made = World(tmp_path, monkeypatch)
    yield made
    made.close()


def _seed(w):
    w.invoice("old-bill.txt", "40.00", due=-25, age=30, extra="Status: Paid\n")
    w.invoice("new-bill.txt", "55.00")
    w.offer("old-offer.txt", "95.00", age=20)
    w.offer("offer.txt", "80.00", age=1)
    w.put("noise.txt", f"Event: Chess night\nBook by: {w.day(9)}\n")
    poll(w.world, w.core)


def test_setup_alone_reviews_what_is_already_permitted_and_raises_only_material_dated_items(w):
    _seed(w)
    w.approve()
    state = w.wake()  # the ordinary maintenance wake: the owner scheduled nothing
    titles = [r["title"] for r in state["receipts"]]
    assert any(t.startswith("Invoice due") for t in titles) and "Bill changed: Synthetic Energy" in titles and "Pottery weekend" in titles
    assert not any("Chess" in t for t in titles) and len(titles) == 3  # noise and the paid invoice never interrupt
    rows = w.rows()
    assert "1500 EUR minor units" in rows["Bill changed: Synthetic Energy"]["reason"]
    offer = rows["Pottery weekend"]
    assert "no saving or deal is claimed" in offer["reason"] and "availability and terms unverified" in offer["reason"]
    assert "Source dated" in offer["reason"] and offer["next_step"] and offer["version_sha256"]
    assert {r["selected_by"] for r in rows.values()} == {"local_model"} and {r["stop_when"] for r in rows.values()} == {"stop-after-deadline"}
    assert len(w.asked) == 3


def test_an_unchanged_wake_costs_no_inference_and_raises_nothing_again_and_changed_evidence_adapts(w):
    _seed(w)
    w.approve()
    first = w.wake()
    w.later(days=8)
    second = w.wake()
    assert len(w.asked) == 3 and {r["title"] for r in second["receipts"]} <= {r["title"] for r in first["receipts"]}
    w.invoice("new-bill.txt", "70.00")
    poll(w.world, w.core)
    w.later(hours=2)
    w.wake()
    assert "3000 EUR minor units" in w.rows()["Bill changed: Synthetic Energy"]["reason"] and len(w.asked) > 3


def test_resolution_and_deadline_stop_the_follow_up(w):
    w.invoice("bill.txt", "10.00", due=3)
    w.offer("offer.txt")
    poll(w.world, w.core)
    w.approve()
    w.wake()
    w.invoice("bill.txt", "10.00", due=3, extra="Status: Paid\n")
    poll(w.world, w.core)
    w.later(hours=2)
    w.wake()
    assert {r["status"] for r in w.view()["follow_ups"]} == {"resolved", "open"}
    w.later(days=11)
    w.wake()
    assert "open" not in {r["status"] for r in w.view()["follow_ups"]} and w.view()["receipts"] == []


def test_goals_are_reviewed_and_their_words_pick_up_offers_without_an_interest_list(w):
    w.put("course.txt", f"Job: Ceramics teacher\nApply by: {w.day(12)}\n")
    poll(w.world, w.core)
    goals = w.core._goal_book(w.core.config)
    made = goals.create({"text": "Become a ceramics teacher", "milestones": [{"title": "Send the application", "due": w.day(4)}]}, lambda: True)
    w.approve(review={"interests": [], "budget_minor": 100})  # a budget never hides a job that states no price
    state = w.wake()
    assert {"Goal step: Send the application", "Ceramics teacher"} == {r["title"] for r in state["receipts"]}
    step = goals.goal(made["goal_id"])["milestones"][0]
    goals.change(
        {
            "goal_id": made["goal_id"],
            "expected_version": goals.goal(made["goal_id"])["plan_version"],
            "change": "complete",
            "milestone_id": step["milestone_id"],
        },
        "client-mac-0001",
        lambda: True,
    )
    w.later(hours=2)
    w.wake()
    assert {r["status"] for r in w.view()["follow_ups"] if r.get("source") == "goals"} == {"resolved"}


def test_owner_inspects_dismisses_restores_reprioritises_corrects_pauses_and_stops_with_history_kept(w):
    _seed(w)
    w.approve()
    w.wake()
    offer = w.rows()["Pottery weekend"]
    w.change(op="dismiss", item=offer["item"])
    assert w.rows()["Pottery weekend"]["status"] == "dismissed" and "Pottery weekend" not in [r["title"] for r in w.view()["receipts"]]
    w.change(op="priority", kind="bill", priority=5)
    assert w.view()["receipts"][0]["title"].startswith("Bill changed")  # the owner's priority reorders, no new read is claimed
    w.change(op="pause")
    w.later(days=1)
    asked = len(w.asked)
    assert w.wake()["status"] == "paused" and len(w.asked) == asked
    w.change(op="resume")
    w.change(op="restore", item=offer["item"])
    w.later(hours=2)
    assert "Pottery weekend" in [r["title"] for r in w.wake()["receipts"]]
    w.change(op="preferences", review={"interests": ["sailing"], "goals": False})
    w.later(hours=2)
    state = w.wake()
    assert state["preferences"]["interests"] == ["sailing"] and "Pottery weekend" not in [r["title"] for r in state["receipts"]]
    w.client.post_json("/v1/invoice-monitor/settings", {"enabled": False})
    assert w.view()["enabled"] is False
    with pytest.raises(ClientError):
        w.change(op="pause")


def test_an_over_budget_offer_is_not_reported_and_a_bad_model_choice_is_named_as_the_fixed_rule(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, answer=("buy it now",))
    try:
        w.offer("dear.txt", "900.00", title="Pottery retreat")
        w.invoice("bill.txt", "10.00")
        poll(w.world, w.core)
        w.approve()
        w.wake()
        rows = w.rows()
        assert "Pottery retreat" not in rows and len(rows) == 1
        row = next(iter(rows.values()))
        assert row["selected_by"] == "fixed_rule" and row["fallback"] == "invalid_choice"
    finally:
        w.close()


def test_restart_catches_up_and_permission_loss_withholds_and_foreground_goes_first(w):
    w.invoice("bill.txt", "10.00")
    poll(w.world, w.core)
    w.approve()
    w.core.invoice_monitor.tick(lambda: True)
    assert w.view()["follow_ups"] == [] and w.asked == []  # a waiting owner request holds all background work
    w.wake()
    w.core.close()
    w.core = w.world.build()
    w.client = SignedClient(w.world, w.core)
    assert w.view()["follow_ups"] and w.view()["receipts"]
    from atlas_core.access import MISSING

    w.world.os.set("documents", MISSING)
    state = w.view()
    assert state["receipts"] == [] and state["follow_ups"] == [] and state["status"] == "scope_changed"


class Link:
    def __init__(self, client):
        self.client = client

    def post(self, path, body):
        return self.client.post_json(path, body)


def test_the_website_forms_drive_the_same_plan(w):
    _seed(w)
    w.client.post_json("/v1/watchers/settings", {"watcher_id": "documents", "prepare_review": True})
    link = Link(w.client)
    form = {
        "enabled": "yes",
        "horizon_days": "30",
        "duration_days": "90",
        "zone": "UTC",
        "follow_up": "yes",
        "interests": "pottery",
        "budget": "100",
        "goals": "yes",
    }
    assert "Also follow up bill changes" in settings(w.view() | {"watcher_ready": True})
    assert change(link, form) == "Saved."
    w.wake()
    page = settings(w.view())
    assert "Pottery weekend" in page and "Not relevant" in page and "Pause" in page and "chosen by the local model" in page
    item = w.rows()["Pottery weekend"]["item"]
    assert change(link, {"enabled": "change", "op": "dismiss", "item": item}) == "Saved."
    assert "Show this again" in settings(w.view())
    assert change(link, {"enabled": "change", "op": "preferences", "interests": "x", "budget": "1.234"}) == "Not saved: check the numbers."


def test_a_recorded_payment_settles_an_invoice_only_under_the_finance_grant_and_the_reviewed_choice(w):
    w.invoice("paid.txt", "0.30", payee="Synthetic Grocer", due=1)
    poll(w.world, w.core)
    w.world.sources["finance"].put(fin("paid-1", w.day(), "0.30", "food", merchant="Synthetic Grocer"))
    w.approve(review={"payments": True})
    titles = lambda: [r["title"] for r in w.wake()["receipts"]]  # noqa: E731 - one short local reading
    assert len(titles()) == 1  # Finance is not allowed: nothing is read and no payment is claimed
    w.world.enable(w.core, "finance")
    w.later(hours=2)
    w.wake()
    row = next(iter(w.rows().values()))
    assert row["status"] == "resolved" and "recorded payment" in row["reason"] and w.view()["receipts"] == []
