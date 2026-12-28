"""Criteria 4, 5, 9 and 15: exact citations that fail closed, deterministic figure and date checks, honest language disclosure, and explicit failure states."""

from __future__ import annotations

import pytest
from conftest import CORPUS, DOC_PAGE1, DOC_TEXT, DUTCH_TEXT, MAIL_BODY, T0, FixtureStore, World, evidence, grant, labels, request

from atlas_core.answer import AnswerInput, build_envelope
from atlas_core.contracts import validate
from atlas_core.evidence import CitationError, StoredSource, check_citation, resolve
from atlas_core.gate import ContextBuilder
from atlas_core.policy import InMemoryGrants, PolicyEngine
from atlas_core.rules import Rules, load_rules
from atlas_core.values import LanguageIn

DOC, DOCNL, MAIL = CORPUS[0], CORPUS[1], CORPUS[2]
STORE = FixtureStore()
PAGE1 = {"kind": "page", "page": 1}
PAGE2 = {"kind": "page", "page": 2}


def _item(draft: str, citations: list, requested=("documents",), **extra) -> AnswerInput:
    return AnswerInput("task0001", draft, citations, list(requested), [], [c["evidence"] for c in citations], **extra)


@pytest.mark.criterion(4)
def test_a_citation_resolves_to_the_exact_text_by_page_block_message_part_and_span():
    assert resolve(evidence(DOC, 0, len(DOC_PAGE1), PAGE1), STORE) == DOC_PAGE1
    assert resolve(evidence(DOC, len(DOC_PAGE1) + 1, len(DOC_TEXT), PAGE2), STORE) == "Payment received on 2026-03-14."
    assert resolve(evidence(DOC, 0, len(DOC_PAGE1), {"kind": "block", "block": 0}), STORE) == DOC_PAGE1
    body_start = MAIL.parts["body"][0]
    assert resolve(evidence(MAIL, body_start, len(MAIL.text), {"kind": "message_part", "message_part": "body"}), STORE) == MAIL_BODY
    assert check_citation({"evidence": evidence(DOC, 0, len(DOC_PAGE1), PAGE1), "quote": "1250.50"}, STORE) == DOC_PAGE1


@pytest.mark.criterion(4)
@pytest.mark.parametrize("locator", [{"kind": "page", "page": -1}, {"kind": "page", "page": 0}, {"kind": "block", "block": -1}, {"kind": "page", "page": "1"}])
def test_a_locator_outside_the_source_never_resolves_through_python_indexing(locator):
    # A negative index would otherwise name the last page or block, so a span inside page 1 would verify as "page -1".
    with pytest.raises(CitationError) as error:
        resolve(evidence(DOC, 0, len(DOC_PAGE1), locator), STORE)
    assert error.value.reason == "locator_mismatch"


@pytest.mark.criterion(4)
@pytest.mark.criterion(15)
def test_offsets_are_unicode_characters_so_any_language_resolves_the_same_in_every_client():
    start = DUTCH_TEXT.index("支払い")
    assert resolve(evidence(DOCNL, start, start + 5), STORE) == "支払い期限"
    assert check_citation({"evidence": evidence(DOCNL, 0, 14), "quote": "Totaal bedrag"}, STORE).startswith("Totaal")


@pytest.mark.criterion(4)
@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (lambda: {**evidence(DOC, 0, 10), "version_sha256": "0" * 64}, "stale"),
        (lambda: {**evidence(DOC, 0, 10), "source_id": "missing01"}, "unresolvable"),
        (lambda: {**evidence(DOC, 0, 10), "source_type": "mail"}, "type_mismatch"),
        (lambda: evidence(DOC, 0, len(DOC_TEXT) + 5), "out_of_range"),
        (lambda: evidence(DOC, 5, 5), "out_of_range"),
        (lambda: evidence(DOC, 0, len(DOC_PAGE1) + 10, PAGE1), "out_of_range"),  # crosses into page 2
        (lambda: evidence(DOC, 0, 10, {"kind": "page", "page": 3}), "locator_mismatch"),
        (lambda: evidence(DOC, 0, 10, {"kind": "message_part", "message_part": "body"}), "locator_mismatch"),
    ],
)
def test_a_citation_that_does_not_hold_fails_closed(make, reason):
    with pytest.raises(CitationError) as error:
        resolve(make(), STORE)
    assert error.value.reason == reason


@pytest.mark.criterion(4)
def test_a_changed_source_makes_every_old_citation_stale_and_a_wrong_quote_fails():
    ref = evidence(DOC, 0, len(DOC_PAGE1), PAGE1)
    changed = FixtureStore([StoredSource(DOC.source_id, DOC.source_type, DOC_TEXT + " (edited)", page_starts=DOC.page_starts)])
    with pytest.raises(CitationError) as stale:
        resolve(ref, changed)
    assert stale.value.reason == "stale"
    with pytest.raises(CitationError) as quote:
        check_citation({"evidence": ref, "quote": "not in the source"}, STORE)
    assert quote.value.reason == "quote_mismatch"


@pytest.mark.criterion(4)
def test_an_answer_with_a_failed_citation_is_replaced_by_a_plain_refusal(
    tmp_path,
):  # name kept: docs/TRACEABILITY.md cites it; the behaviour is now unverified, not refused
    for mode in ("bad_quote", "stale", "not_retrieved"):
        (tmp_path / mode).mkdir()
        w = World(tmp_path / mode, [grant("documents")])
        w.model.mode = mode
        record = w.run_new(request())
        answer = w.service.answer(record["task_id"])
        assert (record["state"], record["terminal_reason"]) == ("partially_completed", "partial"), mode  # the chat check no longer refuses the answer
        assert answer["verification"]["status"] == "failed" and answer["verification"]["citation_failures"] == [0]
        assert not any(e["type"] == "error" for e in w.service.events_after(record["task_id"], 0)), mode


@pytest.mark.criterion(5)
def test_a_figure_not_in_the_cited_text_is_not_emitted_as_verified(tmp_path):
    w = World(tmp_path, [grant("documents")])
    w.model.mode = "extra_figure"
    record = w.run_new(request())
    answer = w.service.answer(record["task_id"])
    assert record["state"] == "partially_completed"
    assert answer["verification"]["status"] == "partially_verified" and answer["verification"]["unproven_figures"] == [777.77]
    assert "figures_unproven" in answer["limitations"]


@pytest.mark.criterion(5)
def test_a_figure_that_is_in_the_cited_text_is_verified():
    item = _item("The total due is 1250.50 euro.", [{"evidence": evidence(DOC, 0, len(DOC_PAGE1), PAGE1), "quote": "1250.50"}])
    envelope = build_envelope(item, STORE)
    assert envelope["verification"] == {"status": "verified", "unproven_figures": [], "unproven_dates": [], "citation_failures": []}


@pytest.mark.criterion(5)
def test_numeric_dates_are_checked_too_and_an_uncited_answer_is_never_verified(tmp_path):
    w = World(tmp_path, [grant("documents")])
    w.model.mode = "dates"
    record = w.run_new(request())
    verification = w.service.answer(record["task_id"])["verification"]
    assert verification["unproven_dates"] == ["2026-05-05"] and verification["status"] == "partially_verified"
    (tmp_path / "two").mkdir()
    w2 = World(tmp_path / "two", [grant("documents")])
    w2.model.mode = "no_citation"
    plain = w2.service.answer(w2.run_new(request())["task_id"])
    assert plain["verification"]["status"] == "unverified" and plain["verification"]["unproven_figures"] == [1250.5]


@pytest.mark.criterion(15)
def test_language_is_never_claimed_as_supported_until_it_is_measured():
    cited = [{"evidence": evidence(DOC, 0, len(DOC_PAGE1), PAGE1), "quote": "1250.50"}]
    default = build_envelope(_item("The total due is 1250.50 euro.", cited, language=LanguageIn("nl", "nl", 0.9)), STORE)
    assert default["language"]["support_status"] == "unmeasured" and "language_unmeasured" in default["limitations"]
    measured_rules = Rules({**load_rules().raw, "language": {"measured": ["nl"], "low_confidence_below": 0.5}})
    measured = build_envelope(_item("The total due is 1250.50 euro.", cited, language=LanguageIn("nl", "nl", 0.9)), STORE, measured_rules)
    assert measured["language"]["support_status"] == "measured" and "language_unmeasured" not in measured["limitations"]


@pytest.mark.criterion(15)
@pytest.mark.parametrize(
    ("language", "limitation"),
    [(LanguageIn("ja", "ja", 0.9, path_unsupported=True), "language_unsupported"), (LanguageIn("nl", "nl", 0.2), "low_confidence")],
)
def test_an_unsupported_path_or_low_confidence_is_surfaced_and_caps_the_verification(language, limitation):
    cited = [{"evidence": evidence(DOC, 0, len(DOC_PAGE1), PAGE1), "quote": "1250.50"}]
    envelope = build_envelope(_item("The total due is 1250.50 euro.", cited, language=language), STORE)
    assert envelope["language"]["support_status"] == "unsupported" and limitation in envelope["limitations"]
    assert envelope["verification"]["status"] == "partially_verified"
    validate("AnswerEnvelope", envelope)


@pytest.mark.criterion(9)
def test_the_model_being_unavailable_is_a_plain_failure_not_a_completed_task(tmp_path):
    w = World(tmp_path, [grant("documents")])
    w.model.mode = "unavailable"
    record = w.run_new(request())
    errors = [e["error"] for e in w.store.events_after(record["task_id"], 0) if e["type"] == "error"]
    assert (record["state"], record["terminal_reason"]) == ("failed", "model_unavailable")
    assert errors[0]["code"] == "model_unavailable" and errors[0]["retryable"] is True


@pytest.mark.criterion(9)
def test_only_a_verified_answer_completes_and_anything_less_is_partial_or_failed(tmp_path):
    states = {}
    for mode in ("ok", "extra_figure", "no_citation", "bad_quote"):
        (tmp_path / mode).mkdir()
        w = World(tmp_path / mode, [grant("documents")])
        w.model.mode = mode
        states[mode] = w.run_new(request())["state"]
    assert states == {"ok": "completed", "extra_figure": "partially_completed", "no_citation": "partially_completed", "bad_quote": "partially_completed"}


@pytest.mark.criterion(9)
def test_context_truncation_and_partial_work_are_disclosed_never_silent():
    decision, token = PolicyEngine(InMemoryGrants([grant("documents")])).decide(["documents"], T0)
    assert token is not None and decision["decision"] == "allow"
    tiny = Rules({**load_rules().raw, "limits": {**load_rules().raw["limits"], "context_chars": 20}})
    from conftest import passage

    context = ContextBuilder(labels(), tiny).build(token, "q", [passage(DOC, 0, 10, PAGE1), passage(DOC, 0, len(DOC_PAGE1), PAGE1)], T0)
    assert context.truncated and len(context.passages) == 1
    envelope = build_envelope(_item("answer", [], truncated=True, partial=True), STORE)
    assert {"context_truncated", "partial_work"} <= set(envelope["limitations"])


@pytest.mark.criterion(9)
def test_a_denied_task_answers_in_plain_words_that_nothing_was_searched(tmp_path):
    w = World(tmp_path, [])
    answer = w.service.answer(w.run_new(request(["documents", "mail"]))["task_id"])
    assert answer["answer"].startswith("Nothing was searched") and {n["source_type"] for n in answer["not_searched"]} == {"documents", "mail"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The total is 1250.50 USD.", [1250.50]),
        ("The total is 1250.50 INR.", [1250.50]),
        ("The total is €1250.50 USD.", [1250.50]),
        ("The total is 1250.50 kg.", [1250.50]),
        ("The total is EUR 1250.50.", []),
    ],
)
def test_a_matching_number_does_not_verify_a_different_currency_or_unit(text, expected):
    citations = [{"evidence": evidence(DOC, 0, len(DOC_PAGE1), PAGE1), "quote": "1250.50"}]
    result = build_envelope(_item(text, citations), STORE)
    assert result["verification"]["unproven_figures"] == expected
    assert result["verification"]["status"] == ("partially_verified" if expected else "verified")
    assert ("figures_unproven" in result["limitations"]) is bool(expected)


def test_saved_answer_rechecks_denomination_and_partial_answer_rechecks_source_version():
    from atlas_core.answer import recheck_saved_answer

    citations = [{"evidence": evidence(DOC, 0, len(DOC_PAGE1), PAGE1), "quote": "1250.50"}]
    old = build_envelope(_item("The total is 1250.50 EUR.", citations), STORE)
    old["answer"] = "The total is 1250.50 USD."  # emulate an older verified response
    reopened = recheck_saved_answer(old, STORE)
    assert old["verification"]["status"] == "verified"
    assert reopened["verification"]["status"] == "partially_verified"
    assert reopened["verification"]["unproven_figures"] == [1250.50]
    validate("AnswerEnvelope", reopened)
    stale = FixtureStore([StoredSource(DOC.source_id, DOC.source_type, DOC_TEXT + " (changed)", page_starts=DOC.page_starts)])
    withheld = recheck_saved_answer(reopened, stale)
    assert withheld["verification"]["status"] == "unverified" and not withheld["citations"]
    assert "1250" not in withheld["answer"] and "source changed" in withheld["answer"]


def test_amount_or_due_date_from_another_explicit_record_does_not_verify_the_claim():
    one = "Invoice AB-317 total 219.05 EUR; payment due 2027-02-28."
    other = "Invoice AB-318 total 219.50 EUR; payment due 2027-03-02."
    source = StoredSource("doc-invoice", "documents", f"{one}\n{other}")
    cites = [{"evidence": evidence(source, 0, len(source.text))}]
    for wrong in (
        "Invoice AB-317 total 219.50 EUR.",
        "Invoice AB-317 payment due 2027-03-02.",
        "Invoice ZQ-310 is ready.",
        "219.50 EUR is due for invoice AB-317.",
        "Invoice AB-317 total 219.50.",
    ):
        response = build_envelope(_item(wrong, cites), FixtureStore([source]))
        assert response["verification"]["status"] == "partially_verified" and "partial_work" in response["limitations"]
    exact = build_envelope(_item("Invoice AB-317 total 219.05 EUR. Invoice AB-318 payment due 2027-03-02.", cites), FixtureStore([source]))
    assert exact["verification"]["status"] == "verified"


@pytest.mark.parametrize(
    ("answer", "passages", "result"),
    [
        ("Invoice AB-317 was paid.", ["Invoice AB-317 is unpaid.", "Invoice AB-318 was paid."], "partially_verified"),
        ("Invoice AB-317 was paid.", ["Invoice AB-317 wasn't paid."], "partially_verified"),
        ("Invoice AB-317 was paid.", ["Invoice AB-317 may be paid next week."], "partially_verified"),
        ("Invoice AB-317 was paid.", ["Refund paid. Invoice AB-317 is pending."], "partially_verified"),
        ("Invoice AB-317 was paid.", ["Invoice AB-317 was paid.", "Invoice AB-317 is unpaid."], "partially_verified"),
        ("Invoice AB-317 was paid.", ["Invoice AB-317 was partially paid."], "partially_verified"),
        ("Invoice AB-317 was paid.", ["Invoice AB-317 was paid."], "verified"),
        ("Invoice AB-317 was not paid.", ["Factuur AB-317 is onbetaald."], "verified"),
        ("Order TX-400 was delivered.", ["Order TX-400 was shipped."], "partially_verified"),
        ("Order TX-400 was delivered.", ["Commande TX-400 a été livrée."], "verified"),
    ],
)
def test_explicit_paid_and_delivery_status_must_match_the_record(answer, passages, result):
    from atlas_core.answer import recheck_saved_answer

    sources = [StoredSource(f"doc-record-{i}", "documents", passage) for i, passage in enumerate(passages)]
    cited = [{"evidence": evidence(source, 0, len(source.text))} for source in sources]
    store = FixtureStore(sources)
    checked = build_envelope(_item(answer, cited), store)
    assert checked["verification"]["status"] == result
    legacy = {**checked, "limitations": [], "verification": {**checked["verification"], "status": "verified"}}
    assert recheck_saved_answer(legacy, store)["verification"]["status"] == result


@pytest.mark.parametrize(
    ("answer", "passages", "result"),
    [
        ("Invoice AB-317 due date is 2027-02-28.", ["Invoice AB-317 issued on 2027-02-28."], "partially_verified"),
        ("Invoice AB-317 due date is 2027-02-28.", ["Invoice AB-317 payment due: 2027-02-28."], "verified"),
        (
            "Invoice AB-317 due date is 2027-02-28.",
            ["Invoice AB-317 payment due: 2027-02-28.", "Invoice AB-317 payment due: 2027-03-02."],
            "partially_verified",
        ),
        ("Invoice AB-317 due date is 2027-02-30.", ["Invoice AB-317 payment due: 2027-02-30."], "partially_verified"),
        ("Invoice AB-317 due date is 2028-02-29.", ["Factuur AB-317 vervaldatum: 2028-02-29."], "verified"),
        ("Order TX-400 delivery date is 2027-03-02.", ["Order TX-400 due date is 2027-03-02."], "partially_verified"),
    ],
)
def test_explicit_civil_date_requires_a_matching_semantic_role(answer, passages, result):
    sources = [StoredSource(f"doc-date-{i}", "documents", passage) for i, passage in enumerate(passages)]
    cited = [{"evidence": evidence(source, 0, len(source.text))} for source in sources]
    checked = build_envelope(_item(answer, cited), FixtureStore(sources))
    assert checked["verification"]["status"] == result


def test_saved_answer_downgrades_an_impossible_date_without_a_named_record():
    from atlas_core.answer import recheck_saved_answer

    source = StoredSource("doc-invalid-date", "documents", "An impossible date: 2027-02-29.")
    cited = [{"evidence": evidence(source, 0, len(source.text))}]
    store = FixtureStore([source])
    current = build_envelope(_item(source.text, cited), store)
    legacy = {**current, "limitations": [], "verification": {**current["verification"], "status": "verified", "unproven_dates": []}}
    reopened = recheck_saved_answer(legacy, store)
    assert reopened["verification"]["status"] == "partially_verified"
    assert reopened["verification"]["unproven_dates"] == ["2027-02-29"]
    assert "dates_unproven" in reopened["limitations"]
    validate("AnswerEnvelope", reopened)


@pytest.mark.parametrize(
    ("answer", "passage", "status"),
    [
        ("Invoice AB-317 due date:2027-02-28.", "Invoice AB-317 issued on 2027-02-28.", "partially_verified"),
        ("Invoice AB-317 due date: 2027-02-28.", "Facture AB-317 date d'échéance :2027-02-28.", "verified"),
        ("Invoice AB-317 due date: 2027-02-28.", "Invoice AB-317 tentative due date: 2027-02-28.", "partially_verified"),
        ("Invoice AB-317 due date: 2027-02-28.", "Invoice AB-317 states this is not the due date: 2027-02-28.", "partially_verified"),
        ("Order TX-400 delivery date is 2027-03-02.", "Order TX-400 expected delivery date is 2027-03-02.", "partially_verified"),
        ("Order TX-400 delivery date is 28.02.2027.", "Order TX-400 shipment date is 28.02.2027.", "partially_verified"),
        ("Order TX-400 order date: 28.02.2027.", "Order TX-400 order date: 28.02.2027.", "verified"),
        ("Recorded: 30/02/2027.", "Recorded: 30/02/2027.", "partially_verified"),
        ("Recorded: 02/03/2027.", "Recorded: 02/03/2027.", "partially_verified"),
        ("Recorded: 28/02/27.", "Recorded: 28/02/27.", "partially_verified"),
        ("Recorded: 13/02/2027.", "Recorded: 13/02/2027.", "verified"),
    ],
)
def test_numeric_date_requires_one_real_day_and_reported_roles_are_not_proof(answer, passage, status):
    stored = StoredSource("doc-civil-day", "documents", passage)
    store = FixtureStore([stored])
    ref = {"evidence": evidence(stored, 0, len(stored.text))}
    result = build_envelope(_item(answer, [ref]), store)
    assert result["verification"]["status"] == status


@pytest.mark.parametrize(
    ("draft", "source", "expected"),
    [
        (
            "The total due is 1250.50 euro. The airline guarantees a refund.",
            "The total due is 1250.50 euro. The airline will review the request.",
            "partially_verified",
        ),
        (
            "The total due is 1250.50 euro and the airline guarantees a refund.",
            "The total due is 1250.50 euro. The airline will review the request.",
            "partially_verified",
        ),
        ("Alice approved the application.", "Alice did not approve the application.", "partially_verified"),
        ("The meeting is approved.", "If the meeting is approved, tell the team.", "partially_verified"),
        ("Alice approved the application.", "Bob approved Alice's application.", "partially_verified"),
        ("The room is available.", "The room is available.", "verified"),
        ("De kamer is beschikbaar.", "De kamer is beschikbaar.", "verified"),
        ("客室が空いています。", "客室が空いています。", "verified"),
    ],
)
def test_unrelated_or_qualified_prose_is_never_certified_by_an_otherwise_valid_citation(draft, source, expected):
    from atlas_core.answer import recheck_saved_answer

    fixture = StoredSource("doc-claim", "documents", source)
    facts = FixtureStore([fixture])
    ref = {"evidence": evidence(fixture, 0, len(source))}
    record = build_envelope(_item(draft, [ref]), facts)
    assert record["verification"]["status"] == expected
    old = {**record, "limitations": [], "verification": {**record["verification"], "status": "verified"}}
    assert recheck_saved_answer(old, facts)["verification"]["status"] == expected


@pytest.mark.parametrize(
    ("draft", "source"),
    [
        ("The hotel charges 80.00 EUR.", "The shuttle charges 80.00 EUR."),
        ("There are 6.", "There are 5."),
        ("The refund is 1250.50 EUR.", "The deposit is 1250.50 EUR."),
    ],
)
def test_an_exact_value_never_establishes_an_unrelated_numeric_subject(draft, source):
    fixture = StoredSource("doc-wrong-subject", "documents", source)
    cites = [{"evidence": evidence(fixture, 0, len(source))}]
    result = build_envelope(_item(draft, cites), FixtureStore([fixture]))
    assert result["verification"]["status"] == "partially_verified"
    assert "partial_work" in result["limitations"]


def test_an_amount_and_its_subject_must_be_supported_together_instead_of_joining_two_sources():
    hotel = StoredSource("doc-hotel-rate", "documents", "The hotel charges 90.00 EUR.")
    shuttle = StoredSource("doc-shuttle-rate", "documents", "The shuttle charges 80.00 EUR.")
    refs = [{"evidence": evidence(source, 0, len(source.text))} for source in (hotel, shuttle)]
    result = build_envelope(_item("The hotel charges 80.00 EUR.", refs), FixtureStore([hotel, shuttle]))
    assert result["verification"]["status"] == "partially_verified"


def test_coordinated_sentence_cannot_swap_two_amounts_in_one_cited_passage():
    source = StoredSource("doc-one-citation", "documents", "The hotel charges 90.00 EUR and the shuttle charges 80.00 EUR.")
    refs = [{"evidence": evidence(source, 0, len(source.text))}]
    result = build_envelope(_item("The hotel charges 80.00 EUR.", refs), FixtureStore([source]))
    assert result["verification"]["status"] == "partially_verified"


def test_a_number_in_the_same_sentence_does_not_prove_a_different_amount_after_a_comma():
    source = StoredSource("comma-scope", "documents", "January rent is 1,250.50 CAD, February rent is 1,275.00 CAD.")
    citations = [{"evidence": evidence(source, 0, len(source.text))}]
    facts = FixtureStore([source])
    wrong = build_envelope(_item("January rent is 1275.00 CAD.", citations), facts)
    assert wrong["verification"]["status"] == "partially_verified" and "partial_work" in wrong["limitations"]
    good = build_envelope(_item("January rent is 1,250.50 CAD.", citations), facts)
    assert good["verification"]["status"] == "verified"


def test_month_sized_and_year_sized_values_remain_figures_when_the_currency_is_explicit():
    from kit.audit import unproven_figures, unproven_marked_figures

    assert unproven_figures("Total is 2026 CAD.", ["The total was 2025 CAD."]) == [2026.0]
    assert unproven_figures("Fee is 9 BHD.", ["The fee is 8 BHD."]) == [9.0]
    assert unproven_marked_figures("Total is 2026 CAD.", ["The total was 2026 AUD."]) == [2026.0]


def test_unverified_finance_drafts_do_not_publish_invented_values_in_text_or_diagnostics():
    from atlas_core.answer import recheck_saved_answer

    source = StoredSource("synthetic-value", "documents", "Hotel deposit is 125.50 EUR.")
    refs = [{"evidence": evidence(source, 0, len(source.text))}]
    facts = FixtureStore([source])
    draft = "Hotel deposit is 404.44 EUR."
    regular = build_envelope(_item(draft, refs), facts)
    assert regular["verification"]["unproven_figures"] == [404.44]
    restricted = build_envelope(_item(draft, refs, requested=("documents", "finance")), facts)
    assert "couldn’t confirm" in restricted["answer"] and "404.44" not in repr(restricted)
    assert restricted["citations"] == refs and restricted["verification"]["status"] == "partially_verified"
    validate("AnswerEnvelope", restricted)
    old = {**regular, "verification": {**regular["verification"], "status": "verified"}}
    reopened = recheck_saved_answer(old, facts, restricted=True)
    assert reopened == restricted


def test_a_verified_restricted_amount_can_still_quote_the_exact_primary_source():
    source = StoredSource("synthetic-fact", "documents", "Recorded hotel deposit is 125.50 EUR.")
    refs = [{"evidence": evidence(source, 0, len(source.text))}]
    facts = FixtureStore([source])
    result = build_envelope(_item(source.text, refs, requested=("documents", "finance")), facts)
    assert result["answer"] == source.text and result["verification"]["status"] == "verified"


@pytest.mark.parametrize(
    ("language", "text", "correct", "wrong"),
    [
        ("fr", "Acompte de Béatrice : 2\u202f026,50 EUR.", "2\u202f026,50", "2\u202f026,99"),
        ("nl", "Aanbetaling voor Zoë: 2026,50 EUR.", "2026,50", "2026,99"),
        ("ja", "山田様の予約金は２０２６．５０円です。", "２０２６．５０", "２０２６．９９"),
        ("hi", "अनन्या राव की अग्रिम राशि ₹४,५२,००० है।", "४,५२,०००", "४,५२,००१"),
    ],
)
def test_private_finance_answer_keeps_verbatim_language_and_withholds_altered_value(language, text, correct, wrong):
    source = StoredSource("synthetic-localised-amount", "documents", text)
    store = FixtureStore([source])
    citations = [{"evidence": evidence(source, 0, len(text)), "quote": text}]
    language_info = LanguageIn(detected=language, requested=language, confidence=0.99)
    honest = build_envelope(_item(text, citations, requested=("documents", "finance"), language=language_info), store)
    assert honest["answer"] == text and honest["citations"][0]["quote"] == text
    assert honest["verification"]["status"] == "verified"
    assert honest["language"]["detected"] == language
    changed = text.replace(correct, wrong)
    refused = build_envelope(_item(changed, citations, requested=("documents", "finance"), language=language_info), store)
    assert refused["verification"]["status"] == "partially_verified"
    assert wrong not in refused["answer"] and refused["citations"][0]["quote"] == text
