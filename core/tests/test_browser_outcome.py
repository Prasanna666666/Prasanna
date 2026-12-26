"""PRD 4.8 / PRD-4-16: a browser act is verified against the owner's expected outcome. SYNTHETIC pages in FakeBrowser; no Chromium needed."""

from __future__ import annotations

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.browser import BrowserSession, FakeBrowser, register_browser_actions
from atlas_core.browser import run_browser_workflow as run

SHOP = "https://shop.example.invalid"
PAGES = {
    f"{SHOP}/form": "Order form",
    f"{SHOP}/done": "Thank you for your order 4471",
}


def world(press_page_text: str):
    browser = FakeBrowser(PAGES | {f"{SHOP}/form": "Order form"})
    gateway = ActionGateway()
    session = BrowserSession(browser)
    register_browser_actions(gateway, session)

    def press(selector: str, expect: dict | None = None) -> tuple[str, str]:
        browser.sent.append({"url": browser.current, "selector": selector, "fields": dict(browser.typed)})
        return browser.current, press_page_text

    browser.press = press  # the page the control leads to shows `press_page_text`
    return browser, gateway, session


def run_steps(browser, gateway, session, steps, approvals=None):
    return run(browser, steps, allowed_hosts=frozenset({"shop.example.invalid"}), gateway=gateway, session=session, approvals=approvals or {})


def approved(browser, gateway, session, steps):
    first = run_steps(browser, gateway, session, steps)
    assert first.status == "needs_approval"
    approval = first.outcomes[-1].approval_id
    assert gateway.grant(approval, by_owner=True)
    press_at = next(i for i, step in enumerate(steps) if step[0] == "press")
    return run_steps(browser, gateway, session, steps, approvals={press_at: approval})


def test_an_act_whose_page_shows_the_expected_outcome_is_verified_and_completes():
    browser, gateway, session = world("Thank you for your order 4471")
    steps = [("open", f"{SHOP}/form"), ("fill", "#email", "owner@example.invalid"), ("press", "#order"), ("expect", "order 4471")]
    done = approved(browser, gateway, session, steps)
    assert done.status == "completed", done
    assert len(browser.sent) == 1  # sent once, and then checked against the page it led to


def test_an_act_whose_page_does_not_show_the_expected_outcome_stops_as_a_partial_failure():
    browser, gateway, session = world("Something went wrong, try again")
    steps = [("open", f"{SHOP}/form"), ("fill", "#email", "owner@example.invalid"), ("press", "#order"), ("expect", "order 4471")]
    done = approved(browser, gateway, session, steps)
    assert done.status == "failed" and done.code == "outcome_not_verified"
    assert len(browser.sent) == 1  # the act did run: the partial failure is reported, not hidden
    assert done.outcomes and done.outcomes[-1].status == "done"  # the owner can see the act that happened


def test_an_expect_step_with_no_act_directly_before_it_is_refused_before_anything_runs():
    browser, gateway, session = world("Thank you for your order 4471")
    for steps in (
        [("open", f"{SHOP}/form"), ("expect", "order 4471")],
        [("open", f"{SHOP}/form"), ("press", "#order"), ("fill", "#email", "x@example.invalid"), ("expect", "order")],
        [("open", f"{SHOP}/form"), ("expect", "")],
    ):
        result = run_steps(browser, gateway, session, steps)
        assert result.status == "failed" and result.code == "unknown_step", steps
    assert browser.sent == [] and browser.opened == []  # refused before the first step ran


def test_a_phrase_must_appear_on_the_page_the_act_returned_not_on_an_earlier_one():
    browser, gateway, session = world("Thank you for your order 4471")
    steps = [("open", f"{SHOP}/form"), ("press", "#order"), ("expect", "Order form")]  # the earlier page had this text; the act's page does not
    done = approved(browser, gateway, session, steps)
    assert done.status == "failed" and done.code == "outcome_not_verified"


class _Cancelled(Exception):
    pass


def test_a_cancel_before_the_press_stops_the_run_and_nothing_is_sent():
    browser, gateway, session = world("Thank you for your order 4471")
    steps = [("open", f"{SHOP}/form"), ("press", "#order"), ("expect", "order 4471")]
    first = run_steps(browser, gateway, session, steps)  # the owner's approval is first asked for
    approval = first.outcomes[-1].approval_id
    assert gateway.grant(approval, by_owner=True)
    browser.opened.clear()  # only the cancelled run is checked below
    calls = {"n": 0}

    def cancel_at_the_press():
        calls["n"] += 1
        if calls["n"] >= 4:  # checkpoints: run start, open step start, after open, press step start: cancel as the press is about to run
            raise _Cancelled()

    with pytest.raises(_Cancelled):
        run(
            browser,
            steps,
            allowed_hosts=frozenset({"shop.example.invalid"}),
            gateway=gateway,
            session=session,
            approvals={1: approval},
            checkpoint=cancel_at_the_press,
        )
    assert browser.opened == [f"{SHOP}/form"] and browser.sent == []  # the page was opened, and the cancelled act was never sent


def test_a_verified_press_is_in_the_audit_with_its_outcome_and_the_approval_it_used():
    browser, gateway, session = world("Thank you for your order 4471")
    steps = [("open", f"{SHOP}/form"), ("press", "#order"), ("expect", "order 4471")]
    done = approved(browser, gateway, session, steps)
    assert done.status == "completed"
    presses = [entry for entry in gateway.audit if entry.action == "browser.press"]
    assert presses and presses[-1].outcome == "done" and presses[-1].approval_id is not None
