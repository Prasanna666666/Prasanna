"""R8-P1-2 (CON-04, PRD-4-11, UC-L12): an approved browser press is bound to the exact form the owner saw (action, method and the
terms shown), and is revalidated immediately before it is submitted. SYNTHETIC pages in FakeBrowser; no network, no Chromium."""

from __future__ import annotations

from atlas_core.actions import ActionGateway
from atlas_core.browser import BrowserSession, FakeBrowser, register_browser_actions
from atlas_core.browser import run_browser_workflow as run

SHOP = "https://shop.example.invalid"
ORDER_PAGE = f"{SHOP}/form"
EUR_2 = {"action": f"{SHOP}/order", "method": "POST", "text": "Order form. Total EUR 2. Place order"}
EUR_9 = {"action": f"{SHOP}/order-9", "method": "POST", "text": "Order form. Total EUR 9. Place order"}
STEPS = [("open", ORDER_PAGE), ("fill", "#amount", "2"), ("press", "#order")]


class SwitchingBrowser(FakeBrowser):
    """`forms` is what the page's form is when each form() read happens; the last entry repeats."""

    def __init__(self, forms: list[dict[str, str]]) -> None:
        super().__init__({ORDER_PAGE: EUR_2["text"]})
        self.forms = list(forms)
        self.reads = 0

    def form(self, selector: str) -> tuple[str, str, str, list[list[str]]]:
        self.reads += 1
        current = self.forms[min(self.reads, len(self.forms)) - 1]
        return current["action"], current["method"], current["text"], [["amount", current["text"][-1:]]]


def world(forms: list[dict[str, str]]):
    browser = SwitchingBrowser(forms)
    gateway = ActionGateway()
    session = BrowserSession(browser)
    register_browser_actions(gateway, session)
    return browser, gateway, session


def run_steps(browser, gateway, session, approvals=None):
    return run(browser, STEPS, allowed_hosts=frozenset({"shop.example.invalid"}), gateway=gateway, session=session, approvals=approvals or {})


def test_form_switched_to_a_different_amount_after_approval_is_refused_and_nothing_is_submitted():
    # Preview: the page shows EUR 2. The owner approves that exact payload.
    browser, gateway, session = world([EUR_2])
    first = run_steps(browser, gateway, session)
    assert first.status == "needs_approval"
    approval = first.outcomes[-1].approval_id
    assert gateway.grant(approval, by_owner=True)

    # The page is switched to a different form (EUR 9, another action) with the same selector and typed values.
    browser.forms = [EUR_9]
    browser.reads = 0
    again = run_steps(browser, gateway, session, approvals={2: approval})
    assert again.status != "completed", again
    assert browser.sent == []  # the old approval is not used for the changed form; nothing was submitted


def test_form_changed_between_the_gateway_check_and_the_click_is_refused_before_submit():
    # The payload check sees EUR 2 (first read) and the approval matches it; the form changes again before the click (second read).
    browser, gateway, session = world([EUR_2, EUR_9])
    first = run_steps(browser, gateway, session)
    assert first.status == "needs_approval"
    approval = first.outcomes[-1].approval_id
    assert gateway.grant(approval, by_owner=True)

    browser.reads = 0
    browser.forms = [EUR_2, EUR_9]
    done = run_steps(browser, gateway, session, approvals={2: approval})
    assert done.status == "failed", done
    assert browser.sent == []
    assert done.outcomes and done.outcomes[-1].status in ("refused", "failed")


def test_an_unchanged_form_is_still_submitted_once_after_approval():
    browser, gateway, session = world([EUR_2])
    first = run_steps(browser, gateway, session)
    assert first.status == "needs_approval"
    approval = first.outcomes[-1].approval_id
    assert gateway.grant(approval, by_owner=True)

    browser.reads = 0
    done = run_steps(browser, gateway, session, approvals={2: approval})
    assert done.status == "completed", done
    assert len(browser.sent) == 1
