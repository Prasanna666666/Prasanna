"""The two-part web task: reads run alone, every act waits for one approval of the whole list. Synthetic sites and a fake
executor; no real site is contacted."""

from __future__ import annotations

import pytest

from atlas_core import web_task as wt
from atlas_core.actions import ActionGateway


def public(url: str) -> bool:
    return url.startswith("https://") and "private" not in url


def steps():
    return [
        {"kind": "read", "url": "https://shop.example.invalid/compare"},
        {"kind": "read", "url": "https://jobs.example.invalid/search?q=engineer"},
        {"kind": "act", "action": "buy", "payload": {"item": "kettle", "price": "24.99", "currency": "GBP"}},
        {"kind": "act", "action": "book", "payload": {"place": "clinic", "slot": "2027-01-10 09:00"}},
    ]


def test_reads_are_checked_and_acts_are_separated():
    reads, acts = wt.split(steps(), public)
    assert [r["url"] for r in reads] == ["https://shop.example.invalid/compare", "https://jobs.example.invalid/search?q=engineer"]
    assert [a["action"] for a in acts] == ["buy", "book"]


@pytest.mark.parametrize(
    "bad",
    [
        [{"kind": "read", "url": "http://shop.example.invalid/"}],
        [{"kind": "read", "url": "https://private.example.invalid/"}],
        [{"kind": "act", "action": "transfer_money", "payload": {}}],
        [{"kind": "act", "action": "buy", "payload": "not a dict"}],
        [{"kind": "click", "url": "https://shop.example.invalid/"}],
        [],
    ],
)
def test_an_unsafe_step_refuses_the_whole_task(bad):
    with pytest.raises(wt.TaskError):
        wt.split(bad, public)


def test_nothing_is_done_until_the_owner_approves_the_whole_list():
    done = []
    g = ActionGateway()
    wt.register(g, lambda action, payload: done.append((action, payload)) or {"done": True})
    _, acts = wt.split(steps(), public)
    bundle = wt.prepare(g, acts, "task-1")
    assert done == []  # shown to the owner first
    assert [i["action"] for i in bundle["items"]] == ["buy", "book"]
    assert bundle["items"][0]["payload"] == {"item": "kettle", "price": "24.99", "currency": "GBP"}
    result = wt.approve(g, bundle)
    assert result == {"done": ["buy", "book"], "stopped_at": None, "code": "all_done"}
    assert [d[0] for d in done] == ["buy", "book"]


def test_an_act_that_fails_stops_the_run_and_the_rest_do_not_happen():
    done = []

    def executor(action, payload):
        if action == "buy":
            raise RuntimeError("the shop's page changed")
        done.append(action)
        return {"done": True}

    g = ActionGateway()
    wt.register(g, executor)
    _, acts = wt.split(steps(), public)
    bundle = wt.prepare(g, acts, "task-2")
    result = wt.approve(g, bundle)
    assert result["stopped_at"] == "buy" and result["done"] == []
    assert done == []  # the booking did not happen after the purchase failed


def test_a_repeat_of_an_approved_list_does_not_repeat_the_acts():
    done = []
    g = ActionGateway()
    wt.register(g, lambda action, payload: done.append(action) or {"done": True})
    _, acts = wt.split(steps(), public)
    bundle = wt.prepare(g, acts, "task-3")
    wt.approve(g, bundle)
    wt.approve(g, bundle)  # the same approvals again
    assert done == ["buy", "book"]
