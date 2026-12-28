"""Useful Mail items for the Mail screen: only what the owner may need to act on, as structured fields for tiles.

SYNTHETIC fixtures only (invented senders, subjects and bodies). The answer carries kind, sender, date, a money amount
and a due date for bills. No subject, no body text, no preview, no mailbox id and no read state.
"""

from __future__ import annotations

import copy

import pytest
from test_mail import MEETING, box, build, make

from atlas_core import contracts
from atlas_core.access import AllowAll
from atlas_core.mail import useful_kind
from atlas_core.policy import PermissionRevoked

BILL = {
    "message_id": "msg-bill@example.invalid",
    "sender": "billing@example.invalid",
    "date": "2026-06-01T09:00:00+00:00",
    "subject": "Your invoice",
    "body": "Amount due 42.50 by 2026-06-20. BILL-SENTINEL-1",
}
TRAVEL = {
    "message_id": "msg-travel@example.invalid",
    "sender": "travel@example.invalid",
    "date": "2026-06-03T09:00:00+00:00",
    "subject": "Booking confirmed",
    "body": "Your flight leaves at 08:10. TRAVEL-SENTINEL-2",
}
PLAIN = {
    "message_id": "msg-plain@example.invalid",
    "sender": "friend@example.invalid",
    "date": "2026-06-04T09:00:00+00:00",
    "subject": "Hello",
    "body": "Just saying hi. PLAIN-SENTINEL-3",
}
REPLY = {
    "message_id": "msg-reply@example.invalid",
    "sender": "colleague@example.invalid",
    "date": "2026-06-05T09:00:00+00:00",
    "subject": "Plan",
    "body": "Could you confirm the room? REPLY-SENTINEL-4",
}


def test_only_actionable_mail_is_listed_newest_first_with_structured_fields(tmp_path):
    index, _ = make(tmp_path, box(BILL, TRAVEL, PLAIN, REPLY, copy.deepcopy(MEETING)))
    try:
        build(index)
        listed = index.list_useful(30)
        assert [row["kind"] for row in listed] == ["reply_owed", "appointment_travel", "bill"]
        assert [row["sender"] for row in listed] == ["colleague@example.invalid", "travel@example.invalid", "billing@example.invalid"]
        for row in listed:
            assert set(row) == {"source_id", "kind", "sender", "date", "amount", "due"}
            assert row["source_id"].startswith("m") and len(row["source_id"]) == 25
            assert row["date"].endswith("Z")
        bill = listed[2]
        assert bill["amount"] == "42.50" and bill["due"] == "2026-06-20"
        assert listed[0]["amount"] is None and listed[0]["due"] is None
        text = repr(listed)
        for sentinel in ("BILL-SENTINEL-1", "TRAVEL-SENTINEL-2", "PLAIN-SENTINEL-3", "REPLY-SENTINEL-4", "Your invoice", "msg-"):
            assert sentinel not in text
        assert index.list_useful(1) == listed[:1]
        assert index.list_useful(0) == []
    finally:
        index.close()


@pytest.mark.parametrize(
    ("subject", "body", "kind"),
    [
        ("Invoice 7", "payment due soon", "bill"),
        ("Reminder", "your appointment is on Monday", "appointment_travel"),
        ("Update", "Your parcel is out for delivery", "delivery"),
        ("Question", "Please reply by Friday", "reply_owed"),
        ("Notice", "The form deadline is tomorrow", "deadline"),
        ("Hello", "nothing to act on", None),
    ],
)
def test_the_rules_pick_one_kind_or_none(subject, body, kind):
    assert useful_kind(subject, body) == kind


def test_the_index_refuses_to_list_while_mail_is_not_permitted(tmp_path):
    index, _ = make(tmp_path, box(BILL))
    try:
        build(index)

        class Denied:
            def permitted(self, source_type: str) -> bool:
                return False

        index._access = Denied()
        with pytest.raises(PermissionRevoked):
            index.list_useful()
    finally:
        index.close()


def test_the_useful_mail_answers_validate_against_the_contract(tmp_path):
    index, _ = make(tmp_path, box(BILL, REPLY), access=AllowAll())
    try:
        build(index)
        contracts.validate("MailUseful", {"state": "available", "items": index.list_useful()}, "1.1")
        contracts.validate("MailUseful", {"state": "not_connected", "items": []}, "1.1")
        with pytest.raises(contracts.ContractError):
            contracts.validate("MailUseful", {"state": "available", "items": [], "subject": "x"}, "1.1")
    finally:
        index.close()
