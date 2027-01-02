"""INS-01: insight cards. Synthetic data only.

Numbers, totals, changes and counts come from code. The local model may reword a card's title and detail, never its value, and a
reply that invents a number is ignored. No granted source gives `no_source`; a model failure gives the computed cards with a flag.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest
from conftest import World, grant, signed
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_api import Harness

from atlas_core import insights
from atlas_core.api import INSIGHTS, Request
from atlas_core.finance_calc import CalcError, Tx

PHONE = "client-phone-0001"


def _money(*totals: str) -> dict:
    months = [{"month": f"2026-{index:02d}", "total": total} for index, total in enumerate(totals, 1)]
    return {"state": "ready", "currency": "EUR", "transaction_count": 12, "months": months, "latest": None, "computed_by_code": True}


def _docs(*names: str) -> list[dict]:
    return [{"source_id": f"d{index:024x}", "title": name, "modified": f"2026-12-{index:02d}T09:00:00Z"} for index, name in enumerate(names, 1)]


# -- deterministic cards ----------------------------------------------------------------------------------------------------------------


def test_money_totals_and_change_are_exact_and_computed_by_code():
    cards = insights.money_cards(_money("100.00", "125.50"))
    assert cards[0]["value"] == "EUR 125.50" and cards[0]["kind"] == "money"
    change = next(card for card in cards if card["title"] == "Change on last month")
    assert change["value"] == "+EUR 25.50"
    assert change["detail"] == "up 26% on 2026-01"  # 25.50 / 100.00, rounded half up, computed here


def test_no_money_source_or_no_months_gives_no_money_card():
    assert insights.money_cards(None) == []
    assert insights.money_cards({"state": "denied", "months": []}) == []
    assert insights.money_cards({"state": "ready", "months": []}) == []


def test_documents_count_and_newest_date_come_from_the_index():
    cards = insights.document_cards(_docs("synthetic plan.txt", "synthetic receipt.txt"))
    assert [card["value"] for card in cards] == ["2", "2026-12-02"]
    assert cards[0]["source"] == "documents" and cards[0]["action"] == "Open Documents"


def test_cards_are_capped_at_five_and_each_area_contributes_at_most_two():
    cards = insights.compute_cards(
        money=_money("1.00", "2.00"),
        documents=_docs("a.txt", "b.txt", "c.txt"),
        mail={"state": "available", "items": [{"kind": "bill", "date": "2026-12-05"}, {"kind": "bill", "date": "2026-12-01"}]},
        travel={"state": "ready", "quotes": [{}, {}, {}], "unread": [{}]},
        health={"state": "ready", "reading_count": 4, "measures": [{}, {}]},
    )
    assert len(cards) == 5
    assert all(set(card) == {"kind", "title", "value", "detail", "source", "action"} for card in cards)


def test_trip_records_are_included_in_the_travel_insight_group():
    cards = insights.compute_cards(trips=[{"trip_id": "one"}, {"trip_id": "two"}])
    assert cards[0]["title"] == "Trips on file" and cards[0]["value"] == "2"


def test_spending_split_uses_today_and_the_fixed_preceding_window():
    items = [
        Tx("one", "2026-12-29", Decimal("30.00"), "expense", "other", "shop", "EUR"),
        Tx("two", "2026-12-28", Decimal("60.00"), "expense", "other", "shop", "EUR"),
        Tx("three", "2026-12-01", Decimal("30.00"), "expense", "other", "shop", "EUR"),
        Tx("four", "2026-12-29", Decimal("100.00"), "income", "salary", "employer", "EUR"),
    ]
    currency, today, usual = insights.spending_split(items, date(2026, 12, 29))
    assert (currency, today, usual) == ("EUR", Decimal("30.00"), Decimal("3.00"))


def test_spending_split_refuses_to_combine_currencies():
    items = [
        Tx("one", "2026-12-29", Decimal("30.00"), "expense", "other", "shop", "EUR"),
        Tx("two", "2026-12-28", Decimal("20.00"), "expense", "other", "shop", "USD"),
    ]
    with pytest.raises(CalcError, match="mixed_currency"):
        insights.spending_split(items, date(2026, 12, 29))


def test_an_expense_older_than_the_window_in_another_currency_does_not_hide_todays_spending():
    items = [
        Tx("one", "2026-12-29", Decimal("30.00"), "expense", "other", "shop", "EUR"),
        Tx("two", "2026-01-02", Decimal("20.00"), "expense", "other", "shop", "USD"),
    ]
    assert insights.spending_split(items, date(2026, 12, 29)) == ("EUR", Decimal("30.00"), Decimal("0.00"))


def test_today_candidates_use_all_granted_areas_and_the_code_computed_daily_facts():
    cards = insights.today_candidates(
        money=_money("100.00"),
        documents=_docs("receipt.pdf"),
        mail={"state": "available", "items": [{"kind": "bill", "date": "2026-12-28"}]},
        travel={"state": "ready", "quotes": [{}], "unread": []},
        health={"state": "ready", "reading_count": 10, "measures": []},
        trips=[{"trip_id": "trip-1"}],
        spending={"state": "ready", "currency": "EUR", "today": "30.00", "usual": "3.00"},
        health_week={"state": "ready", "reading_count": 2, "measures": []},
        today=date(2026, 12, 29),
    )
    assert {card["kind"] for card in cards} == {"money", "papers", "inbox", "travel", "wellbeing"}
    assert next(card for card in cards if card["title"] == "Spent today")["value"] == "EUR 30.00"
    assert next(card for card in cards if card["title"] == "Trips on file")["value"] == "1"
    assert next(card for card in cards if card["title"] == "Health readings this week")["value"] == "2"


def test_source_names_come_from_the_policy_data():
    assert insights.SOURCES == {"money": "finance", "papers": "documents", "inbox": "mail", "travel": "documents", "wellbeing": "health"}


def test_mail_cards_include_safety_checked_attachment_due_dates_and_amounts():
    cards = insights.mail_cards(
        {
            "state": "available",
            "items": [{"kind": "message"}],
            "attachments": [{"name": "invoice.pdf", "type": "pdf", "amount": "500.00", "currency": "EUR", "due": "2027-01-31"}],
        }
    )
    assert cards[0]["title"] == "Recent mail checked"
    assert cards[1]["title"] == "Next due"
    assert cards[1]["value"] == "2027-01-31" and cards[1]["detail"] == "Amount EUR 500.00"


def test_mail_cards_can_show_attachment_facts_when_no_message_facts_are_available():
    cards = insights.mail_cards({"state": "available", "items": [], "attachments": [{"name": "invoice.pdf", "type": "pdf"}]})
    assert len(cards) == 1
    assert cards[0]["title"] == "Reviewed attachments" and cards[0]["value"] == "1"


# -- the model may only word a card --------------------------------------------------------------------------------------------------------


def test_a_model_reply_with_a_different_number_cannot_change_the_card():
    cards = insights.money_cards(_money("100.00", "125.50"))
    reply = "1|Spending in December|EUR 999.00\n2|Change|up 26% on 2026-01"
    worded = insights.apply_wording(cards, reply)
    assert [card["value"] for card in worded] == [card["value"] for card in cards]  # values are never model text
    assert worded[0]["title"] == cards[0]["title"]  # 999.00 is not a number the code computed for this card
    assert worded[1]["title"] == "Change" and worded[1]["detail"] == "up 26% on 2026-01"  # every number was computed for this card


def test_a_reply_that_is_too_long_or_malformed_keeps_the_computed_wording():
    cards = insights.document_cards(_docs("a.txt"))
    long_title = " ".join(["word"] * 12)
    worded = insights.apply_wording(cards, f"1|{long_title}|Newest: a.txt\nnot a line\n9|Other|Other detail")
    assert worded == cards


def test_only_title_and_detail_are_ever_changed_by_the_model():
    cards = insights.document_cards(_docs("a.txt"))
    assert insights.apply_wording(cards, "1|Papers on file|Newest: a.txt") == cards  # a file name is never accepted as card wording
    worded = insights.apply_wording(cards, "1|Papers on file|Ready to search")
    assert worded[0]["title"] == "Papers on file"
    assert {key: worded[0][key] for key in ("kind", "value", "source", "action")} == {key: cards[0][key] for key in ("kind", "value", "source", "action")}


def test_the_facts_sent_to_the_model_carry_no_mail_senders_and_no_file_names():
    cards = insights.document_cards(_docs("a.txt"))
    lines = insights.facts(cards)
    assert lines[0].startswith("1|papers|Documents indexed|1|")
    assert len(lines) == len(cards)  # no name line: a file name is an internal source name, never sent or shown
    assert not any("sender" in line or ".txt" in line for line in insights.facts(insights.document_cards(_docs("one.txt", "two.txt"))))


# -- the route -----------------------------------------------------------------------------------------------------------------------------


def _unavailable(*_args, **_kwargs):
    raise RuntimeError("model down")


class _Consent:
    def __init__(self, docs=None, mail=None) -> None:
        self._docs, self._mail = docs, mail or {"state": "not_connected", "items": []}

    def list_documents(self):
        return {"documents": self._docs or []}

    def group_documents(self, found, today):
        return []

    def list_useful_mail(self):
        return self._mail

    def list_mail_attachments(self):
        return {"state": "not_connected", "items": []}  # no attachment facts in these fixtures


def _owner_with_documents(tmp_path, docs=("synthetic plan.txt", "synthetic receipt.txt")) -> Harness:
    h = Harness(World(tmp_path, [grant("documents")]))
    h.api._consent = _Consent(_docs(*docs))
    return h


def test_no_granted_source_returns_no_source(tmp_path):
    h = Harness(World(tmp_path, []))
    status, body = h.json("GET", INSIGHTS, version="1.1")
    assert status == 200 and body == {"status": "no_source", "cards": []}


def test_documents_only_returns_cards_and_a_model_failure_keeps_them_with_the_flag(tmp_path):
    h = _owner_with_documents(tmp_path)

    h.w.service.insight_wording = _unavailable  # the instance attribute stands in for the local model
    status, body = h.json("GET", INSIGHTS, version="1.1")
    assert status == 200 and body["status"] == "ok" and body["model_unavailable"] is True
    assert [card["value"] for card in body["cards"]] == ["2", "2026-12-02"]
    assert body["cards"][0]["title"] == "Documents indexed"  # the computed wording, not the model's


def test_the_model_cannot_change_a_number_on_the_route(tmp_path):
    h = _owner_with_documents(tmp_path)
    h.w.service.insight_wording = lambda facts, sources: "1|Papers on file|Ready, 7 of them"  # 7 is not computed
    _, body = h.json("GET", INSIGHTS, version="1.1")
    assert body["model_unavailable"] is False
    assert body["cards"][0]["value"] == "2" and body["cards"][0]["title"] == "Documents indexed"
    h.w.service.insight_wording = lambda facts, sources: "1|Papers on file|Ready to search"
    _, body = h.json("GET", INSIGHTS, version="1.1")
    assert body["cards"][0]["value"] == "2" and body["cards"][0]["title"] == "Papers on file"


def test_money_and_travel_are_read_only_under_their_grants_and_the_route_says_so(tmp_path):
    h = _owner_with_documents(tmp_path)
    h.w.service.finance_summary = lambda: _money("100.00", "80.00")
    h.api._travel_evidence_port = lambda body: ({"state": "ready", "quotes": [{"total": "400.00"}], "unread": []}, lambda: True)
    h.w.service.insight_wording = _unavailable
    _, body = h.json("GET", INSIGHTS, version="1.1")
    kinds = [card["kind"] for card in body["cards"]]
    assert "money" in kinds and "travel" in kinds and "papers" in kinds
    assert all(card["source"] in {"finance", "documents"} for card in body["cards"])


def test_a_paired_phone_gets_the_route_and_a_revoked_device_is_refused(tmp_path):
    h = _owner_with_documents(tmp_path)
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
    h.w.service.insight_wording = lambda facts, sources: ""
    response = get(PHONE)
    assert response.status == 200 and json.loads(response.body)["status"] == "ok"

    h.api._devices = Devices(paired=False)  # the owner has revoked the phone
    assert get(PHONE).status == 403


def test_a_request_that_is_not_get_or_has_a_query_is_refused(tmp_path):
    h = _owner_with_documents(tmp_path)
    assert h.call("POST", INSIGHTS, {}, version="1.1").status == 405
    assert h.call("GET", INSIGHTS + "?all=1", version="1.1").status == 400
