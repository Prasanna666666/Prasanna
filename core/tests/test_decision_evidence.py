"""UC-056 source selection: the adapter uses exact already-permitted citation reads only."""

from __future__ import annotations

from dataclasses import replace

import pytest
from atlas_decision_evidence import CATALOGUE_FIELD, SelectedCitation, catalogue_field, from_fields, selected
from atlas_decision_web import request_from_form, section

from atlas_core.decision_workspace import Interval

VERSION = "a" * 64
PICK = SelectedCitation("task-moving1", 0, VERSION)


class Reader:
    def __init__(self, text: str):
        self.text = text
        self.calls = []
        self.version = VERSION
        self.checked = True
        self.available = True

    def citation(self, task_id, index):
        self.calls.append((task_id, index))
        if not self.available:
            return None
        return {
            "citation_index": index,
            "text": self.text,
            "version": {"version_sha256": self.version, "dated": "2026-12-20"},
            "evidence": {"version_sha256": self.version},
            "why": {"checked": self.checked},
        }


def draft(ref):
    return {
        "title": "Move closer to work",
        "months": "12",
        "currency": "EUR",
        "priority": "cost",
        "name1": "Closer apartment",
        "upfront1": "800",
        "monthly1_source": ref,
        "time1": "8",
        "name2": "Keep present home",
        "upfront2": "0",
        "monthly2": "900",
        "time2": "25",
    }


def test_explicit_citation_selection_and_edit_revalidate_exact_amount():
    link = Reader("Apartment offer\nMonthly rent: EUR 1100.00\nHours per month: 8")
    initial = selected(link, PICK)
    assert len(initial.evidence) == 2 and initial.notice == ""
    ref = PICK.ref("monthly")
    assert initial.evidence[0].interval == Interval(110000, 110000)
    assert ref in section(evidence=initial.evidence)
    form = draft(ref)
    catalogue = from_fields(link, form)
    html = section(form, catalogue.evidence)
    assert "14000.00 EUR" in html and "Source states: monthly rent" in html
    assert "/source?task=task-moving1&amp;n=0" in html
    assert "Consider Keep present home" in html
    form["monthly1"] = "800"
    html = section(form, from_fields(link, form).evidence)
    assert "Consider Closer apartment" in html
    assert (
        "Owner assumption" in html and "/source?task=task-moving1" not in html.split("<form method='post' action='/today/decision'>", 1)[0]
    )  # no source cited in results; selection remains available for edits
    assert link.calls == [(PICK.task_id, PICK.index)] * 3


@pytest.mark.parametrize(
    "line",
    [
        "Total: EUR 1100.00",
        "Monthly rent: EUR 1100.00 or EUR 1200.00",
        "Monthly rent: EUR -1100.00",
        "Monthly rent: 1,100 EUR",
        "Monthly rent: JPY 1100",
        "Monthly rent: EUR 1100.00\nMonthly fee: EUR 50.00",
        "Monthly rent: EUR 1100.00\nMonthly rent: unknown",
        "Monthly time: 8",
        "Hours per month: 9..3",
    ],
)
def test_unqualified_metric_or_ambiguous_units_not_guessed(line):
    catalogue = selected(Reader(line), PICK)
    assert not catalogue.evidence and catalogue.unavailable == 1
    assert "unavailable" in catalogue.notice


def test_upfront_and_ranges_are_parsed_with_stated_units_only():
    link = Reader("Purchase price: 500.00 EUR\nMonthly cost: EUR 15..20\nMonthly time: 1.50 h")
    catalogue = selected(link, PICK)
    assert [(e.metric, e.interval, e.currency) for e in catalogue.evidence] == [
        ("upfront", Interval(50000, 50000), "EUR"),
        ("monthly", Interval(1500, 2000), "EUR"),
        ("time", Interval(150, 150), None),
    ]


def test_revoked_changed_and_unchecked_source_never_becomes_an_assumption():
    link = Reader("Monthly rent: EUR 1100.00")
    form = draft(PICK.ref("monthly"))
    assert from_fields(link, form).evidence
    for version, checked, available in [("b" * 64, True, True), (VERSION, False, True), (VERSION, True, False)]:
        link.version, link.checked, link.available = version, checked, available
        catalogue = from_fields(link, form)
        assert not catalogue.evidence
        assert "selected source is unavailable" in section(form, catalogue.evidence)
        assert "Decision outcome" not in section(form, catalogue.evidence)


def test_wrong_metric_or_invalid_reference_is_not_read():
    link = Reader("Monthly rent: EUR 1100.00")
    assert not selected(link, replace(PICK, version="invalid")).evidence
    assert SelectedCitation.from_fields("not a task", "0", VERSION) is None
    assert not from_fields(link, {"upfront1_source": PICK.ref("monthly"), "monthly2_source": "bad"}).evidence
    assert link.calls == []


def test_two_fields_using_same_selected_citation_read_it_once():
    link = Reader("Monthly rent: EUR 1100.00\nHours per month: 8")
    refs = {"monthly1_source": PICK.ref("monthly"), "time1_source": PICK.ref("time")}
    assert len(from_fields(link, refs).evidence) == 2
    assert link.calls == [(PICK.task_id, PICK.index)]


def test_real_signed_citation_route_supplies_the_current_passage(tmp_path):
    """Use the existing response-validated signed Core fixture, not a fabricated end-to-end pass."""
    from conftest import StubModel, World, grant, request
    from test_api import Harness

    from atlas_core.evidence import StoredSource, sha256_text

    text = "Monthly rent: EUR 1100.00\n"
    world = World(tmp_path, [grant("documents")], StubModel(answer_text="Monthly rent is EUR 1100.00.", quote="1100.00"))
    doc = StoredSource("decisiondoc1", "documents", text, dated="2026-12-20T00:00:00+00:00")
    world.sources.sources.clear()
    world.sources.sources[doc.source_id] = doc
    record = world.run_new(request(["documents"]))
    assert record["state"] == "completed"
    harness = Harness(world)

    class SignedReader:
        def citation(self, task_id, index):
            status, body = harness.json("GET", f"/v1/tasks/{task_id}/citations/{index}", version="1.1")
            return body if status == 200 else None

    choice = SelectedCitation(record["task_id"], 0, sha256_text(text))
    before = len(world.retriever.calls)
    found = selected(SignedReader(), choice)
    assert found.evidence[0].interval == Interval(110000, 110000)
    form = draft(choice.ref("monthly"))
    catalogue = from_fields(SignedReader(), form)
    assert request_from_form(form, catalogue.evidence).options[0].monthly.evidence is not None
    assert "14000.00 EUR" in section(form, catalogue.evidence)
    assert len(world.retriever.calls) == before  # selecting a citation never starts another search
    world.sources.sources[doc.source_id] = StoredSource(doc.source_id, "documents", "Monthly rent: EUR 1200.00\n")
    changed = from_fields(SignedReader(), form)
    assert changed.unavailable == 1 and not changed.evidence
    assert "Decision outcome" not in section(form, changed.evidence)


def test_catalogue_is_bounded_and_only_contains_explicit_versioned_citation_keys():
    link = Reader("Monthly rent: EUR 1100.00\nOne-off cost: EUR 450.00")
    first = selected(link, PICK)
    value = catalogue_field(first.evidence)
    assert value == f"{PICK.task_id}.{PICK.index}.{PICK.version}"
    link.calls.clear()
    assert len(from_fields(link, {CATALOGUE_FIELD: value}).evidence) == 2
    assert link.calls == [(PICK.task_id, PICK.index)]
    link.calls.clear()
    for bad in (",".join([value] * 10), "a" * 2000, "not-a-citation"):
        assert not from_fields(link, {CATALOGUE_FIELD: bad}).evidence
    assert not link.calls


def test_add_second_explicit_versioned_source_link_reads_two_selected_citations_only():
    from urllib.parse import urlencode

    from atlas_decision_evidence import ADD_FIELD, CATALOGUE_FIELD, catalogue_field

    other = SelectedCitation("task-offer-2", 1, VERSION)
    first = Reader("Purchase price: EUR 450.00")

    class TwoSources(Reader):
        def citation(self, task_id, index):
            self.text = "Purchase price: EUR 450.00" if (task_id, index) == (PICK.task_id, PICK.index) else "Purchase price: EUR 650.00"
            return super().citation(task_id, index)

    link = TwoSources("")
    initial = catalogue_field(selected(first, PICK).evidence)
    url = "/today/decision?" + urlencode({"task": other.task_id, "n": other.index, "version": other.version})
    result = from_fields(link, {CATALOGUE_FIELD: initial, ADD_FIELD: "http://127.0.0.1:8000" + url})
    assert {item.ref for item in result.evidence} == {PICK.ref("upfront"), other.ref("upfront")}
    assert set(link.calls) == {(PICK.task_id, PICK.index), (other.task_id, other.index)} and len(link.calls) == 2
    link.calls.clear()
    refused = from_fields(link, {CATALOGUE_FIELD: initial, ADD_FIELD: "https://example.test" + url})
    assert refused.unavailable and link.calls == [(PICK.task_id, PICK.index)]


def test_stale_additional_source_shows_reason_only_and_no_figures_from_remaining_sources():
    """UC-056: an unavailable selected source blocks every figure; the owner must review or remove it."""
    from atlas_decision_web import page

    other = SelectedCitation("task-offer-2", 1, VERSION)

    class StaleSecond(Reader):
        def citation(self, task_id, index):
            if (task_id, index) == (other.task_id, other.index):
                self.calls.append((task_id, index))
                return None
            return super().citation(task_id, index)

    link = StaleSecond("Monthly rent: EUR 1100.00")
    form = {**draft(PICK.ref("monthly")), CATALOGUE_FIELD: f"{PICK.key()},{other.key()}"}
    catalogue = from_fields(link, form)
    assert [item.ref for item in catalogue.evidence] == [PICK.ref("monthly")]
    assert catalogue.unavailable == 1 and catalogue.notice
    html = page(form, catalogue.evidence, catalogue.notice, picked_keys=catalogue.picked_keys, figures=not catalogue.unavailable).decode()
    assert "A selected source is unavailable" in html
    assert "Decision outcome" not in html and "Total cost" not in html
    # The computed total for this draft would be 800 + 1100 x 12 = 14000.00 EUR; the source picker label is not a result.
    assert "14000.00 EUR" not in html and "Consider " not in html and "Compare before deciding" not in html
    assert other.key() in html  # the stale selection stays visible so the owner can remove it explicitly


def test_ambiguous_metric_is_reported_alongside_valid_amount_and_kept_citation():
    link = Reader("Purchase price: EUR 450.00\nMonthly rent: EUR 1100.00\nMonthly fee: EUR 50.00")
    catalogue = selected(link, PICK)
    assert [item.metric for item in catalogue.evidence] == ["upfront"]
    assert catalogue.unavailable == 1 and catalogue.notice
    assert catalogue.picked_keys == (PICK.key(),)


def test_amountless_or_unavailable_citation_remains_until_explicit_removal():
    from atlas_decision_evidence import CATALOGUE_FIELD, REMOVE_FIELD, remove_from_fields

    link = Reader("A quotation is attached but no explicit supported amount appears.")
    initial = selected(link, PICK)
    assert not initial.evidence and initial.unavailable == 1 and initial.picked_keys == (PICK.key(),)
    form = {CATALOGUE_FIELD: PICK.key(), "monthly1": "900", "monthly1_source": PICK.ref("monthly")}
    repeated = from_fields(link, form)
    assert repeated.picked_keys == initial.picked_keys and repeated.unavailable == 1
    link.available = False
    stale = from_fields(link, form)
    assert stale.picked_keys == initial.picked_keys and stale.unavailable == 1
    calls = len(link.calls)
    cleared = remove_from_fields({**form, REMOVE_FIELD: PICK.key()})
    assert cleared["monthly1"] == "900" and not cleared["monthly1_source"]
    assert not from_fields(link, cleared).picked_keys and len(link.calls) == calls


@pytest.mark.parametrize(
    "text",
    [
        "Your monthly rent is EUR 1100.00 per month.",
        "The rent: about EUR 1100 a month, depending on season",
        "Monthly rent (estimate): EUR 1100.00",
    ],
)
def test_prose_without_an_exact_supported_label_is_never_extracted(text):
    catalogue = selected(Reader(text), PICK)
    assert not catalogue.evidence and catalogue.unavailable == 1 and catalogue.picked_keys == (PICK.key(),)


@pytest.mark.parametrize("line", ["Monthly rent: EUR 1100.005", "Monthly rent: EUR 1100.00..1200.005", "Monthly rent: EUR 10000000.00"])
def test_more_than_two_decimals_or_over_limit_amounts_are_not_read(line):
    catalogue = selected(Reader(line), PICK)
    assert not catalogue.evidence and catalogue.unavailable == 1


@pytest.mark.parametrize("line", ["Hours per month: 90 minutes", "Monthly time: 8 minutes", "Hours per month: 8 hours and 30 minutes"])
def test_minutes_or_compound_durations_are_not_read_as_hours(line):
    catalogue = selected(Reader(line), PICK)
    assert not catalogue.evidence and catalogue.unavailable == 1


def test_explicit_hour_units_and_hour_ranges_are_read_exactly():
    for line, expected in [
        ("Hours per month: 8 hours", Interval(800, 800)),
        ("Hours per month: 8..10 h", Interval(800, 1000)),
        ("Monthly time: 1.50 h", Interval(150, 150)),
    ]:
        catalogue = selected(Reader(line), PICK)
        assert [item.interval for item in catalogue.evidence] == [expected] and catalogue.unavailable == 0
