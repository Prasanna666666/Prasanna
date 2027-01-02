"""UC-056: ordinary Today comparison component, source-backed values and owner edits."""

from __future__ import annotations

from dataclasses import replace
from html.parser import HTMLParser

import pytest
from atlas_decision_web import PATH, REMEMBER_PATH, request_from_form, section

from atlas_core.decision_workspace import Evidence, Interval, outcomes, recommend

MOVING_SOURCE = Evidence("rent-near", "Apartment offer, page 2", "monthly", Interval(110000, 110000), "EUR", "2026-12-20", "task-moving", 1)
BUYING_SOURCE = Evidence("device-price", "Local shop quotation", "upfront", Interval(50000, 50000), "EUR", "2026-12-21", "task-buying", 0)


def moving() -> dict[str, str]:
    return {
        "title": "Move closer to work",
        "months": "12",
        "currency": "EUR",
        "priority": "cost",
        "name1": "Closer apartment",
        "upfront1": "800",
        "monthly1_source": MOVING_SOURCE.ref,
        "time1": "8",
        "name2": "Keep present home",
        "upfront2": "0",
        "monthly2": "900",
        "time2": "25",
    }


def buying() -> dict[str, str]:
    return {
        "title": "Replace washing machine",
        "months": "36",
        "currency": "EUR",
        "priority": "cost",
        "name1": "Buy now",
        "upfront1_source": BUYING_SOURCE.ref,
        "monthly1": "15..20",
        "time1": "1",
        "name2": "Repair existing",
        "upfront2": "180",
        "monthly2": "28",
        "time2": "3",
    }


def test_moving_decision_uses_permitted_source_and_recomputes_horizon_and_priority():
    form = moving()
    choice = request_from_form(form, [MOVING_SOURCE])
    result = outcomes(choice)
    assert result[0].total_cost == Interval(1400000, 1400000)
    assert result[1].total_cost == Interval(1080000, 1080000)
    assert recommend(choice, result).winner == "Keep present home"
    html = section(form, [MOVING_SOURCE])
    assert "Consider Keep present home" in html
    assert "14000.00 EUR" in html and "10800.00 EUR" in html
    assert "Apartment offer, page 2" in html and "2026-12-20" in html
    assert "/source?task=task-moving&amp;n=1" in html
    changed = {**form, "months": "24", "priority": "time"}
    html = section(changed, [MOVING_SOURCE])
    assert "Consider Closer apartment" in html
    assert "192.00 h" in html and "600.00 h" in html
    assert "27200.00 EUR" in html and "21600.00 EUR" in html
    assert "value='24'" in html and "name='priority'" in html


def test_buying_decision_keeps_range_and_edit_turns_source_into_assumption():
    form = buying()
    choice = request_from_form(form, [BUYING_SOURCE])
    result = outcomes(choice)
    assert result[0].total_cost == Interval(104000, 122000)
    assert result[1].total_cost == Interval(118800, 118800)
    assert recommend(choice, result).winner is None
    html = section(form, [BUYING_SOURCE])
    assert "1040.00–1220.00 EUR" in html
    assert "No clear winner" in html and "Local shop quotation" in html
    changed = {**form, "upfront1": "350"}
    choice = request_from_form(changed, [BUYING_SOURCE])
    result = outcomes(choice)
    assert result[0].total_cost == Interval(89000, 107000)
    assert choice.options[0].upfront.evidence is None
    assert recommend(choice, result).winner == "Buy now"
    html = section(changed, [BUYING_SOURCE])
    assert "Consider Buy now" in html and "890.00–1070.00 EUR" in html
    assert "350.00 EUR <small>Owner assumption" in html
    assert "/source?task=task-buying" not in html  # the selected old source is not cited as the edited amount


def test_unknown_is_not_zero_and_no_recommendation_is_made():
    form = {**buying(), "monthly2": ""}
    choice = request_from_form(form, [BUYING_SOURCE])
    result = outcomes(choice)
    assert result[1].total_cost is None
    assert recommend(choice, result).winner is None
    assert "Unknown; not included as zero" in section(form, [BUYING_SOURCE])


@pytest.mark.parametrize("changes", [{"months": "0"}, {"months": "121"}, {"upfront1": "-1"}, {"monthly1": "30..20"}, {"name2": "Buy now"}, {"monthly1": "NaN"}])
def test_bad_input_rejected_without_discarding_edit(changes):
    form = {**buying(), **changes}
    with pytest.raises(ValueError):
        request_from_form(form, [BUYING_SOURCE])
    html = section(form, [BUYING_SOURCE])
    assert "role='alert'" in html
    assert "Replace washing machine" in html
    assert "Decision outcome" not in html
    assert "Remember my decision" not in html


def test_only_currently_permitted_evidence_can_be_used():
    form = buying()
    for evidence in ([], [replace(BUYING_SOURCE, currency="USD")], [replace(BUYING_SOURCE, metric="monthly")]):
        html = section(form, evidence)
        assert "selected source is unavailable" in html
        assert "Decision outcome" not in html
    assert "Local shop quotation" not in section(form, [])


class FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.fields: set[str] = set()
        self.form_paths: list[tuple[str | None, str | None]] = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in ("input", "select") and values.get("name"):
            self.fields.add(values["name"])
        if tag == "form":
            self.form_paths.append((values.get("method"), values.get("action")))


def test_rendered_ordinary_editor_round_trip_and_local_only_action():
    first = section(evidence=[MOVING_SOURCE])
    parser = FormParser()
    parser.feed(first)
    assert set(moving()) <= parser.fields
    assert parser.form_paths == [("post", PATH)]
    assert "Nothing is saved or committed" in first
    changed = {**moving(), "monthly1": "800"}
    html = section(changed, [MOVING_SOURCE])
    assert "value='800'" in html and "Consider Closer apartment" in html
    assert "800.00 EUR <small>Owner assumption" in html


def test_third_option_and_exact_tie_are_honest():
    form = {**moving(), "name3": "Another apartment", "upfront3": "0", "monthly3": "900", "time3": "10"}
    choice = request_from_form(form, [MOVING_SOURCE])
    result = outcomes(choice)
    assert len(result) == 3
    assert recommend(choice, result).winner is None


def test_labels_and_source_titles_are_escaped():
    source = replace(MOVING_SOURCE, label="<b>Offer</b>")
    form = {**moving(), "name1": "<b>Choice</b>"}
    html = section(form, [source])
    assert "<b>Offer</b>" not in html and "<b>Choice</b>" not in html
    assert "&lt;b&gt;Offer&lt;/b&gt;" in html and "&lt;b&gt;Choice&lt;/b&gt;" in html


def test_no_source_draft_is_usable_but_nothing_claimed_as_evidence():
    initial = section()
    assert "No permitted evidence was supplied" in initial
    assert "value='12'" not in initial and "value='EUR' selected" not in initial and "value='cost' selected" not in initial
    form = {**moving(), "monthly1_source": "", "monthly1": "800"}
    html = section(form)
    assert "Consider Closer apartment" in html
    assert "No permitted evidence was supplied" in html
    assert "Owner assumption" in html and "Show source" not in html


def test_chromium_component_submits_and_resubmits_both_scenarios():
    """Hosted browser fixture intercepts one component path; no outside requests or real Core claimed."""
    from urllib.parse import parse_qs

    from atlas_style import CSS
    from test_site_sessions import CHROMIUM

    playwright = pytest.importorskip("playwright.sync_api")
    if CHROMIUM is None:
        pytest.skip("Chromium is not installed")
    base = "http://atlas-component.test"
    posted = []
    evidence = [MOVING_SOURCE, BUYING_SOURCE]

    def render(route):
        if route.request.url != base + PATH:
            route.abort()
            return
        form = None
        if route.request.method == "POST":
            form = {key: values[0] for key, values in parse_qs(route.request.post_data or "", keep_blank_values=True).items()}
            posted.append(form)
        body = (
            "<!doctype html><html lang='en'><head><title>Decision workspace</title><style>"
            + CSS
            + "</style></head><body>"
            + section(form, evidence)
            + "</body></html>"
        )
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)

    def send(page, form):
        for key, val in form.items():
            field = page.locator(f"[name='{key}']")
            if field.evaluate("e => e.tagName") == "SELECT":
                field.select_option(val)
            else:
                field.fill(val)
        button = page.get_by_role("button", name="Compare scenarios")
        button.focus()
        with page.expect_navigation():
            page.keyboard.press("Enter")

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROMIUM)
        try:
            page = browser.new_page(viewport={"width": 390, "height": 800})
            page.route("**/*", render)
            page.goto(base + PATH)
            send(page, moving())
            assert page.get_by_role("heading", name="Consider Keep present home").is_visible()
            assert page.get_by_text("14000.00 EUR", exact=True).first.is_visible()
            assert page.get_by_role("link", name="Show source").first.get_attribute("href") == "/source?task=task-moving&n=1"
            send(page, {"months": "24", "priority": "time"})
            assert page.get_by_role("heading", name="Consider Closer apartment").is_visible()
            assert page.get_by_text("192.00 h", exact=True).first.is_visible()
            page.goto(base + PATH)
            send(page, buying())
            assert page.get_by_text("No clear winner", exact=False).first.is_visible()
            send(page, {"upfront1": "350"})
            assert page.get_by_role("heading", name="Consider Buy now").is_visible()
            assert page.get_by_role("link", name="Show source").count() == 0
            assert len(posted) == 4
        finally:
            browser.close()


def _memory_form(page: str) -> dict[str, str]:
    """The actual rendered optional form, not a separately invented memory request."""
    import re
    from html import unescape

    body = page.split(f"<form method='post' action='{REMEMBER_PATH}'>", 1)[1].split("</form>", 1)[0]
    assert "name='text'" in body and "rows='4'" in body and "required" in body
    assert "Save my decision to Memory" in body
    return {key: unescape(value) for key, value in re.findall(r"<input type='hidden' name='([^']+)' value='([^']*)'>", body)}


def test_reviewed_decision_is_saved_only_on_owner_request_and_survives_restart(tmp_path):
    """Ordinary Today -> existing Memory owner route, real signed Core and synthetic record."""
    from datetime import timedelta

    import atlas_core_link
    from test_memory import MemoryWorld
    from test_web_compare_and_filters import Website

    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    web = None
    try:
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        assert REMEMBER_PATH not in web.call("GET", PATH)
        comparison = {**moving(), "monthly1_source": "", "monthly1": "1100"}
        compared = web.call("POST", PATH, comparison)
        assert "Consider Keep present home" in compared
        form = _memory_form(compared)
        assert {key: form[key] for key in ("topic", "category", "confidence")} == {
            "topic": "Move closer to work",
            "category": "life_context",
            "confidence": "confirmed",
        }
        assert form["review_title"] == "Move closer to work" and form["review_monthly1"] == "1100"
        assert "14000.00 EUR" not in repr(form)  # sourced or calculated amounts and recommendation are not stored
        assert world.client().search_memory("")["items"] == []
        web.call("POST", PATH, {**comparison, "months": "24"})
        assert world.client().search_memory("")["items"] == []  # recalculation is never a write
        # The owner may choose differently from Atlas, and records only their own decision and reason.
        note = "I chose the closer apartment because I value a shorter commute."
        expires = (world.clock() + timedelta(hours=1)).astimezone().strftime("%Y-%m-%dT%H:%M")
        saved = web.call("POST", REMEMBER_PATH, {**form, "text": note, "expires": expires})
        assert "Saved." in saved and note in saved and "You told Atlas this." in saved
        (record,) = world.client().search_memory("")["items"]
        assert record["text"] == note and record["topic"] == form["topic"] and record["category"] == "life_context"
        assert record["provenance"] == {"kind": "owner_statement"} and record["expires_at"]

        web.close()
        web = None
        world.close()
        world.cores.clear()
        restarted = world.build()
        restarted.start()
        web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
        assert note in web.call("GET", "/memory")
        (after,) = world.client().search_memory("")["items"]
        assert after["memory_id"] == record["memory_id"] and after["text"] == note
        # Expiry remains the ordinary Memory policy, not a new independent retention store.
        world.clock.advance(7200)
        assert note not in web.call("GET", "/memory")
        assert world.client().search_memory("")["items"] == []
    finally:
        if web is not None:
            web.close()
        world.close()


def test_no_memory_key_refuses_the_owner_decision_without_creating_a_store(tmp_path):
    import atlas_core_link
    from test_operations_api import OpsWorld
    from test_web_compare_and_filters import Website

    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    web = None
    try:
        web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
        compared = web.call("POST", PATH, {**moving(), "monthly1_source": "", "monthly1": "1100"})
        form = _memory_form(compared)
        refused = web.call("POST", REMEMBER_PATH, {**form, "text": "I chose the nearer option because it saves time."})
        assert "Nothing was saved." in refused
        assert core.memory is None and not (tmp_path / "core" / "memory.db").exists()
    finally:
        if web is not None:
            web.close()
        world.close()


def test_two_independently_selected_signed_sources_survive_draft_edits_and_save_review(tmp_path):
    """Second ordinary workflow: two signed shop offer source views, retained draft, stale-save refusal."""
    import contextlib
    import re
    import time
    from html import unescape

    import atlas_core_link
    from atlas_decision_evidence import picked_link
    from test_memory import MemoryWorld
    from test_web_compare_and_filters import Website

    from atlas_core.errors import CoreError

    world = MemoryWorld(tmp_path)
    (world.docs / "washer-a.txt").write_text("Fixture washer offer A\nPurchase price: EUR 450.00\n", encoding="utf-8")
    (world.docs / "washer-b.txt").write_text("Fixture washer offer B\nPurchase price: EUR 650.00\n", encoding="utf-8")
    world.runtime.current = "washer"
    world.runtime.scripts["washer"] = {
        "mode": "honest_all",
        "lang": "en",
        "answer": "Purchase price: EUR 450.00\nPurchase price: EUR 650.00",  # exact separate subject clauses, each grounded in its own document
        "quotes": ["EUR 450.00", "EUR 650.00"],
    }
    core = world.build()
    core.start()
    web = None
    try:
        link = atlas_core_link.CoreLink(world.client())
        world.enable(core, "documents")
        world.wait_indexed(core)
        task = link.post(
            "/v1/tasks",
            {
                "objective": "What are the fixture washer offer purchase prices?",
                "source_scope": ["documents"],
                "budget": {"max_seconds": 60, "max_retries": 0},
                "idempotency_key": "6" * 32,
            },
        )
        task_id = task["task_id"]
        with contextlib.suppress(CoreError):
            core.service.run(task_id)
        for _ in range(200):
            if link.task(task_id, "")["state"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        answer = link.task(task_id, "answer")
        assert link.task(task_id, "")["state"] == "completed" and len(answer["citations"]) >= 2
        web = Website(world.docs, link)
        links = {}
        for n in range(len(answer["citations"])):
            view = web.call("GET", f"/source?task={task_id}&n={n}")
            found = re.search(r"href='(/today/decision\?[^']+)'", view)
            if found:
                url = unescape(found[1])
                pick = picked_link(url)
                for amount in ("450.00", "650.00"):
                    if f"Purchase price: EUR {amount}" in view:
                        links[amount] = (url, pick.ref("upfront"), n)
        assert len(links) == 2 and links["450.00"][2] != links["650.00"][2]
        first, first_ref, first_index = links["450.00"]
        second, second_ref, second_index = links["650.00"]
        assert answer["citations"][first_index]["evidence"]["source_id"] != answer["citations"][second_index]["evidence"]["source_id"]

        def carry(page):
            return unescape(re.search(r"name='citation_catalogue' value='([^']*)'", page)[1])

        initial = web.call("GET", first)
        form = {**buying(), "upfront1_source": first_ref, "citation_catalogue": carry(initial)}
        first_compare = web.call("POST", PATH, form)
        form["citation_catalogue"] = carry(first_compare)
        # The second source view's exact link can be pasted, while both original options and amounts remain.
        added = web.call("POST", PATH, {**form, "additional_citation": second})
        assert first_ref in added and second_ref in added and "value='180'" in added and "value='36'" in added
        form.update(citation_catalogue=carry(added), upfront2="", upfront2_source=second_ref, months="12")
        compared = web.call("POST", PATH, form)
        assert "630.00–690.00 EUR" in compared and "986.00 EUR" in compared
        assert f"/source?task={task_id}&amp;n={first_index}" in compared and f"/source?task={task_id}&amp;n={second_index}" in compared
        reviewed = _memory_form(compared)
        note = "I chose the first washer offer because the reviewed cost was lower."
        assert world.client().search_memory("")["items"] == []
        saved = web.call("POST", REMEMBER_PATH, {**reviewed, "text": note})
        assert "Saved." in saved and note in saved
        (record,) = world.client().search_memory("")["items"]
        assert record["text"] == note and record["provenance"] == {"kind": "owner_statement"}
        # Change only the second offer: recomputation and the previously reviewed save must both refuse its stale version.
        (world.docs / "washer-b.txt").write_text("Fixture washer offer B\nPurchase price: EUR 750.00\n", encoding="utf-8")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        recomputed = web.call("POST", PATH, form)
        assert "selected source is unavailable" in recomputed and "986.00 EUR" not in recomputed and first_ref in recomputed
        refused = web.call("POST", REMEMBER_PATH, {**reviewed, "text": "Do not retain this stale decision."})
        assert "Nothing was saved" in refused and "Review the changed or unavailable" in refused
        assert "Do not retain this stale decision." in refused and REMEMBER_PATH not in refused
        assert [item["memory_id"] for item in world.client().search_memory("")["items"]] == [record["memory_id"]]
    finally:
        if web is not None:
            web.close()
        world.close()


def test_fixture_uses_two_independent_proven_numeric_subjects_not_a_broader_unproven_claim():
    from conftest import FixtureStore, evidence

    from atlas_core.answer import AnswerInput, LanguageIn, build_envelope
    from atlas_core.evidence import StoredSource

    sources = (
        StoredSource("docwasher-a", "documents", "Fixture washer offer A\nPurchase price: EUR 450.00\n"),
        StoredSource("docwasher-b", "documents", "Fixture washer offer B\nPurchase price: EUR 650.00\n"),
    )
    refs = [evidence(source, 0, len(source.text)) for source in sources]
    citations = [{"evidence": ref, "quote": quote} for ref, quote in zip(refs, ("EUR 450.00", "EUR 650.00"), strict=True)]

    def verify(draft: str):
        return build_envelope(
            AnswerInput("task-fixture-123", draft, citations, ["documents"], [], refs, language=LanguageIn("en", "en", 0.9)),
            FixtureStore(sources),
        )

    unsupported = verify("The two washer purchase prices are EUR 450.00 and EUR 650.00.")
    assert unsupported["verification"]["status"] == "partially_verified" and "partial_work" in unsupported["limitations"]
    grounded = verify("Purchase price: EUR 450.00\nPurchase price: EUR 650.00")
    assert grounded["verification"]["status"] == "verified" and len(grounded["citations"]) == 2
    assert "partial_work" not in grounded["limitations"]


TRAVEL_SOURCE = Evidence("flight-quote", "Flight quotation, row 4", "upfront", Interval(26000, 26000), "EUR", "2026-12-22", "task-travel", 2)


def travel() -> dict[str, str]:
    return {
        "title": "Attend the training course",
        "months": "1",
        "currency": "EUR",
        "priority": "cost",
        "name1": "Train",
        "upfront1": "120",
        "monthly1": "0",
        "time1": "10",
        "name2": "Flight",
        "upfront2_source": TRAVEL_SOURCE.ref,
        "monthly2": "0",
        "time2": "3",
    }


def test_travel_scenario_flips_recommendation_only_with_the_stated_priority_and_labels_estimates():
    form = travel()
    choice = request_from_form(form, [TRAVEL_SOURCE])
    cost = outcomes(choice)
    assert cost[0].total_cost == Interval(12000, 12000) and cost[1].total_cost == Interval(26000, 26000)
    assert recommend(choice, cost).winner == "Train"
    html = section(form, [TRAVEL_SOURCE])
    assert "Consider Train" in html and "120.00 EUR" in html and "260.00 EUR" in html
    assert "Flight quotation, row 4" in html and "2026-12-22" in html and "/source?task=task-travel&amp;n=2" in html
    assert "Owner assumption, not independently verified" in html  # the typed Train figures are not presented as facts

    timed = {**form, "priority": "time"}
    choice = request_from_form(timed, [TRAVEL_SOURCE])
    assert recommend(choice, outcomes(choice)).winner == "Flight"
    html = section(timed, [TRAVEL_SOURCE])
    assert "Consider Flight" in html and "3.00 h" in html and "10.00 h" in html

    fare = {**form, "upfront2": "200"}  # the owner adjusts the quoted fare: the quote is no longer the figure
    choice = request_from_form(fare, [TRAVEL_SOURCE])
    assert choice.options[1].upfront.evidence is None
    assert recommend(choice, outcomes(choice)).winner == "Train"
    assert "200.00 EUR <small>Owner assumption" in section(fare, [TRAVEL_SOURCE])


def test_horizon_bounds_recompute_exact_totals_and_recommendation():
    longest = request_from_form({**buying(), "months": "120"}, [BUYING_SOURCE])
    totals = outcomes(longest)
    assert totals[0].total_cost == Interval(230000, 290000)  # 500.00 one-off + 120 x 15..20
    assert totals[1].total_cost == Interval(354000, 354000)  # 180.00 + 120 x 28.00
    assert recommend(longest, totals).winner == "Buy now"
    html = section({**buying(), "months": "120"}, [BUYING_SOURCE])
    assert "2300.00–2900.00 EUR" in html and "3540.00 EUR" in html

    shortest = request_from_form({**buying(), "months": "1"}, [BUYING_SOURCE])
    totals = outcomes(shortest)
    assert totals[0].total_cost == Interval(51500, 52000) and totals[1].total_cost == Interval(20800, 20800)
    assert recommend(shortest, totals).winner == "Repair existing"


def test_owner_note_is_escaped_in_the_optional_review_form():
    note = "<script>alert(1)</script> chose it"
    html = section({**moving(), "monthly1_source": "", "monthly1": "1100", "text": note}, [MOVING_SOURCE])
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; chose it" in html
