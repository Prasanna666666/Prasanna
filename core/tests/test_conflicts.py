"""UC-010: when the passages an answer cites state different figures for the same thing, the answer says so and shows every figure with its source
and date; Atlas prefers none of them. Detection is deterministic code over the cited text, never the model. Synthetic data only."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from conftest import FixtureStore, StubModel, World, evidence, grant, request
from kit.audit import unproven_figures

from atlas_core.answer import find_conflicts
from atlas_core.contracts import ContractError, validate
from atlas_core.evidence import StoredSource, dated
from atlas_core.gate import ModelAnswer, ModelContext

QUOTE_A = StoredSource("quotea01", "documents", "Quote A: the total price is 900.00 euro.", dated="2026-01-05T09:00:00+00:00")
QUOTE_B = StoredSource("quoteb01", "documents", "Quote B, revised: the total price is 950.00 euro.", dated="2026-02-10T09:00:00+00:00")
SAME_B = StoredSource("quoteb02", "documents", "Quote B, revised: the total price is 900.00 euro.")
OTHER = StoredSource("deliv001", "documents", "Delivery: the shipping fee is 950.00 euro.")


def cite(*sources: StoredSource) -> list[dict]:
    return [{"evidence": evidence(s, 0, len(s.text))} for s in sources]


def test_two_cited_sources_that_state_different_figures_for_the_same_thing_are_reported_with_source_and_date():
    store = FixtureStore([QUOTE_A, QUOTE_B])
    found = find_conflicts(cite(QUOTE_A, QUOTE_B), store)
    assert found == [
        {
            "currency": "EUR",
            "authority": "not_established",
            "figures": [
                {
                    "citation": 0,
                    "value": 900.0,
                    "exact_value": "900.00",
                    "source_id": "quotea01",
                    "source_type": "documents",
                    "dated": "2026-01-05T09:00:00+00:00",
                },
                {
                    "citation": 1,
                    "value": 950.0,
                    "exact_value": "950.00",
                    "source_id": "quoteb01",
                    "source_type": "documents",
                    "dated": "2026-02-10T09:00:00+00:00",
                },
            ],
        }
    ]
    assert find_conflicts(cite(QUOTE_B, QUOTE_A), store)[0]["figures"][0]["source_id"] == "quotea01"  # ordered by value, never by which is "preferred"


@pytest.mark.parametrize(
    "sources",
    [
        (QUOTE_A, SAME_B),  # the same figure in both: no disagreement
        (QUOTE_A, OTHER),  # different things (a total price and a shipping fee)
        (QUOTE_A, QUOTE_A),  # one source cited twice
        (QUOTE_A,),
    ],
)
def test_agreeing_figures_different_things_or_a_single_source_are_not_a_conflict(sources):
    assert find_conflicts(cite(*sources), FixtureStore([QUOTE_A, SAME_B, OTHER])) == []


def test_signed_balances_and_currency_labels_do_not_mask_a_disagreement():
    debit = StoredSource("debit001", "finance", "The closing balance is −125.50 EUR.", dated="2026-03-01T10:00:00+00:00")
    credit = StoredSource("credit01", "documents", "The closing balance is +125.50 euros.", dated="2026-03-02T10:00:00+00:00")
    (conflict,) = find_conflicts(cite(credit, debit), FixtureStore([debit, credit]))
    assert [f["value"] for f in conflict["figures"]] == [-125.50, 125.50]
    assert [f["source_id"] for f in conflict["figures"]] == ["debit001", "credit01"]
    assert [f["dated"] for f in conflict["figures"]] == [debit.dated, credit.dated]


def test_short_whole_amounts_conflict_only_when_the_unit_is_known():
    one = StoredSource("invoice1", "documents", "The total fee is 19 EUR.")
    two = StoredSource("invoice2", "mail", "The total fee is 27 euro.")
    usd = StoredSource("invoice3", "mail", "The total fee is 27 USD.")
    ref_one = StoredSource("ref00001", "documents", "The ticket reference is 19.")
    ref_two = StoredSource("ref00002", "mail", "The ticket reference is 27.")
    store = FixtureStore([one, two, usd, ref_one, ref_two])
    (conflict,) = find_conflicts(cite(one, two), store)
    assert [f["value"] for f in conflict["figures"]] == [19.0, 27.0]
    assert find_conflicts(cite(one, usd), store) == []
    assert find_conflicts(cite(ref_one, ref_two), store) == []


def test_a_citation_that_does_not_resolve_is_ignored_by_the_conflict_check():
    stale = {"evidence": {**evidence(QUOTE_B, 0, len(QUOTE_B.text)), "version_sha256": "0" * 64}}
    assert find_conflicts([*cite(QUOTE_A), stale], FixtureStore([QUOTE_A, QUOTE_B])) == []


def test_a_stored_time_becomes_an_iso_utc_time_and_an_unusable_one_none():
    assert dated(1767603600.25) == "2026-01-05T09:00:00+00:00"
    assert dated(None) is None and dated(float("inf")) is None


@dataclass
class CiteAll(StubModel):
    """Says both figures and cites every passage it was given."""

    def generate(self, context: ModelContext) -> ModelAnswer:
        self.calls.append(context)
        text = "Quote A says 900.00 euro and the revised Quote B says 950.00 euro."
        return ModelAnswer(text, tuple({"evidence": p["evidence"]} for p in context.passages), self.language)


def test_conflict_groups_over_the_limit_are_counted_not_silently_dropped():
    from atlas_core.answer import find_conflict_groups

    words = [f"Part{chr(65 + n)}" for n in range(21)]  # 21 different things, each stated two different ways
    sources = []
    for n, word in enumerate(words):
        sources.append(StoredSource(f"a{n:02d}", "documents", f"{word} total price is {100 + n}.00 EUR."))
        sources.append(StoredSource(f"b{n:02d}", "documents", f"{word} total price is {500 + n}.00 EUR."))
    groups, omitted = find_conflict_groups(cite(*sources), FixtureStore(sources))
    assert len(groups) == 20 and omitted == 1


def test_the_api_1_1_answer_shows_the_conflict_and_says_the_sources_disagree(tmp_path):
    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, QUOTE_B)}
    task = w.run_new(request())["task_id"]
    v11 = w.service.answer_v11(task)
    validate("AnswerEnvelope", v11, "1.1")
    assert "sources_disagree" in v11["limitations"]
    assert v11["conflicts"][0]["currency"] == "EUR"
    assert [f["value"] for f in v11["conflicts"][0]["figures"]] == [900.0, 950.0]
    assert {f["dated"] for f in v11["conflicts"][0]["figures"]} == {QUOTE_A.dated, QUOTE_B.dated}
    v10 = w.service.answer(task)
    assert "conflicts" not in v10 and "sources_disagree" not in v10["limitations"]  # the frozen 1.0 envelope is unchanged
    validate("AnswerEnvelope", v10)


def test_the_api_1_1_answer_counts_conflict_groups_left_out(tmp_path, monkeypatch):
    import atlas_core.service as service_module

    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, QUOTE_B)}
    monkeypatch.setattr(service_module, "find_conflict_groups", lambda *a, **k: (find_conflicts(*a, **k), 3))
    task = w.run_new(request())["task_id"]
    v11 = w.service.answer_v11(task)
    validate("AnswerEnvelope", v11, "1.1")
    assert v11["more_groups"] == 3 and "more_groups" not in w.service.answer(task)


def test_agreeing_sources_give_no_conflict_and_no_limitation(tmp_path):
    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, SAME_B)}
    v11 = w.service.answer_v11(w.run_new(request())["task_id"])
    assert "conflicts" not in v11 and "sources_disagree" not in v11["limitations"]


def test_the_contract_ties_conflicts_and_the_sources_disagree_limitation_together(tmp_path):
    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, QUOTE_B)}
    v11 = w.service.answer_v11(w.run_new(request())["task_id"])
    without_limitation = {**v11, "limitations": [x for x in v11["limitations"] if x != "sources_disagree"]}
    without_conflicts = {k: v for k, v in v11.items() if k != "conflicts"}
    one_figure = {**v11, "conflicts": [{"figures": v11["conflicts"][0]["figures"][:1]}]}
    free_text = {**v11, "conflicts": [{"figures": [{**f, "label": "total price"} for f in v11["conflicts"][0]["figures"]]}]}
    for bad in (without_limitation, without_conflicts, one_figure, free_text):
        with pytest.raises(ContractError):
            validate("AnswerEnvelope", bad, "1.1")


def test_short_currency_amounts_in_answers_still_have_to_match_cited_figures():
    assert unproven_figures("Your fee was 19 EUR.", ["Your fee was 27 EUR."]) == [19.0]
    assert unproven_figures("Your fee was €19.", ["Your fee was 19 euros."]) == []
    assert unproven_figures("There were 19 payments.", ["A payment was recorded."]) == []


def test_unambiguous_decimal_comma_is_not_silently_read_as_thousands():
    one = StoredSource("invoice1", "documents", "De totale prijs is 1.250,50 EUR.")
    same = StoredSource("invoice2", "mail", "De totale prijs is 1,250.50 euro.")
    revised = StoredSource("invoice3", "mail", "De totale prijs is 1.275,50 euro.")
    ambiguous = StoredSource("invoice4", "documents", "De totale prijs is 1,250 EUR.")
    store = FixtureStore([one, same, revised, ambiguous])
    assert not find_conflicts(cite(one, same), store)
    (changed,) = find_conflicts(cite(one, revised), store)
    assert [f["value"] for f in changed["figures"]] == [1250.5, 1275.5]
    assert not find_conflicts(cite(ambiguous, revised), store)


def test_withdrawing_a_source_erases_its_saved_disagreement_figures(tmp_path):
    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, QUOTE_B)}
    task = w.run_new(request())["task_id"]
    assert w.service.answer_v11(task)["conflicts"]
    assert w.store.checkpoint(task)[1]["conflicts"]
    w.service.purge_source_type("documents")
    assert "conflicts" not in w.store.checkpoint(task)[1]
    result = w.service.answer_v11(task)
    assert "conflicts" not in result and not result["citations"]


def test_a_large_conflict_is_explicitly_truncated_to_the_contract_limit():
    sources = [StoredSource(f"quote{n:04d}", "documents", f"Heat pump quote: total price is {900 + n}.00 EUR.") for n in range(13)]
    (group,) = find_conflicts(cite(*sources), FixtureStore(sources))
    assert group["currency"] == "EUR" and group["more_figures"] == 3
    assert len(group["figures"]) == 10 and group["figures"][0]["value"] == 900.0


def test_currency_symbols_do_not_erase_the_denomination_or_sign():
    euro = StoredSource("symbol01", "documents", "Balance due is -€5.00.")
    named = StoredSource("symbol02", "documents", "Balance due is 5.00 euros.")
    pounds = StoredSource("symbol03", "documents", "Balance due is £5.00.")
    ambiguous = StoredSource("symbol04", "documents", "Balance due is $900.00.")
    ambiguous_other = StoredSource("symbol05", "documents", "Balance due is ¥800.00.")
    disagreement = StoredSource("symbol06", "documents", "Balance due is €9.00 GBP.")
    store = FixtureStore([euro, named, pounds, ambiguous, ambiguous_other, disagreement])
    (group,) = find_conflicts(cite(euro, named), store)
    assert group["currency"] == "EUR" and [f["value"] for f in group["figures"]] == [-5.0, 5.0]
    assert find_conflicts(cite(euro, pounds), store) == []
    assert find_conflicts(cite(ambiguous, ambiguous_other), store) == []
    assert find_conflicts(cite(euro, disagreement), store) == []


def test_repeated_values_keep_the_newest_dated_support_without_hiding_disagreement():
    earlier_clock_but_newer = StoredSource("quotec01", "mail", QUOTE_A.text, dated="2026-03-05T07:00:00-03:00")
    later_clock_but_older = StoredSource("quoted01", "documents", QUOTE_A.text, dated="2026-03-05T11:00:00+02:00")
    store = FixtureStore([QUOTE_A, QUOTE_B, earlier_clock_but_newer, later_clock_but_older])
    samples = (QUOTE_A, QUOTE_B, earlier_clock_but_newer, later_clock_but_older)
    for order in (samples, tuple(reversed(samples))):
        (group,) = find_conflicts(cite(*order), store)
        assert [row["value"] for row in group["figures"]] == [900.0, 950.0]
        assert [row["source_id"] for row in group["figures"]] == [earlier_clock_but_newer.source_id, QUOTE_B.source_id]


def test_conflict_date_is_read_from_the_same_snapshot_as_the_cited_text():
    changed = StoredSource(QUOTE_A.source_id, QUOTE_A.source_type, "New text.", dated="2026-12-01T10:00:00+00:00")

    class MovingStore:
        hits = 0

        def get(self, source_id):
            if source_id == QUOTE_A.source_id:
                self.hits += 1
                return QUOTE_A if self.hits == 1 else changed
            return QUOTE_B

    store = MovingStore()
    (group,) = find_conflicts(cite(QUOTE_A, QUOTE_B), store)
    (first, _) = group["figures"]
    assert store.hits == 1 and first["dated"] == QUOTE_A.dated


@pytest.mark.parametrize(
    ("other", "values"),
    [
        ("De totaalprijs bedraagt 950,00 euro.", [900.0, 950.0]),
        ("Le prix total est de 950,00 euros.", [900.0, 950.0]),
        ("Hotel totaalprijs bedraagt 950,00 euro.", []),
        ("Le prix total est de 950,00 USD.", []),
    ],
)
def test_explicit_multilingual_subject_aliases_preserve_the_amount_unit_and_qualifier(other, values):
    translation = StoredSource("quotealt", "mail", other)
    groups = find_conflicts(cite(QUOTE_A, translation), FixtureStore([QUOTE_A, translation]))
    assert [row["value"] for group in groups for row in group["figures"]] == values


def test_conflict_requires_matching_explicit_record_ids_not_just_the_same_metric():
    original = StoredSource("invoice-a", "documents", "Invoice VX-120: the total price is 650.00 EUR.")
    other = StoredSource("invoice-b", "mail", "Invoice VX-121: the total price is 710.00 EUR.")
    revised = StoredSource("invoice-c", "mail", "Facture VX-120: le prix total est 680.00 EUR.")
    missing_id = StoredSource("invoice-d", "documents", "The total price is 700.00 EUR.")
    sources = FixtureStore([original, other, revised, missing_id])
    assert find_conflicts(cite(original, other), sources) == []
    assert find_conflicts(cite(original, missing_id), sources) == []
    (group,) = find_conflicts(cite(original, other, revised), sources)
    assert [figure["value"] for figure in group["figures"]] == [650.0, 680.0]
    assert [figure["citation"] for figure in group["figures"]] == [0, 2]


def test_exact_conflict_preserves_large_signed_decimals_without_a_rounded_fallback():
    values = ["-90071992547409931234567891234.12", "-90071992547409931234567891234.10"]
    a, b = [StoredSource(f"statement-{index}", "documents", f"Invoice LF-12: closing balance is {value} EUR.") for index, value in enumerate(values)]
    (conflict,) = find_conflicts(cite(a, b), FixtureStore([a, b]))
    assert conflict["authority"] == "not_established" and conflict["currency"] == "EUR"
    assert [item["exact_value"] for item in conflict["figures"]] == values
    assert all("value" not in item for item in conflict["figures"])


def test_identical_power_units_conflict_but_megawatts_and_milliwatts_do_not():
    megawatts = StoredSource("power-a", "documents", "The peak power is 11 MW.")
    other_mega = StoredSource("power-b", "documents", "The peak power is 12 MW.")
    milliwatts = StoredSource("power-c", "mail", "The peak power is 12 mW.")
    (conflict,) = find_conflicts(cite(megawatts, other_mega), FixtureStore([megawatts, other_mega]))
    assert conflict["unit"] == "MW"
    assert [item["exact_value"] for item in conflict["figures"]] == ["11", "12"]
    assert find_conflicts(cite(megawatts, milliwatts), FixtureStore([megawatts, milliwatts])) == []


@pytest.mark.parametrize("replace", [True, False])
def test_reopening_saved_verified_answer_after_source_edit_or_removal_withholds_old_figures(tmp_path, replace):
    w = World(tmp_path, [grant("documents")], model=CiteAll())
    w.sources.sources = {s.source_id: s for s in (QUOTE_A, QUOTE_B)}
    task = w.run_new(request())["task_id"]
    assert w.service.answer_v11(task)["conflicts"]
    if replace:
        w.sources.sources[QUOTE_A.source_id] = StoredSource(QUOTE_A.source_id, QUOTE_A.source_type, "The total price is 925.00 EUR.")
    else:
        del w.sources.sources[QUOTE_A.source_id]
    latest = w.service.answer_v11(task)
    validate("AnswerEnvelope", latest, "1.1")
    assert latest["verification"]["status"] == "unverified"
    assert "Ask again" in latest["answer"]
    assert not latest["citations"] and "conflicts" not in latest
    assert "sources_disagree" not in latest["limitations"]
    assert "900.00" not in latest["answer"]
    assert w.store.answer(task)["citations"]  # preserved privately; not sent as a verified answer
    for version in ("1.0", "1.1"):
        events = w.service.events_after(task, 0, version)
        for event in events:
            if event["type"] == "final":
                assert not event["answer"]["citations"] and "conflicts" not in event["answer"]


def test_explicit_cad_labels_compare_exact_values_without_guesses_from_a_dollar_sign_or_a_newline():
    first = StoredSource("fee-cad-001", "documents", "Total fee is CAD 1,250.00.")
    second = StoredSource("fee-cad-002", "mail", "Total fee is $1,275.00 CAD.")
    different = StoredSource("fee-aud-001", "mail", "Total fee is $1,275.00 AUD.")
    ambiguous = StoredSource("fee-dollar", "mail", "Total fee is $1,275.00.")
    separate = StoredSource("fee-line", "mail", "Total fee is $1,275.00\nCAD is shown on a different document.")
    store = FixtureStore([first, second, different, ambiguous, separate])
    [conflict] = find_conflicts(cite(first, second), store)
    assert conflict["currency"] == "CAD"
    assert [row["exact_value"] for row in conflict["figures"]] == ["1250.00", "1275.00"]
    assert find_conflicts(cite(first, different, ambiguous, separate), store) == []


def test_the_sizes_of_two_photos_are_not_a_disagreement():
    photos = [StoredSource(f"photo{n}", "photos", f"Photo {n}.jpg. Kind photo. Size {size} bytes.") for n, size in ((1, 62115), (2, 72361))]
    assert find_conflicts(cite(*photos), FixtureStore(photos)) == []
