"""UC-066 project rules at the Core: stages, choices, removals, caps and the quote facts an owner copied. Synthetic data only."""

from __future__ import annotations

import pytest

from atlas_core import household
from atlas_core.errors import CoreError


def quote_body(**changes: object) -> dict:
    body: dict = dict.fromkeys((*household.FIGURES, *household.OPTIONAL, "source_date"))
    body.update(supplier="Synthetic Tiles", source="synthetic-quote.pdf", currency="EUR", includes=["Tiling"], excludes=[])
    body.update(changes)
    return body


def project_state(*titles: str) -> dict:
    state: dict = {"projects": [], "next": 1}
    for title in titles:
        household.change_projects(state, {"op": "project", "title": title})
    return state


def add_quote(state: dict, project_id: str = "project-1", **changes: object) -> str:
    household.change_projects(state, {"op": "quote", "project_id": project_id, **quote_body(**changes)})
    return state["projects"][0]["quotes"][-1]["id"]


def test_a_stage_outside_the_closed_list_is_refused_and_the_project_keeps_its_stage():
    state = project_state("Synthetic bathroom")
    household.change_projects(state, {"op": "stage", "project_id": "project-1", "stage": "under_way"})
    with pytest.raises(CoreError) as refused:
        household.change_projects(state, {"op": "stage", "project_id": "project-1", "stage": "bogus"})
    assert refused.value.code == "invalid_request" and state["projects"][0]["stage"] == "under_way"


def test_choosing_then_removing_the_chosen_quote_clears_the_choice_and_keeps_the_other_original():
    state = project_state("Synthetic bathroom")
    first, second = add_quote(state, supplier="Alpha Tiles"), add_quote(state, supplier="Beta Baths")
    household.change_projects(state, {"op": "choose", "project_id": "project-1", "quote_id": second})
    assert state["projects"][0]["chosen"] == second
    household.change_projects(state, {"op": "remove_quote", "project_id": "project-1", "quote_id": second})
    project = state["projects"][0]
    assert project["chosen"] is None and [q["id"] for q in project["quotes"]] == [first]
    assert project["quotes"][0]["supplier"] == "Alpha Tiles"


def test_removing_a_quote_that_was_not_chosen_leaves_the_choice_in_place():
    state = project_state("Synthetic bathroom")
    first, second = add_quote(state, supplier="Alpha Tiles"), add_quote(state, supplier="Beta Baths")
    household.change_projects(state, {"op": "choose", "project_id": "project-1", "quote_id": first})
    household.change_projects(state, {"op": "remove_quote", "project_id": "project-1", "quote_id": second})
    assert state["projects"][0]["chosen"] == first


def test_clearing_a_choice_with_no_quote_is_allowed_but_naming_an_unknown_quote_is_not_found():
    state = project_state("Synthetic bathroom")
    add_quote(state)
    household.change_projects(state, {"op": "choose", "project_id": "project-1", "quote_id": None})
    assert state["projects"][0]["chosen"] is None
    for op, quote_id in (("choose", "quote-99"), ("remove_quote", "quote-99"), ("remove_quote", None)):
        with pytest.raises(CoreError) as missing:
            household.change_projects(state, {"op": op, "project_id": "project-1", "quote_id": quote_id})
        assert missing.value.code == "not_found"
    with pytest.raises(CoreError) as no_project:
        household.change_projects(state, {"op": "stage", "project_id": "project-9", "stage": "done"})
    assert no_project.value.code == "not_found"


def test_the_project_and_quote_caps_are_enforced_at_the_core():
    state = project_state(*(f"Synthetic project {n}" for n in range(household.MAX_PROJECTS)))
    with pytest.raises(CoreError) as too_many_projects:
        household.change_projects(state, {"op": "project", "title": "One more"})
    assert too_many_projects.value.code == "invalid_request" and len(state["projects"]) == household.MAX_PROJECTS
    state = project_state("Synthetic bathroom")
    for n in range(household.MAX_QUOTES):
        add_quote(state, supplier=f"Supplier {n}")
    with pytest.raises(CoreError) as too_many_quotes:
        add_quote(state, supplier="One more")
    assert too_many_quotes.value.code == "invalid_request" and len(state["projects"][0]["quotes"]) == household.MAX_QUOTES


def test_scope_items_are_deduplicated_ignoring_case_and_spacing_and_capped():
    state = project_state("Synthetic bathroom")
    quote = add_quote(state, includes=["Tiling", "tiling ", "  Waste   removal"], excludes=["Plumbing"])
    stored = next(q for q in state["projects"][0]["quotes"] if q["id"] == quote)
    assert stored["includes"] == ["Tiling", "Waste removal"] and stored["excludes"] == ["Plumbing"]
    many = [f"Item {n}" for n in range(household.MAX_SCOPE + 5)]
    capped = add_quote(state, includes=many)
    assert len(next(q for q in state["projects"][0]["quotes"] if q["id"] == capped)["includes"]) == household.MAX_SCOPE


def test_a_quote_cannot_include_and_exclude_the_same_item_whatever_the_case():
    state = project_state("Synthetic bathroom")
    with pytest.raises(CoreError) as clash:
        add_quote(state, includes=["Tiling"], excludes=["tiling"])
    assert clash.value.code == "invalid_request" and state["projects"][0]["quotes"] == []


@pytest.mark.parametrize("day", ["2026-02-30", "26-12-01", "tomorrow"])
def test_a_date_that_is_not_a_real_day_is_refused_not_guessed(day: str):
    state = project_state("Synthetic bathroom")
    with pytest.raises(CoreError) as bad:
        add_quote(state, source_date=day)
    assert bad.value.code == "invalid_request" and state["projects"][0]["quotes"] == []


def test_a_quote_that_gives_no_date_keeps_the_date_unknown_in_the_comparison():
    state = project_state("Synthetic bathroom")
    add_quote(state, total_minor=100000, tax_included=False, tax_minor=None)
    stored = state["projects"][0]["quotes"][0]
    assert stored["source_date"] is None and stored["valid_until"] is None
    view = household.compare_quotes(state["projects"][0]["quotes"])
    assert view is None  # one quote is not compared
