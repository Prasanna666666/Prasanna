"""NOT-01 and SRC-09: the owner's bills, trips and waiting approvals each raise a content-free notice with a switch of its own, and the website's Settings
shows those switches and every source once. Synthetic data only."""

from datetime import UTC, datetime
from types import SimpleNamespace

import atlas_setup_web as web
import pytest
from test_domains import DomainWorld
from test_operations_api import OpsWorld

from atlas_core.records import InMemoryRecords, Record
from atlas_core.watchers import CATEGORIES, approvals_waiting, trips_starting

NOW = datetime(2026, 12, 14, 11, tzinfo=UTC)
TRIP = {"record_id": "trip-one", "at": "2026-12-15T09:00:00+00:00"}


def _bill(name, day):
    return Record(name, "finance", day, "private-payee", {"kind": "planned_bill", "amount": "987.65", "currency": "EUR"})


def _kinds(core):
    return [n["kind"] for n in core.notifications.listing()["notifications"]]


def test_a_planned_bill_is_told_once_under_its_grant_and_never_with_its_content(tmp_path):
    world = DomainWorld(tmp_path)
    world.clock.now = NOW
    world.sources["finance"] = InMemoryRecords("finance", [_bill("bill-soon", "2026-12-16"), _bill("bill-later", "2027-01-20")])
    core = world.build()
    try:
        assert core.watch() == 0  # nothing is read without the owner's grant
        world.enable(core, "finance")
        assert core.watch() == 1 and _kinds(core) == ["bill_due"] and core.watch() == 0
        said = repr(core.notifications.listing())
        assert not any(private in said for private in ("private-payee", "987.65", "bill-soon", "grant_id"))
        core.designation.withdraw("finance", "withdraw-bill-notice")
        assert _kinds(core) == []
    finally:
        world.close()


def test_a_bill_notice_that_is_switched_off_is_not_raised(tmp_path):
    world = DomainWorld(tmp_path)
    world.clock.now = NOW
    world.sources["finance"] = InMemoryRecords("finance", [_bill("bill-soon", "2026-12-16")])
    core = world.build()
    try:
        world.enable(core, "finance")
        core.notifications.set_category("bill_due", False)
        assert core.watch() == 0 and _kinds(core) == []
    finally:
        world.close()


def test_a_trip_that_starts_tomorrow_is_told_and_its_switch_stops_only_trips(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        soon = world.clock().replace(hour=9, minute=0, second=0, microsecond=0)
        start = soon.replace(day=soon.day + 1).isoformat()
        core.edits.create(Record("trip-one", "travel", start, "Synthetic trip", {"starts": start}))
        core.notifications.set_category("trip_starting", False)
        core.watch()
        assert "trip_starting" not in _kinds(core)
        core.notifications.set_category("trip_starting", True)
        core.watch()
        assert _kinds(core).count("trip_starting") + sum(n.kind == "trip_starting" for n in core.notifications.held) == 1
    finally:
        world.close()


def test_an_approval_notice_carries_its_id_only_and_goes_once_it_was_decided(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert core._notification_grant_current("approval_waiting", "never-made", None) is False
        assert core.notifications.offer(approvals_waiting(["never-made"])[0]) == "refused"
    finally:
        world.close()
    assert [(n.kind, n.record_id) for n in approvals_waiting(["a-1"])] == [("approval_waiting", "a-1")]
    assert trips_starting([TRIP])[0].dedupe_key == "trip:trip-one:2026-12-15"


def _page(tmp_path, sources=(), off=()):
    replies = {
        "/v1/sources": {"sources": list(sources)},
        "/v1/notifications": {"notifications": [], "categories": [{"category": c, "on": c not in off} for c in CATEGORIES]},
    }
    link = SimpleNamespace(fetch=replies.get, post=lambda *_: None)
    return web.settings_page(SimpleNamespace(docs=tmp_path, photos=tmp_path, core_link=link)).decode()


def test_settings_has_one_switch_for_each_kind_the_core_can_raise(tmp_path):
    page = _page(tmp_path, off=("trip_starting",))
    assert page.count("action='/setup/notify'") == len(CATEGORIES)
    assert "aria-checked='true' aria-label='Notify: bill due'" in page and "aria-checked='true' aria-label='Notify: approval waiting'" in page
    assert "aria-checked='false' aria-label='Notify: trip starting'" in page


@pytest.mark.parametrize(
    ("status", "action", "words", "href"),
    [("connected", None, "Connected", None), ("not_connected", "allow", "Allow", "/consent"), ("not_connected", "connect", "Connect", "/mail/connect")],
)
def test_settings_lists_each_source_once_with_its_state_and_one_step(tmp_path, status, action, words, href):
    row = {"id": "mail", "title": "Gmail <b>", "status": status, "detail": "", "action": action, "explain_next": ""}
    page = _page(tmp_path, [row])
    assert page.count("<strong>Gmail &lt;b&gt;</strong>") == 1 and words in page
    assert href is None or f"<a class='soft' href='{href}'" in page
