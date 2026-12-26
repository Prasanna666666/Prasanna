"""DSK-02: clicking and typing in desktop apps runs only through the Action Gateway, with the owner's approval for the exact step, once."""

from __future__ import annotations

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.desktop_actions import CLICK_SCRIPT, TYPE_SCRIPT, MacDriver, register_desktop_actions
from atlas_core.desktop_bridge import DesktopError

WINDOWS = [{"app": "Notes", "title": "Shopping"}, {"app": "Calculator", "title": "Calculator"}]


class FakeDriver:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def click(self, app: str, window: str, button: str) -> None:
        self.calls.append(("click", app, window, button))

    def type(self, app: str, window: str, text: str) -> None:
        self.calls.append(("type", app, window, text))


@pytest.fixture
def world():
    driver = FakeDriver()
    windows = list(WINDOWS)
    gateway = ActionGateway()
    register_desktop_actions(gateway, driver, lister=lambda: windows)
    return gateway, driver, windows


def approved(gateway, name, payload, key):
    first = gateway.propose(name, payload, origin="owner_request", idempotency_key=key)
    assert first.status == "needs_approval" and first.category == 3
    assert first.exact_payload == payload
    assert gateway.grant(first.approval_id, by_owner=True)
    return first.approval_id


def test_a_click_is_not_run_without_approval_and_runs_once_with_it(world):
    gateway, driver, _ = world
    payload = {"app": "Calculator", "window": "Calculator", "button": "7"}
    approval = approved(gateway, "desktop.click", payload, "k1")
    assert driver.calls == []
    done = gateway.propose("desktop.click", payload, origin="owner_request", idempotency_key="k1", approval_id=approval)
    assert done.status == "done" and done.result == {"done": True, "app": "Calculator", "window": "Calculator", "button": "7"}
    again = gateway.propose("desktop.click", payload, origin="owner_request", idempotency_key="k1", approval_id=approval)
    assert again.status == "done" and driver.calls == [("click", "Calculator", "Calculator", "7")]  # replayed, never clicked twice


def test_typing_needs_approval_for_the_exact_text(world):
    gateway, driver, _ = world
    payload = {"app": "Notes", "window": "Shopping", "text": "milk, eggs"}
    approval = approved(gateway, "desktop.type", payload, "k2")
    changed = gateway.propose("desktop.type", dict(payload, text="milk, eggs, wire money"), origin="owner_request", idempotency_key="k3", approval_id=approval)
    assert changed.status != "done" and driver.calls == []
    done = gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="k2", approval_id=approval)
    assert done.status == "done" and done.result["typed_chars"] == len("milk, eggs")
    assert driver.calls == [("type", "Notes", "Shopping", "milk, eggs")]


def test_a_window_that_closed_after_approval_is_not_touched(world):
    gateway, driver, windows = world
    payload = {"app": "Notes", "window": "Shopping", "button": "Delete"}
    approval = approved(gateway, "desktop.click", payload, "k4")
    windows.clear()
    out = gateway.propose("desktop.click", payload, origin="owner_request", idempotency_key="k4", approval_id=approval)
    assert out.status in {"failed", "refused"} and driver.calls == []


def test_untrusted_content_cannot_click_or_type(world):
    gateway, driver, _ = world
    out = gateway.propose("desktop.type", {"app": "Notes", "window": "Shopping", "text": "hi"}, origin="untrusted_content", idempotency_key="k5")
    assert out.status == "refused" and driver.calls == []


@pytest.mark.parametrize(
    "payload",
    [
        {"app": "", "window": "Shopping", "text": "x"},
        {"app": "Notes", "window": "Shopping", "text": "x" * 501},
        {"app": "Notes\x07", "window": "Shopping", "text": "x"},
        {"app": "Notes", "window": "Shopping"},
    ],
)
def test_a_malformed_step_is_never_run(world, payload):
    gateway, driver, _ = world
    first = gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="bad")
    assert gateway.grant(first.approval_id, by_owner=True)
    out = gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="bad", approval_id=first.approval_id)
    assert out.status != "done" and driver.calls == []


def test_the_mac_scripts_are_fixed_and_values_go_as_arguments(monkeypatch):
    seen = []

    class Done:
        returncode = 0

    def fake_run(args, **kwargs):
        seen.append(args)
        assert "shell" not in kwargs
        return Done()

    monkeypatch.setattr("atlas_core.desktop_actions.subprocess.run", fake_run)
    text = '" & do shell script "rm -rf ~" & "'
    MacDriver().type("Notes", "Shopping", text)
    MacDriver().click("Calculator", "Calculator", "7")
    assert seen == [["osascript", "-e", TYPE_SCRIPT, "Notes", "Shopping", text], ["osascript", "-e", CLICK_SCRIPT, "Calculator", "Calculator", "7"]]
    assert text not in TYPE_SCRIPT


def test_typing_is_bound_to_the_approved_window_not_whatever_has_focus(monkeypatch):
    """Review addendum (DSK-02): the approved window travels to the native typing call and is checked as the front window.
    A second window that takes focus makes the call refuse, so nothing is typed into it."""
    seen = []

    class FocusedElsewhere:
        returncode = 1
        stderr = "execution error: window_not_focused (-2700)"

    def fake_run(args, **kwargs):
        seen.append(args)
        return FocusedElsewhere()

    monkeypatch.setattr("atlas_core.desktop_actions.subprocess.run", fake_run)
    with pytest.raises(DesktopError) as caught:
        MacDriver().type("Notes", "Shopping", "milk")
    assert caught.value.code == "window_not_focused"
    assert seen[0][3:] == ["Notes", "Shopping", "milk"]  # the approved window is part of the call, never dropped


def test_the_typing_script_checks_the_approved_window_before_it_types():
    lines = [line.strip() for line in TYPE_SCRIPT.splitlines()]
    assert "set winName to item 2 of argv" in lines and "set theText to item 3 of argv" in lines
    assert lines.index('if name of front window is not winName then error "window_not_focused"') < lines.index("keystroke theText")


def test_a_missing_permission_is_reported_and_nothing_is_typed(monkeypatch):
    class Denied:
        returncode = 1
        stderr = "execution error: Not authorized to send Apple events (-1743)"

    monkeypatch.setattr("atlas_core.desktop_actions.subprocess.run", lambda args, **kw: Denied())
    with pytest.raises(DesktopError) as caught:
        MacDriver().type("Notes", "Shopping", "x")
    assert caught.value.code == "permission_needed"


# DSK-02: a step runs only inside the owner's bounded desktop session (DSK-01): on, and on a window the owner chose.


def _session_world(chosen, enabled=True):
    from atlas_core.desktop_bridge import DesktopSession

    driver = FakeDriver()
    clock = {"now": 0.0}
    session = DesktopSession(lambda: list(WINDOWS), clock=lambda: clock["now"])
    if enabled:
        session.enable(chosen, ttl=300)
    gateway = ActionGateway()
    register_desktop_actions(gateway, driver, lister=lambda: list(WINDOWS), session=session)
    return gateway, driver


def test_a_click_on_a_window_the_owner_did_not_choose_is_not_run():
    gateway, driver = _session_world([{"app": "Notes", "window": "Shopping"}])
    payload = {"app": "Calculator", "window": "Calculator", "button": "7"}
    approval = approved(gateway, "desktop.click", payload, "s1")
    outcome = gateway.propose("desktop.click", payload, origin="owner_request", idempotency_key="s1", approval_id=approval)
    assert outcome.status != "done" and driver.calls == []


def test_no_step_runs_when_the_desktop_session_is_off():
    gateway, driver = _session_world([{"app": "Notes", "window": "Shopping"}], enabled=False)
    payload = {"app": "Notes", "window": "Shopping", "text": "milk"}
    approval = approved(gateway, "desktop.type", payload, "s2")
    outcome = gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="s2", approval_id=approval)
    assert outcome.status != "done" and driver.calls == []


def test_a_chosen_window_in_an_enabled_session_still_needs_approval_and_runs_once():
    gateway, driver = _session_world([{"app": "Notes", "window": "Shopping"}])
    payload = {"app": "Notes", "window": "Shopping", "text": "milk"}
    approval = approved(gateway, "desktop.type", payload, "s3")
    done = gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="s3", approval_id=approval)
    assert done.status == "done" and driver.calls == [("type", "Notes", "Shopping", "milk")]


# DSK-02 work and result: every step, performed or refused, is shown in the owner's session log. Typed text is never logged.


def _logged_world():
    """A gateway, a fake driver and the DSK-01 session they share, with the Notes window chosen and on."""
    from atlas_core.desktop_bridge import DesktopSession

    driver = FakeDriver()
    session = DesktopSession(lambda: list(WINDOWS), clock=lambda: 0.0)
    session.enable([{"app": "Notes", "window": "Shopping"}], ttl=300)
    gateway = ActionGateway()
    register_desktop_actions(gateway, driver, lister=lambda: list(WINDOWS), session=session)
    return gateway, driver, session


def test_the_session_log_shows_a_performed_step_without_the_typed_text():
    gateway, _driver, session = _logged_world()
    payload = {"app": "Notes", "window": "Shopping", "text": "secret milk"}
    approval = approved(gateway, "desktop.type", payload, "log1")
    assert gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="log1", approval_id=approval).status == "done"
    log = session.status()["steps"]
    assert log == [{"action": "desktop.type", "app": "Notes", "window": "Shopping", "outcome": "done"}]
    assert "secret milk" not in repr(log)


def test_a_refused_step_is_logged_with_its_reason():
    gateway, driver, session = _logged_world()
    payload = {"app": "Calculator", "window": "Calculator", "button": "7"}
    approval = approved(gateway, "desktop.click", payload, "log2")
    gateway.propose("desktop.click", payload, origin="owner_request", idempotency_key="log2", approval_id=approval)
    assert session.status()["steps"] == [{"action": "desktop.click", "app": "Calculator", "window": "Calculator", "outcome": "outside_desktop_session"}]
    assert driver.calls == []


def test_a_window_that_closed_is_logged_as_not_open():
    from atlas_core.desktop_bridge import DesktopSession

    driver = FakeDriver()
    windows = list(WINDOWS)
    session = DesktopSession(lambda: list(windows), clock=lambda: 0.0)
    session.enable([{"app": "Notes", "window": "Shopping"}], ttl=300)
    gateway = ActionGateway()
    register_desktop_actions(gateway, driver, lister=lambda: list(windows), session=session)
    payload = {"app": "Notes", "window": "Shopping", "button": "Delete"}
    approval = approved(gateway, "desktop.click", payload, "log3")
    windows.clear()
    gateway.propose("desktop.click", payload, origin="owner_request", idempotency_key="log3", approval_id=approval)
    assert session.status()["steps"] == [{"action": "desktop.click", "app": "Notes", "window": "Shopping", "outcome": "window_not_open"}]
    assert driver.calls == []


def test_an_unexpected_driver_failure_is_logged_as_unexpected_and_not_done():
    from atlas_core.desktop_bridge import DesktopSession

    class Broken(FakeDriver):
        def type(self, app, window, text):
            raise RuntimeError("boom")

    session = DesktopSession(lambda: list(WINDOWS), clock=lambda: 0.0)
    session.enable([{"app": "Notes", "window": "Shopping"}], ttl=300)
    gateway = ActionGateway()
    register_desktop_actions(gateway, Broken(), lister=lambda: list(WINDOWS), session=session)
    payload = {"app": "Notes", "window": "Shopping", "text": "x"}
    approval = approved(gateway, "desktop.type", payload, "log4")
    outcome = gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="log4", approval_id=approval)
    assert outcome.status != "done"  # the gateway treats it as ambiguous, never as performed
    assert session.status()["steps"][-1]["outcome"] == "unexpected_error"


def test_the_session_log_is_capped_and_cleared_when_a_new_session_starts():
    from atlas_core.desktop_bridge import MAX_SESSION_STEPS, DesktopSession

    session = DesktopSession(lambda: list(WINDOWS), clock=lambda: 0.0)
    session.enable([{"app": "Notes", "window": "Shopping"}], ttl=300)
    for index in range(MAX_SESSION_STEPS + 5):
        session.record_step("desktop.type", "Notes", "Shopping", f"step_{index}")
    steps = session.status()["steps"]
    assert len(steps) == MAX_SESSION_STEPS and steps[-1]["outcome"] == f"step_{MAX_SESSION_STEPS + 4}"
    session.enable([{"app": "Notes", "window": "Shopping"}], ttl=300)
    assert session.status()["steps"] == []


def test_a_step_is_refused_and_logged_while_the_session_is_paused():
    from atlas_core.desktop_bridge import DesktopSession

    driver = FakeDriver()

    clock = {"now": 0.0}
    session = DesktopSession(lambda: list(WINDOWS), clock=lambda: clock["now"])
    session.enable([{"app": "Notes", "window": "Shopping"}], ttl=300)
    session.pause()
    gateway = ActionGateway()
    register_desktop_actions(gateway, driver, lister=lambda: list(WINDOWS), session=session)
    payload = {"app": "Notes", "window": "Shopping", "text": "milk"}
    approval = approved(gateway, "desktop.type", payload, "s4")
    outcome = gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="s4", approval_id=approval)
    assert outcome.status != "done" and driver.calls == []
    assert session.status()["steps"][-1] == {"action": "desktop.type", "app": "Notes", "window": "Shopping", "outcome": "outside_desktop_session"}
    session.resume()
    approval = approved(gateway, "desktop.type", payload, "s5")
    done = gateway.propose("desktop.type", payload, origin="owner_request", idempotency_key="s5", approval_id=approval)
    assert done.status == "done" and driver.calls == [("type", "Notes", "Shopping", "milk")]
