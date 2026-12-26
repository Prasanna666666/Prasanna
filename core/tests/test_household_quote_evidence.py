"""UC-066 ordinary owner quote review, source reopening and reviewed local-model help, real signed Handler/Core."""

from __future__ import annotations

import hashlib
import random
import re

import atlas_attach_web
import atlas_core_link
import atlas_household_evidence_web
from test_household_workspace import form_of
from test_operations_api import OpsWorld
from test_web_compare_and_filters import Website

from atlas_core.errors import CoreError
from atlas_core.household import _adds_up, comparable_total
from atlas_core.household_quote import EVIDENCE_FIELDS, facts, validate_reviewed_quote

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


def test_a_long_source_is_sent_without_inserted_characters_inside_a_line():
    rng = random.Random(7)
    letters = "bcdfghjklmnpqrstvwxz"
    text = "zebra " + "".join(rng.choice(letters) for _ in range(19_990))  # one long line; no newline anywhere
    sent, whole = atlas_attach_web.passages(text, "zebra")
    assert whole is False
    assert "zebra" in sent
    assert text[1_000:1_300] in sent  # crosses the old 600-character cut inside one line, and is sent verbatim
    runs = [piece for piece in sent.split("\n") if piece]
    assert runs and all(piece in text for piece in runs)
    assert len(sent.encode()) <= atlas_attach_web.SENT_BYTES


def test_a_quote_that_only_joins_two_sent_pieces_is_not_shown_as_source(monkeypatch):
    rng = random.Random(11)
    letters = "bcdfghjklmnpqrstvwxz"
    text = "zebra " + "".join(rng.choice(letters) for _ in range(19_990)) + " zebra"  # kept groups 0, 1 and 5 leave a real gap
    question = "zebra"
    sent, _ = atlas_attach_web.passages(text, question)
    gap = sent.index("\n")
    fake = sent[gap - 5 : gap + 6]  # present in what was sent, but the newline there is not in the source
    assert fake in sent and fake not in text

    class Link:
        def post(self, route, body):
            assert body["text"] == sent
            return {"status": "verified_quotes", "original_sha256": hashlib.sha256(body["text"].encode()).hexdigest(), "quotes": [fake, "zebra"]}

    html_out = atlas_household_evidence_web._model(Link(), text, question)
    assert "<pre>zebra</pre>" in html_out
    assert f"<pre>{fake}</pre>" not in html_out


def test_bare_cr_lines_are_located_the_way_the_quote_reader_splits_them():
    text = "Supplier: Synthetic Tiles\rLabour: EUR 700.00\rTotal incl VAT: EUR 1200.00\r"
    reading = atlas_attach_web.Reading(text)
    parsed, lines = facts(text, reading.where)
    assert parsed["total_minor"] == 120000 and parsed["labour_minor"] == 70000
    found = {(row["field"], row["locator"]) for row in lines}
    assert ("supplier", "line 1") in found
    assert ("labour_minor", "line 2") in found
    assert ("total_minor", "line 3") in found


def test_crlf_and_lf_locators_are_unchanged():
    for text in ("A: 1\r\nSupplier: X\r\nTotal incl VAT: EUR 2.00\r\n", "A: 1\nSupplier: X\nTotal incl VAT: EUR 2.00\n"):
        _, lines = facts(text, atlas_attach_web.Reading(text).where)
        assert ("supplier", "line 2") in {(row["field"], row["locator"]) for row in lines}


def _reviewed(sha="a" * 64, text="Total incl VAT: EUR 1200.00\n"):
    """A body and its evidence exactly as the website builds them from one selected original."""
    fields, lines = facts(text, lambda _offset: "line 1")
    evidence = {"filename": "quote.txt", "sha256": sha, "lines": lines}
    return {"source": "quote.txt", "evidence": evidence, **{name: fields.get(name) for name in EVIDENCE_FIELDS}}


def test_malformed_evidence_is_invalid_request_not_a_server_error():
    validate_reviewed_quote(_reviewed())
    good = _reviewed()["evidence"]
    line = good["lines"][-1]
    bad = [
        "not a mapping",
        {"filename": "quote.txt", "lines": []},
        {**good, "extra": 1},
        {**good, "filename": "other.txt"},
        {**good, "lines": "line"},
        {**good, "lines": [{"field": "total_minor", "locator": "line 1"}]},
        {**good, "lines": [{**line, "excerpt": 5}]},
        {**good, "lines": [{**line, "field": "bogus"}]},
        {**good, "lines": [*good["lines"], dict(line)]},
        {**good, "lines": [*good["lines"], "row"]},
    ]
    for evidence in bad:
        try:
            validate_reviewed_quote({**_reviewed(), "evidence": evidence})
        except CoreError as error:
            assert error.code == "invalid_request"
        else:
            raise AssertionError(f"accepted malformed evidence: {evidence!r}")


def test_the_evidence_digest_must_be_a_sha256_hex_string():
    validate_reviewed_quote(_reviewed(sha="0123456789abcdef" * 4))  # a positive control with a valid digest
    for digest in ("", "A" * 64, "a" * 63, "a" * 65, "g" * 64, "a" * 63 + "\n", 12):
        try:
            validate_reviewed_quote(_reviewed(sha=digest))
        except CoreError as error:
            assert error.code == "invalid_request"
        else:
            raise AssertionError(f"accepted digest {digest!r}")


def test_local_model_groups_items_and_reviews_maintenance_without_changing_them(tmp_path):
    """UC-066: the local model reviews the exact recorded room and care facts; it cannot move an item or change a date."""
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    link = atlas_core_link.CoreLink(world.client())
    web = Website(world.docs, link)
    try:
        page = web.call("GET", "/household")
        assert "No items yet" in page
        web.call(
            "POST",
            "/household/item",
            form_of(page, "/household/item")
            | {"title": "Synthetic boiler", "room": "Kitchen", "bought_on": "2026-01-31", "maintenance_due": "2026-02-28", "maintenance_every_months": "12"},
        )
        page = web.call("GET", "/household")
        web.call("POST", "/household/item", form_of(page, "/household/item") | {"title": "Synthetic lamp", "room": "Hall", "bought_on": "2026-01-31"})
        before = link.fetch("/v1/records/inventory")["records"]
        assert len(before) == 2
        boiler = next(row for row in before if row["title"] == "Synthetic boiler")
        rooms_line = f"{boiler['id']} (revision {boiler['version']}): Synthetic boiler; location=Kitchen"
        care_line = f"{boiler['id']} (revision {boiler['version']}): Synthetic boiler; location=Kitchen; maintenance_due=2026-02-28; maintenance_last=not recorded; warranty_until=not recorded"

        world.runtime.current = "rooms"
        world.runtime.scripts["rooms"] = {"mode": "honest", "answer": rooms_line, "quote": rooms_line, "lang": "en"}
        reviewed = web.call("POST", "/household/assist-review", {"kind": "rooms"})
        assert "Review selected rooms facts" in reviewed and rooms_line in reviewed
        result = web.call("POST", "/household/assist-model", _fields(reviewed, "assist-model") | {"reviewed": "yes"})
        assert "Local model evidence · review only" in result and rooms_line in result

        world.runtime.current = "care"
        world.runtime.scripts["care"] = {"mode": "honest", "answer": care_line, "quote": care_line, "lang": "en"}
        reviewed = web.call("POST", "/household/assist-review", {"kind": "care"})
        assert "Review selected care facts" in reviewed and care_line in reviewed
        result = web.call("POST", "/household/assist-model", _fields(reviewed, "assist-model") | {"reviewed": "yes"})
        assert "Local model evidence · review only" in result and care_line in result

        assert link.fetch("/v1/records/inventory")["records"] == before and world.sent == []
    finally:
        web.close()
        world.close()


def test_a_stale_care_review_is_refused_and_no_model_answer_is_shown(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    link = atlas_core_link.CoreLink(world.client())
    web = Website(world.docs, link)
    try:
        page = web.call("GET", "/household")
        web.call("POST", "/household/item", form_of(page, "/household/item") | {"title": "Synthetic filter", "room": "Hall", "bought_on": "2026-01-31"})
        reviewed = web.call("POST", "/household/assist-review", {"kind": "care"})
        stale = _fields(reviewed, "assist-model") | {"reviewed": "yes", "sha256": "0" * 64}
        result = web.call("POST", "/household/assist-model", stale)
        assert "reviewed household records changed" in result and "Local model evidence" not in result
        assert world.sent == []
    finally:
        web.close()
        world.close()


def test_a_room_move_is_reviewed_and_saved_only_after_confirmation(tmp_path):
    """UC-066 room decision: the review shows the exact move and changes nothing; only the confirmed move is saved."""
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    link = atlas_core_link.CoreLink(world.client())
    web = Website(world.docs, link)
    try:
        page = web.call("GET", "/household")
        web.call("POST", "/household/item", form_of(page, "/household/item") | {"title": "Synthetic kettle", "room": "Kitchen", "bought_on": "2026-01-31"})
        page = web.call("GET", "/household")
        [row] = link.fetch("/v1/records/inventory")["records"]
        before = link.fetch("/v1/records/inventory")["records"]
        review = web.call("POST", "/household/move-review", {"id": row["id"], "version": str(row["version"]), "room": "Utility room"})
        assert "Review move" in review and "from <strong>Kitchen</strong> to <strong>Utility room</strong>" in review
        assert "Nothing is changed until you confirm." in review
        assert link.fetch("/v1/records/inventory")["records"] == before
        confirm = _fields(review, "move")
        assert confirm == {"nonce": confirm["nonce"], "id": row["id"], "version": str(row["version"]), "room": "Utility room", "confirmed": "yes"}
        done = web.call("POST", "/household/move", confirm)
        assert "Moved to Utility room." in done
        [moved] = link.fetch("/v1/records/inventory")["records"]
        assert moved["fields"]["location"] == "Utility room"
        same = web.call("POST", "/household/move-review", {"id": moved["id"], "version": str(moved["version"]), "room": "Utility room"})
        assert "already in Utility room" in same and "Nothing is changed until you confirm." not in same
        assert web.call("POST", "/household/move-review", {"id": "../x", "version": "1", "room": "Hall"}).count("Nothing was changed. Check the form") == 1
    finally:
        web.close()
        world.close()


def test_a_move_without_confirmation_changes_nothing(tmp_path):
    """UC-066: a bare move request, with no reviewed confirmation, saves nothing and no review form posts it."""
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    link = atlas_core_link.CoreLink(world.client())
    web = Website(world.docs, link)
    try:
        page = web.call("GET", "/household")
        web.call("POST", "/household/item", form_of(page, "/household/item") | {"title": "Synthetic radio", "room": "Kitchen", "bought_on": "2026-01-31"})
        page = web.call("GET", "/household")
        [row] = link.fetch("/v1/records/inventory")["records"]
        before = link.fetch("/v1/records/inventory")["records"]
        assert "action='/household/move'" not in page
        bare = {"id": row["id"], "version": str(row["version"]), "room": "Utility room"}
        assert "Nothing was changed. Check the form" in web.call("POST", "/household/move", bare)
        assert "Nothing was changed. Check the form" in web.call("POST", "/household/move", bare | {"confirmed": "no"})
        assert link.fetch("/v1/records/inventory")["records"] == before
    finally:
        web.close()
        world.close()
