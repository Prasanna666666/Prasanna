"""Today is dynamic: the candidates come from every granted source, the local model picks three to five and writes a headline for each, the
fallback is a fixed order, and no headline carries a file name. Synthetic data only: the trip, bill, reading, spending and document names are invented.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_insights import _Consent
from test_pages import _owner, _page

from atlas_core import insights
from atlas_core.errors import CoreError
from atlas_core.finance_calc import CalcError, Tx

TODAY = date(2026, 12, 28)
FILE_NAME = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z]{2,4}\b")
DOCS = ("synthetic-passport-scan.pdf", "synthetic-invoice.csv")
ALL_GRANTS = ["finance", "health", "documents", "travel"]


def _trip() -> dict:
    return {"trip": "t1", "title": "Synthetic conference", "destination": "Lisbon", "days_until": 5, "condition": "clear", "temperature_c": 14.2}


def _bills() -> dict:
    return {
        "state": "ready",
        "currency": "EUR",
        "transaction_count": 9,
        "months": [{"month": "2026-12", "total": "300.00"}],
        "month_end": {"as_of": "2026-12-01", "month_end": "2026-12-31", "balance": "500.00", "bills_due": "120.00", "bill_count": 2, "projected": "380.00"},
    }


def _week() -> dict:
    """The seven-day window: the newest reading is 61 bpm against a window average of 64."""
    measure = {"measure": "heart_rate", "unit": "bpm", "count": 3, "average": "64.00", "latest": {"date": "2026-12-27", "value": "61", "basis": "measured"}}
    return {"state": "ready", "reading_count": 3, "measures": [measure], "computed_by_code": True}


def _spending(today: str = "42.00", usual: str = "20.00") -> dict:
    return {"state": "ready", "currency": "EUR", "today": today, "usual": usual, "window_days": 30, "computed_by_code": True}


def _documents() -> list[dict]:
    return [
        {"source_id": "d" * 24, "title": DOCS[0], "modified": "2026-12-26T09:00:00Z"},
        {"source_id": "e" * 24, "title": DOCS[1], "modified": "2026-11-02T09:00:00Z"},
    ]


def _harness(tmp_path, grants=ALL_GRANTS):
    """The service answers as it does in the product: a source without its grant is `denied` and nothing is read."""
    h = _owner(tmp_path, grants)
    h.api._consent = _Consent(_documents())
    h.w.service.today_date = lambda: TODAY
    h.w.service.finance_summary = lambda: _bills() if "finance" in grants else {"state": "denied"}
    h.w.service.today_spending = lambda: _spending() if "finance" in grants else {"state": "denied"}
    h.w.service.health_summary = lambda days=None: _week() if "health" in grants else {"state": "denied", "reading_count": 0, "measures": []}
    h.api._trip_weather_facts = lambda: [_trip()] if "travel" in grants else []
    return h


def _spy_candidates(monkeypatch) -> list[list[dict]]:
    """Records the candidate cards the page computes, so a test compares the page with exactly what it was given."""
    seen: list[list[dict]] = []
    real = insights.today_candidates

    def spy(**kwargs):
        cards = real(**kwargs)
        seen.append(cards)
        return cards

    monkeypatch.setattr(insights, "today_candidates", spy)
    return seen


def _unavailable(*_args, **_kwargs) -> str:
    raise CoreError("model_unavailable")


def _file_name_in(card: dict) -> bool:
    return any(FILE_NAME.search(card[key]) for key in ("title", "value", "detail"))


# -- candidates ------------------------------------------------------------------------------------------------------------------------------------


def test_a_synthetic_trip_bill_and_reading_produce_candidates_with_their_facts():
    cards = insights.today_candidates(money=_bills(), documents=_documents(), trips=[_trip()], health_week=_week(), spending=_spending(), today=TODAY)
    titles = {card["title"] for card in cards}
    assert {"Next trip", "Bills due this month", "Health readings this week", "Spent today", "Recent documents"} <= titles
    assert next(c for c in cards if c["title"] == "Next trip")["detail"] == "Lisbon · 5 days to go"
    week = next(c for c in cards if c["title"] == "Health readings this week")  # a count only: no reading is interpreted
    assert week["value"] == "3" and week["detail"] == "Recorded in the last seven days"
    spent = next(c for c in cards if c["title"] == "Spent today")
    assert spent["value"] == "EUR 42.00" and spent["detail"] == "Usual day: EUR 20.00"


def test_a_recent_document_counts_only_when_dated_in_the_last_seven_days():
    assert insights.recent_document_card([{"title": DOCS[1], "modified": "2026-11-02T09:00:00Z"}], TODAY) == []
    recent = insights.recent_document_card([{"title": DOCS[0], "modified": "2026-12-26T09:00:00Z"}], TODAY)
    assert recent[0]["value"] == "1" and recent[0]["detail"] == "Newest dated 2026-12-26"


def test_the_usual_day_is_the_mean_expense_of_the_thirty_days_before_and_income_is_left_out_and_currencies_are_never_mixed():
    txs = [
        Tx("r1", "2026-12-28", Decimal("42.00"), "expense", "food", "m", "EUR"),
        Tx("r2", "2026-11-27", Decimal("300.00"), "expense", "food", "m", "EUR"),  # outside the thirty days before today
        Tx("r3", "2026-12-01", Decimal("60.00"), "expense", "food", "m", "EUR"),
        Tx("r4", "2026-12-02", Decimal("999.00"), "income", "pay", "m", "EUR"),
    ]
    currency, today, usual = insights.spending_split(txs, TODAY)
    assert (currency, today) == ("EUR", Decimal("42.00"))
    assert usual == Decimal("60.00") / 30
    with pytest.raises(CalcError, match="mixed_currency"):
        insights.spending_split([*txs, Tx("r5", "2026-12-03", Decimal("10.00"), "expense", "food", "m", "USD")], TODAY)


def test_a_source_with_no_data_gives_no_candidate():
    assert insights.today_candidates(today=TODAY) == []
    assert not any(c["kind"] == "money" for c in insights.today_candidates(health_week=_week(), today=TODAY))


# -- the model picks by index -----------------------------------------------------------------------------------------------------------------------


def test_the_model_picks_a_subset_by_index_and_writes_a_headline_for_each(tmp_path, monkeypatch):
    seen = _spy_candidates(monkeypatch)
    h = _harness(tmp_path)
    prompts: list[list[str]] = []

    def pick_by_index(instruction, facts, sources, choice):
        prompts.append(list(facts))
        picks = {1: "Trip in five days", 4: "Spending above a usual day", 5: "Heart rate eased this week"}
        return "\n".join(f"{index}|{text}" for index, text in picks.items())

    h.w.service._insight_plan = pick_by_index
    _, body = _page(h, "today")
    assert body["model_unavailable"] is False
    assert len(prompts) == 1 and len(prompts[0]) == len(seen[-1])  # the model saw each candidate, once, as a numbered line
    assert [card["title"] for card in body["insights"]] == ["Trip in five days", "Spending above a usual day", "Heart rate eased this week"]


def test_the_model_is_given_only_numbered_candidate_facts_and_no_file_name(tmp_path):
    h = _harness(tmp_path)
    prompts: list[list[str]] = []
    h.w.service._insight_plan = lambda instruction, facts, sources, choice: prompts.append(list(facts)) or "1|Trip in five days"
    _page(h, "today")
    assert prompts and all(re.match(r"^\d+\|[a-z]+\|", line) for line in prompts[0])
    assert not any(FILE_NAME.search(line) for line in prompts[0])


# -- fallback ----------------------------------------------------------------------------------------------------------------------------------------


def test_the_fallback_works_with_no_model_and_keeps_the_fixed_order(tmp_path, monkeypatch):
    seen = _spy_candidates(monkeypatch)
    h = _harness(tmp_path)
    h.w.service._insight_plan = _unavailable
    _, body = _page(h, "today")
    assert body["model_unavailable"] is True
    assert 3 <= len(body["insights"]) <= 5
    assert [card["title"] for card in body["insights"]] == [card["title"] for card in insights.today_mix(seen[-1])]


def test_a_model_that_names_no_valid_line_is_padded_to_three_items_in_fixed_order(tmp_path):
    h = _harness(tmp_path)
    h.w.service._insight_plan = lambda instruction, facts, sources, choice: "no picks at all"
    _, body = _page(h, "today")
    assert len(body["insights"]) == insights.TODAY_MIN == 3
    assert body["model_unavailable"] is False


# -- grants ----------------------------------------------------------------------------------------------------------------------------------------


def test_ungranted_sources_give_no_candidates_and_are_never_sent_to_the_model(tmp_path, monkeypatch):
    seen = _spy_candidates(monkeypatch)
    h = _harness(tmp_path, grants=["documents"])  # no Finance, Health or Travel grant
    sources_sent: list[list[str]] = []
    h.w.service._insight_plan = lambda instruction, facts, sources, choice: sources_sent.append(list(sources)) or ""
    _, body = _page(h, "today")
    assert {card["kind"] for card in seen[-1]} == {"papers"}
    assert {card["kind"] for card in body["insights"]} == {"papers"}
    assert all(set(sources) <= {insights.SOURCES["papers"]} for sources in sources_sent)


# -- headlines -----------------------------------------------------------------------------------------------------------------------------------------


def test_a_headline_with_a_file_name_a_link_or_an_invented_number_is_dropped():
    cards = insights.today_candidates(money=_bills(), documents=_documents(), trips=[_trip()], today=TODAY)
    bills = next(i for i, c in enumerate(cards) if c["title"] == "Bills due this month")
    reply = "\n".join(
        [
            f"1|Open {DOCS[0]} now",  # a file name
            "2|See https://example.invalid/offer",  # a link
            "3|Spend 999 today",  # a number the code did not compute for this card
            f"{bills + 1}|Bills due this month: 120.00",  # the code's own number for this card
            f"{bills + 1}|A second line for the same card",  # repeated: ignored
        ]
    )
    assert [index for index, _ in insights.parse_headlines(reply, cards)] == [bills]
    chosen = insights.today_pick(cards, reply)
    assert not any(_file_name_in(card) for card in chosen)
    assert len(chosen) >= insights.TODAY_MIN


def test_the_page_never_shows_more_than_five_items_or_a_file_name(tmp_path):
    h = _harness(tmp_path)
    words = [f"Headline {chr(ord('a') + i)}" for i in range(11)]  # no digits: a number must be one the code computed for its card
    h.w.service._insight_plan = lambda instruction, facts, sources, choice: "\n".join(f"{i}|{word}" for i, word in enumerate(words, 1))
    _, body = _page(h, "today")
    assert len(body["insights"]) == insights.TODAY_ITEMS == 5
    assert not any(_file_name_in(card) for card in body["insights"])


def test_today_is_refreshed_on_each_request_and_not_cached(tmp_path):
    h = _harness(tmp_path)
    h.w.service._insight_plan = _unavailable
    first = _page(h, "today")[1]["insights"]
    h.w.service.today_spending = lambda: _spending(today="5.00", usual="20.00")
    second = _page(h, "today")[1]["insights"]
    assert first != second
    assert any(card["title"] == "Spent today" and card["value"] == "EUR 5.00" for card in second)


@pytest.mark.parametrize("reply", ["", "garbage", "0|zero is not a line", "99|out of range"])
def test_an_unusable_reply_gives_the_fixed_order_and_never_an_error(tmp_path, reply):
    h = _harness(tmp_path)
    h.w.service._insight_plan = lambda instruction, facts, sources, choice: reply
    status, body = _page(h, "today")
    assert status == 200 and len(body["insights"]) >= insights.TODAY_MIN


def test_two_currencies_in_the_window_leave_out_the_daily_figure_instead_of_failing_the_page(tmp_path, monkeypatch):
    h = _harness(tmp_path)
    service = type(h.w.service)
    monkeypatch.setattr(service, "_summary_permit", lambda self, *args: object())
    monkeypatch.setattr(h.w.service, "_d", SimpleNamespace(finance_records=list, clock=h.w.service._d.clock))

    def mixed(*_args):
        raise CalcError("mixed_currency")

    monkeypatch.setattr(insights, "spending_split", mixed)
    assert service.today_spending(h.w.service) == {"state": "unavailable"}
