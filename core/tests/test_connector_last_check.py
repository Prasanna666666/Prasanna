"""UC-027 / CON-01: the last successful check of a connection persists across a restart of the Core, and is bound to the link it was made for.

The owner's connection card shows when the service last answered. That moment is kept in the credential store next to the link (never in the
credential record itself), so a restart shows it until the next check; a disconnect or a new link never carries an old moment forward.

Synthetic data only: loopback address and placeholder tokens. No network: the adapter is a fake."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from atlas_core import contracts
from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets

ADDRESS = "http://127.0.0.1:9100/atlas"
TOKEN = "synthetic-token"
T1 = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
T2 = T1 + timedelta(hours=3)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class Adapter:
    def __init__(self) -> None:
        self.verdict = "ok"

    def check(self, credentials):
        return self.verdict if credentials.get("token") == TOKEN else "unauthorised"

    def read(self, scope, credentials):
        return {}

    def act(self, action, payload, credentials):
        raise OSError("not used")


def _hub(secrets: MemorySecrets, adapter: Adapter, clock: Clock) -> ConnectorHub:
    """A Core started on this data: a fresh hub over the same credential store, as after a restart."""
    return ConnectorHub(ActionGateway(), secrets, {"work": adapter}, clock=clock, owner_is_active=lambda _: True)


def _last_ok(hub: ConnectorHub) -> str | None:
    return next(row for row in hub.listing()["connectors"] if row["id"] == "work")["last_ok_at"]


def test_the_last_successful_check_is_still_shown_after_a_restart_until_the_next_check():
    secrets, adapter, clock = MemorySecrets(), Adapter(), Clock(T1)
    first = _hub(secrets, adapter, clock)
    assert first.link("work", {"address": ADDRESS, "token": TOKEN})["state"] == "connected"
    assert _last_ok(first) == T1.isoformat()

    adapter.verdict = "unreachable"
    clock.now = T2
    assert first.check("work")["state"] == "needs_attention"
    assert _last_ok(first) == T1.isoformat()  # a failed check does not move the last successful one

    restarted = _hub(secrets, adapter, Clock(T2 + timedelta(days=1)))
    shown = next(row for row in restarted.listing()["connectors"] if row["id"] == "work")
    assert shown["state"] == "needs_attention" and shown["problem"] == "unverified"  # nothing is trusted until a check in this run
    assert shown["last_ok_at"] == T1.isoformat()
    assert contracts.validate("ConnectorList", restarted.listing(), "1.1") is None

    adapter.verdict = "ok"
    assert restarted.check("work")["state"] == "connected"
    assert _last_ok(restarted) == (T2 + timedelta(days=1)).isoformat()
    assert _last_ok(_hub(secrets, adapter, Clock(T2))) == (T2 + timedelta(days=1)).isoformat()


def test_disconnect_removes_the_persisted_check():
    secrets, adapter, clock = MemorySecrets(), Adapter(), Clock(T1)
    hub = _hub(secrets, adapter, clock)
    hub.link("work", {"address": ADDRESS, "token": TOKEN})
    hub.unlink("work")

    assert _last_ok(_hub(secrets, adapter, clock)) is None
    assert _last_ok(hub) is None


def test_a_new_link_never_inherits_the_check_of_an_earlier_link():
    secrets, adapter, clock = MemorySecrets(), Adapter(), Clock(T1)
    _hub(secrets, adapter, clock).link("work", {"address": ADDRESS, "token": TOKEN})

    clock.now = T2
    adapter.verdict = "unreachable"
    relinked = _hub(secrets, adapter, clock)
    assert relinked.link("work", {"address": ADDRESS, "token": TOKEN})["state"] == "needs_attention"

    assert _last_ok(_hub(secrets, adapter, clock)) is None  # the new link has never answered
    assert _last_ok(relinked) is None


def test_a_stored_check_is_labelled_as_from_before_the_restart_until_checked_again():
    from atlas_connections_web import _checked

    secrets, adapter, clock = MemorySecrets(), Adapter(), Clock(T1)
    first = _hub(secrets, adapter, clock)
    assert first.link("work", {"address": ADDRESS, "token": TOKEN})["last_ok_before_restart"] is False
    restarted = _hub(secrets, adapter, Clock(T2))
    shown = next(row for row in restarted.listing()["connectors"] if row["id"] == "work")
    assert shown["last_ok_before_restart"] is True
    assert "before restart; not checked since restart" in _checked(shown["last_ok_at"], shown["last_ok_before_restart"])
    again = restarted.check("work")
    assert again["last_ok_before_restart"] is False and "restart" not in _checked(again["last_ok_at"], again["last_ok_before_restart"])
    assert contracts.validate("ConnectorList", restarted.listing(), "1.1") is None
