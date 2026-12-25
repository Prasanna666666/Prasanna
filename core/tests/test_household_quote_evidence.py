"""UC-066 ordinary owner quote review, source reopening and reviewed local-model help, real signed Handler/Core."""

from __future__ import annotations

import re

import atlas_core_link
from test_household_workspace import form_of
from test_operations_api import OpsWorld
from test_web_compare_and_filters import Website

from atlas_core.household import _adds_up, comparable_total
from atlas_core.household_quote import facts

QUOTE = "Supplier: Synthetic Tiles\n  Labour: EUR 700.00  \nMaterials: EUR 300.00\nOther costs: EUR 0.00\nTax: EUR 200.00\nTotal incl VAT: EUR 1200.00\n"


def _fields(page, action):
    block = page.split(f"action='/household/{action}'", 1)[1].split("</form>", 1)[0]
    return dict(re.findall(r"<input type='hidden' name='([^']+)' value='([^']*)'>", block))


def test_original_quote_is_reviewed_saved_reopened_and_withheld_after_source_changes(tmp_path):
    world = OpsWorld(tmp_path)
    target = world.docs / "quote.txt"
    target.write_text(QUOTE)
    world.runtime.current = "quote"
    world.runtime.scripts["quote"] = {"mode": "honest", "answer": "Total incl VAT: EUR 1200.00", "quote": "Total incl VAT: EUR 1200.00", "lang": "en"}
    core = world.build()
    core.start()
    link = atlas_core_link.CoreLink(world.client())
    web = Website(world.docs, link)
    try:
        shown = web.call("GET", "/household")
        project = web.call("POST", "/household/project", form_of(shown, "/household/project") | {"title": "Synthetic kitchen"})
        selected = _fields(project, "quote-review") | {"file": "quote.txt"}
        denied = web.call("POST", "/household/quote-review", selected)
        assert "Documents are not allowed now" in denied and "Review original: quote.txt" not in denied
        world.enable(core, "documents", index=False)
        reviewed = web.call("POST", "/household/quote-review", selected)
        assert "Review original: quote.txt" in reviewed and "  Labour: EUR 700.00  " in reviewed
        assert "line 2" in reviewed and "Approve these source-backed facts" in reviewed
        state = link.household("/v1/household/projects", None)["result"]
        assert not state["projects"][0]["quotes"]
        local = web.call("POST", "/household/quote-model", _fields(reviewed, "quote-model") | {"reviewed": "yes"})
        assert "Local model evidence · review only" in local and "Total incl VAT: EUR 1200.00" in local
        assert link.household("/v1/household/projects", None)["result"] == state

        stale_form = _fields(reviewed, "quote-save") | {"reviewed": "yes"}
        target.write_text(QUOTE.replace("1200.00", "1300.00"))
        stale = web.call("POST", "/household/quote-save", stale_form)
        assert "quote original changed" in stale and link.household("/v1/household/projects", None)["result"] == state
        target.write_text(QUOTE)
        saved = web.call("POST", "/household/quote-save", stale_form)
        assert "Saved reviewed original quote" in saved and "Open exact original" in saved
        quote = link.household("/v1/household/projects", None)["result"]["projects"][0]["quotes"][0]
        assert quote["total_minor"] == 120000 and quote["adds_up"] is True
        assert any(row["excerpt"] == "  Labour: EUR 700.00  " for row in quote["evidence"]["lines"])
        open_form = _fields(saved, "quote-source")
        opened = web.call("POST", "/household/quote-source", open_form)
        assert "Exact original: quote.txt" in opened and "  Labour: EUR 700.00  " in opened
        target.write_text(QUOTE.replace("1200.00", "1300.00"))
        changed = web.call("POST", "/household/quote-source", open_form)
        assert "quote original has changed" in changed and "1300.00" not in changed and "Exact original: quote.txt" not in changed
        core.designation.withdraw("documents", "household-original-withdraw")
        denied = web.call("POST", "/household/quote-source", open_form)
        assert "Documents are not allowed now" in denied and "Exact original: quote.txt" not in denied
        assert world.sent == [] and world.erased == []
    finally:
        web.close()
        world.close()


def test_household_model_reviews_exact_grocery_facts_but_does_not_change_them(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    link = atlas_core_link.CoreLink(world.client())
    web = Website(world.docs, link)
    try:
        shown = web.call("GET", "/household")
        web.call("POST", "/household/grocery", form_of(shown, "/household/grocery") | {"title": "Synthetic rice", "quantity": "2 bags"})
        before = link.fetch("/v1/records/groceries")["records"]
        [row] = before
        exact = f"{row['id']} (revision {row['version']}): Synthetic rice; quantity=2 bags; status=needed"
        world.runtime.current = "groceries"
        world.runtime.scripts["groceries"] = {"mode": "honest", "answer": exact, "quote": exact, "lang": "en"}
        reviewed = web.call("POST", "/household/assist-review", {"kind": "shopping"})
        assert "Review selected shopping facts" in reviewed and exact in reviewed
        result = web.call("POST", "/household/assist-model", _fields(reviewed, "assist-model") | {"reviewed": "yes"})
        assert "Local model evidence · review only" in result and exact in result
        assert link.fetch("/v1/records/groceries")["records"] == before and world.sent == []
    finally:
        web.close()
        world.close()


def test_known_included_tax_must_reconcile_to_parts_and_tax():
    row = {"total_minor": 1000, "labour_minor": 500, "materials_minor": 400, "other_minor": 100, "tax_minor": 200, "tax_included": True}
    assert _adds_up(row) is False and comparable_total(row) is None
    assert _adds_up({**row, "total_minor": 1200}) is True
    parsed, _ = facts("Supplier: A\nTotal incl VAT: EUR 20.00\nTotal incl VAT: EUR 25.00", lambda _: "line")
    assert "total_minor" not in parsed and "tax_included" not in parsed
