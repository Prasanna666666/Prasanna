"""CON-06: web acts run through the real browser executor, not a fake one. SYNTHETIC pages in FakeBrowser; the live Chromium
check is in test_browser_live_actions.py. An act's page must be on an allowed host, and a refusal before the press sends nothing."""

from __future__ import annotations

import pytest

from atlas_core import web_task as wt
from atlas_core.actions import ActionGateway
from atlas_core.browser import FakeBrowser

SHOP = "https://shop.example.invalid"
ALLOWED = frozenset({"shop.example.invalid"})


def gateway_with(browser):
    gateway = ActionGateway()
    wt.register(gateway, wt.browser_executor(browser, ALLOWED))
    return gateway


def buy(url=f"{SHOP}/order", selector="#order", fields=None):
    return {"action": "buy", "payload": {"url": url, "selector": selector, "fields": fields or {"#email": "owner@example.invalid"}}}


def test_an_approved_buy_opens_its_page_types_its_fields_presses_its_control_and_reports_the_page_reached():
    browser = FakeBrowser({f"{SHOP}/order": "Order form"})
    gateway = gateway_with(browser)
    _reads, acts = wt.split([{"kind": "act", **buy()}], is_public=lambda u: True)
    bundle = wt.prepare(gateway, acts, "task-1")
    assert bundle["items"][0]["payload"]["fields"] == {"#email": "owner@example.invalid"}  # the owner sees the exact payload
    assert browser.opened == []  # nothing has run yet
    assert wt.approve(gateway, bundle) == {"done": ["buy"], "stopped_at": None, "code": "all_done"}
    assert browser.opened == [f"{SHOP}/order"]
    assert browser.sent == [
        {"url": f"{SHOP}/order", "selector": "#order", "fields": {"#email": "owner@example.invalid"}}
    ]  # the approved fields and control, exactly


def test_an_act_on_a_host_the_owner_did_not_allow_is_refused_and_nothing_is_opened_or_pressed():
    browser = FakeBrowser({})
    gateway = gateway_with(browser)
    bad = buy(url="https://elsewhere.example.invalid/order")
    _, acts = wt.split([{"kind": "act", **bad}], is_public=lambda u: True)
    bundle = wt.prepare(gateway, acts, "task-2")
    result = wt.approve(gateway, bundle)
    assert result["done"] == [] and result["stopped_at"] == "buy" and result["code"] == "failed"
    assert browser.opened == [] and browser.sent == []  # refused before the browser was touched


def test_a_redirect_off_the_allowed_host_before_the_press_stops_the_act_before_anything_is_sent():
    browser = FakeBrowser({}, {f"{SHOP}/order": "https://elsewhere.example.invalid/checkout"})
    gateway = gateway_with(browser)
    _, acts = wt.split([{"kind": "act", **buy()}], is_public=lambda u: True)
    result = wt.approve(gateway, wt.prepare(gateway, acts, "task-3"))
    assert result["done"] == [] and result["stopped_at"] == "buy"
    assert browser.sent == []  # the control was never pressed


def test_a_failed_act_stops_the_list_and_the_later_acts_do_not_run():
    browser = FakeBrowser({})
    real_press = browser.press

    def press(selector, expect=None):
        if selector == "#send":
            raise OSError("control_missing")  # the second act's control is not on its page
        return real_press(selector, expect)

    browser.press = press
    gateway = gateway_with(browser)
    second = {"action": "send", "payload": {"url": f"{SHOP}/send", "selector": "#send", "fields": {}}}
    third = {"action": "book", "payload": {"url": f"{SHOP}/book", "selector": "#book", "fields": {}}}
    _, acts = wt.split([{"kind": "act", **buy()}, {"kind": "act", **second}, {"kind": "act", **third}], is_public=lambda u: True)
    result = wt.approve(gateway, wt.prepare(gateway, acts, "task-4"))
    assert result["done"] == ["buy"] and result["stopped_at"] == "send"  # the first act ran; the list stopped at the failing one
    assert f"{SHOP}/book" not in browser.opened  # the third act never ran


@pytest.mark.parametrize("payload", [{"url": f"{SHOP}/x"}, {"url": f"{SHOP}/x", "selector": "", "fields": {}}, {"url": 3, "selector": "#a", "fields": {}}])
def test_a_malformed_act_payload_is_refused_without_touching_the_browser(payload):
    browser = FakeBrowser({})
    run = wt.browser_executor(browser, ALLOWED)
    from atlas_core.actions import ActionNotPerformed

    with pytest.raises(ActionNotPerformed):
        run("buy", payload)
    assert browser.opened == [] and browser.sent == []
