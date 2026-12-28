"""INS-01 / PAGE-01: mail attachment facts in the insight cards and the Money and Documents pages. SYNTHETIC mail and attachments only.

Numbers are computed by code from the attachment index entries. The model may reword a card; it cannot change a number, and it never receives a
sender or an attachment name as card text.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path

from conftest import World, grant, signed
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_api import Harness
from test_mail import INVOICE, MAIL, box, build
from test_mail_search import message

from atlas_core import insights, mail_attachment_facts, mail_search, pages
from atlas_core.access import AllowAll
from atlas_core.api import INSIGHTS, Request
from atlas_core.errors import CoreError
from atlas_core.mail import MailIndex
from atlas_core.policy import PermissionRevoked
from atlas_core.rules import load_rules

PHONE = "client-phone-0001"
ATTACH_TYPE = load_rules().attachment_type
SYNTH_BILL = b"Synthetic invoice\nTotal 1250.50\nDue date: 2026-04-30\n"
SYNTH_NOTE = b"Synthetic note with no amount\n"


def _fact(name: str, amount: str | None = None, due: str | None = None, sender: str = "sender@example.invalid", sent: str = "2026-03-14") -> dict:
    return {"name": name, "type": name.rsplit(".", 1)[-1], "date": sent, "sender": sender, "amount": amount, "due": due}


class Grants:
    """TEST ONLY: an access check whose denied source types a test can change after the index is built."""

    def __init__(self, *denied: str) -> None:
        self.denied = set(denied)

    def permitted(self, source_type: str) -> bool:
        return source_type not in self.denied


# -- extraction: facts come from the stored lines only -----------------------------------------------------------------------------------------


def test_a_searched_attachment_gives_name_type_date_sender_amount_and_due_date():
    entries = [{"name": "bill.txt", "status": "searched", "reason": "", "lines": ["Synthetic invoice", "Total 1250.50", "Due date: 2026-04-30"]}]
    facts = mail_attachment_facts.attachment_facts(entries, sender="billing@example.invalid", sent="2026-03-14")
    assert facts == [{"name": "bill.txt", "type": "txt", "date": "2026-03-14", "sender": "billing@example.invalid", "amount": "1250.50", "due": "2026-04-30"}]


def test_an_attachment_that_was_not_searched_gives_no_fact_and_a_missing_amount_or_due_date_is_none():
    entries = [
        {"name": "scan.png", "status": "not_searched", "reason": "format_not_supported", "lines": []},
        {"name": "note.txt", "status": "searched", "reason": "", "lines": ["Hello", "Due date: 2026-13-45"]},
    ]
    facts = mail_attachment_facts.attachment_facts(entries, sender="a@example.invalid", sent="2026-03-14")
    assert [f["name"] for f in facts] == ["note.txt"]
    assert facts[0]["amount"] is None and facts[0]["due"] is None  # an invalid day is never a due date


def test_the_money_total_is_exact_and_facts_without_an_amount_add_nothing():
    facts = [_fact("a.txt", "1250.50"), _fact("b.txt", None), _fact("c.txt", "0.10")]
    assert mail_attachment_facts.total_amount(facts) == Decimal("1250.60")


# -- cards: computed numbers, no sender or name as card text -----------------------------------------------------------------------------------


def test_attachment_cards_are_computed_from_the_facts_and_carry_no_sender():
    facts = [_fact("a.txt", "1250.50", "2026-04-30", sender="secret-sender@example.invalid"), _fact("b.txt", None, "2026-05-02")]
    cards = insights.attachment_cards(facts)
    assert [c["value"] for c in cards] == ["2", "2026-04-30"]
    assert cards[0]["detail"] == "1 with an amount, 2 with a due date"
    assert cards[1]["detail"] == "Bills total 1,250.50"
    assert all("secret-sender" not in str(c) and "a.txt" not in str(c) for c in cards)


def test_no_attachment_facts_give_no_attachment_card():
    assert insights.attachment_cards([]) == []
    assert insights.attachment_cards(None) == []
    assert insights.compute_cards(mail={"state": "available", "items": [], "attachments": []}) == []


def test_the_model_cannot_change_a_number_in_an_attachment_card():
    cards = insights.attachment_cards([_fact("a.txt", "1250.50", "2026-04-30")])
    # 999.99 is not computed for this card: the computed wording stays.
    kept = insights.apply_wording(cards, "2|Bill total|Total 999.99")
    assert kept[1]["detail"] == "Bills total 1,250.50" and kept[1]["title"] == "Next attachment due"
    # the same card may be reworded when it invents no number
    reworded = insights.apply_wording(cards, "2|Next bill|Earliest bill is due")
    assert reworded[1]["value"] == "2026-04-30" and reworded[1]["title"] == "Next bill"


def test_the_facts_sent_to_the_model_contain_the_computed_card_lines_only():
    cards = insights.compute_cards(
        mail={"state": "available", "items": [], "attachments": [_fact("a.txt", "1250.50", "2026-04-30", sender="x@example.invalid")]}
    )
    lines = insights.facts(cards)
    assert any(line.startswith("2|inbox|Next attachment due|2026-04-30|Bills total 1,250.50") for line in lines)
    assert not any("x@example.invalid" in line or "a.txt" in line for line in lines)


# -- pages: facts as visuals ---------------------------------------------------------------------------------------------------------------------


def test_the_money_page_lists_the_priced_bills_with_their_exact_total():
    money = {
        "state": "ready",
        "currency": "EUR",
        "months": [{"month": "2026-03", "total": "10.00"}, {"month": "2026-04", "total": "20.00"}],
        "transaction_count": 2,
    }
    attached = [_fact("bill.txt", "1250.50", "2026-04-30"), _fact("note.txt", None)]
    body = pages.build("money", {"money": money, pages.ATTACHMENTS_KEY: attached}, [])
    bills = [v for v in body["visuals"] if v["title"] == "Bills in mail attachments"]
    assert len(bills) == 1 and bills[0]["value"] == "EUR 1,250.50"
    assert bills[0]["items"] == [{"label": "bill.txt", "value": "EUR 1250.50 due 2026-04-30"}]


def test_the_documents_page_lists_every_attachment_with_sender_date_and_due_date():
    body = pages.build(
        "documents",
        {
            "papers": [{"title": "plan.txt", "modified": "2026-02-01T00:00:00+00:00"}],
            pages.ATTACHMENTS_KEY: [_fact("bill.txt", "1.00", "2026-04-30", sender="s@example.invalid")],
        },
        [],
    )
    visual = next(v for v in body["visuals"] if v["title"] == "Mail attachments")
    assert visual["value"] == "1" and visual["items"] == [{"label": "bill.txt", "value": "s@example.invalid · 2026-03-14 · due 2026-04-30"}]


def test_attachment_facts_are_not_a_page_area_for_other_pages():
    body = pages.build("photos", {pages.ATTACHMENTS_KEY: [_fact("bill.txt", "1.00")]}, [])
    assert all(v["title"] != "Mail attachments" for v in body["visuals"])


# -- the mail index: both grants, read-only ----------------------------------------------------------------------------------------------------


def _indexed_with_attachments(tmp_path: Path, access) -> tuple[MailIndex, mail_search.AttachmentIndex]:
    store = mail_search.AttachmentIndex(tmp_path / "att", os.urandom(32))
    index = MailIndex(tmp_path / "mail.db", "k" * 64, box(INVOICE), MAIL, access=access, attachment_store=store)
    build(index)
    row = index._conn.execute("SELECT source_id, content_sha FROM msgs WHERE status='indexed'").fetchone()
    raw = message(
        "ignored",
        "billing@example.invalid",
        "2026-03-14T09:30:00+00:00",
        "Invoice",
        "See attached.",
        [
            ("bill.txt", "text/plain", SYNTH_BILL),
            ("note.txt", "text/plain", SYNTH_NOTE),
            ("scan.png", "image/png", b"\x89PNG synthetic"),
        ],
    )["raw"]
    store.ensure(row["source_id"], row["content_sha"], raw)
    return index, store


def test_no_mail_grant_means_no_attachment_facts(tmp_path):
    grants = Grants()
    index, _ = _indexed_with_attachments(tmp_path, grants)
    grants.denied.add(load_rules().mail_index_source)
    try:
        index.list_attachment_facts()
    except PermissionRevoked:
        pass  # the mail grant itself is gone: the read is refused
    else:
        raise AssertionError("a revoked mail grant must refuse the read")


def test_no_attachment_grant_means_no_attachment_facts(tmp_path):
    grants = Grants()
    index, _ = _indexed_with_attachments(tmp_path, grants)
    assert index.list_attachment_facts() != []
    grants.denied.add(ATTACH_TYPE)
    assert index.list_attachment_facts() == []


def test_with_both_grants_the_attachment_facts_come_from_the_stored_entries(tmp_path):
    index, _ = _indexed_with_attachments(tmp_path, AllowAll())
    facts = index.list_attachment_facts()
    names = [f["name"] for f in facts]
    assert names == ["bill.txt", "note.txt"]  # the image was not searched: no fact
    bill = facts[0]
    assert bill["amount"] == "1250.50" and bill["due"] == "2026-04-30"
    assert bill["sender"] == INVOICE["sender"] and bill["date"].startswith("2026-03-14")  # the sender is the message row's stored From
    assert facts[1]["amount"] is None and facts[1]["due"] is None


def test_a_stored_entry_for_an_older_message_version_is_never_used(tmp_path):
    index, store = _indexed_with_attachments(tmp_path, AllowAll())
    source_id = index._conn.execute("SELECT source_id FROM msgs WHERE status='indexed'").fetchone()["source_id"]
    assert store.stored(source_id, "0" * 64) is None  # a different version gives nothing
    assert index.list_attachment_facts() != []


def test_the_accessor_writes_nothing_to_the_attachment_store(tmp_path):
    index, _store = _indexed_with_attachments(tmp_path, AllowAll())
    before = sorted(p.name for p in (tmp_path / "att").iterdir())
    index.list_attachment_facts()
    assert sorted(p.name for p in (tmp_path / "att").iterdir()) == before


def test_a_mail_index_without_a_store_gives_no_facts(tmp_path):
    index = MailIndex(tmp_path / "mail.db", "k" * 64, box(INVOICE), MAIL, access=AllowAll())
    build(index)
    assert index.list_attachment_facts() == []


# -- the route: owner gets the facts under the grants; a paired device never does -----------------------------------------------------------------


class _Consent:
    def __init__(self, mail=None, attachments=None) -> None:
        self._mail = mail or {"state": "not_connected", "items": []}
        self._attachments = attachments or {"state": "not_connected", "items": []}

    def list_documents(self):
        return {"documents": []}

    def list_useful_mail(self):
        return self._mail

    def list_mail_attachments(self):
        return self._attachments


def _owner(tmp_path, consent: _Consent) -> Harness:
    h = Harness(World(tmp_path, [grant("documents")]))
    h.api._consent = consent
    h.w.service.insight_wording = lambda facts, sources: ""
    return h


def test_no_mail_grant_gives_no_attachment_card_on_the_route(tmp_path):
    h = _owner(tmp_path, _Consent(attachments={"state": "not_connected", "items": []}))
    _, body = h.json("GET", INSIGHTS, version="1.1")
    assert all(card["title"] not in {"Mail attachments", "Attachment amounts", "Next attachment due"} for card in body["cards"])


def test_with_the_grants_the_route_shows_attachment_cards(tmp_path):
    attachments = {"state": "available", "items": [_fact("bill.txt", "1250.50", "2026-04-30")]}
    h = _owner(tmp_path, _Consent(mail={"state": "available", "items": []}, attachments=attachments))
    _, body = h.json("GET", INSIGHTS, version="1.1")
    titles = [card["title"] for card in body["cards"]]
    assert "Mail attachments" in titles and "Next attachment due" in titles
    due = next(card for card in body["cards"] if card["title"] == "Next attachment due")
    assert due["value"] == "2026-04-30" and due["detail"] == "Bills total 1,250.50"
    assert all("bill.txt" not in json.dumps(card) for card in body["cards"])


def test_the_model_cannot_change_a_number_on_the_route(tmp_path):
    attachments = {"state": "available", "items": [_fact("bill.txt", "1250.50", "2026-04-30")]}
    h = _owner(tmp_path, _Consent(mail={"state": "available", "items": []}, attachments=attachments))
    _, before = h.json("GET", INSIGHTS, version="1.1")
    index = next(i + 1 for i, card in enumerate(before["cards"]) if card["title"] == "Next attachment due")
    h.w.service.insight_wording = lambda facts, sources: f"{index}|Next bill|Bills total 999.99"
    _, body = h.json("GET", INSIGHTS, version="1.1")
    card = body["cards"][index - 1]
    # the line invents 999.99, so the whole reply line is refused and the computed wording stays
    assert (
        card["value"] == "2026-04-30"
        and card["detail"] == "Bills total 1,250.50"
        and card["title"] == "Next attachment due"
        and body["model_unavailable"] is False
    )


def test_a_paired_phone_never_gets_attachment_cards_and_a_revoked_phone_is_refused(tmp_path):
    attachments = {"state": "available", "items": [_fact("bill.txt", "1250.50", "2026-04-30")]}
    h = _owner(tmp_path, _Consent(mail={"state": "available", "items": []}, attachments=attachments))
    phone_key = Ed25519PrivateKey.generate()
    h.registry.register(PHONE, phone_key.public_key(), owner=False)

    class Devices:
        def __init__(self, paired: bool) -> None:
            self.paired = paired

        def is_paired_owner_device(self, device_id: str) -> bool:
            return self.paired

    def get(client: str):
        raw = b""
        head = signed(phone_key, "GET", INSIGHTS, raw, h.w.clock(), client=client, version="1.1")
        return h.api.handle(Request("GET", INSIGHTS, head, raw))

    h.api._devices = Devices(paired=True)
    response = get(PHONE)
    assert response.status == 200
    assert all(card["title"] != "Mail attachments" for card in json.loads(response.body)["cards"])

    h.api._devices = Devices(paired=False)  # the owner has revoked the phone
    assert get(PHONE).status == 403


def test_the_device_ceiling_refuses_mail_attachments_for_any_paired_device():
    # The mail source is open to devices by policy, but the attachment grant is not: the route reads mail only for the owner.
    assert load_rules().device_may_ask([ATTACH_TYPE]) is False


def test_a_refused_attachment_read_is_an_empty_list_on_the_route(tmp_path):
    class Refusing(_Consent):
        def list_mail_attachments(self):
            raise CoreError("source_denied")

    h = _owner(tmp_path, Refusing(mail={"state": "available", "items": []}))
    status, body = h.json("GET", INSIGHTS, version="1.1")
    assert status == 200 and all(card["title"] != "Mail attachments" for card in body["cards"])


def test_the_money_and_documents_pages_show_the_attachment_visuals(tmp_path):
    attachments = {"state": "available", "items": [_fact("bill.txt", "1250.50", "2026-04-30")]}
    h = _owner(tmp_path, _Consent(attachments=attachments))
    h.w.service.finance_summary = lambda: {"state": "ready", "currency": "EUR", "months": [{"month": "2026-04", "total": "1.00"}], "transaction_count": 1}
    _, money = h.json("GET", "/v1/pages/money", version="1.1")
    assert any(v["title"] == "Bills in mail attachments" and v["value"] == "EUR 1,250.50" for v in money["visuals"])
    _, documents = h.json("GET", "/v1/pages/documents", version="1.1")
    assert any(v["title"] == "Mail attachments" for v in documents["visuals"])
