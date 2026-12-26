"""PRD-4-06 / UC-L09 on the Home page: choosing a model for the next question keeps the SAME conversation (the question it follows), the file attached
to the composer, the typed question and the Temporary tick; the picker carries those through, and the Details line shows the selected and the effective
model, its role, runtime and routing reason, and the measured total duration (or says it is unavailable). SYNTHETIC values only; no model is loaded."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import atlas_chat_web
import atlas_home_web
import atlas_photos
import pytest
import test_home_attachment as _home_tests  # the real Home server, the fixture and the synthetic picture helpers
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import World
from test_home_attachment import QUESTION, TOTAL, attached, drawn, raw
from test_model_choice import _ask, _start, owner  # the Core helpers of the choice tests (synthetic documents, stub models)
from test_site_sessions import CHROMIUM

from atlas_core import contracts

TASK = "task-20251225-ab12"
PICK = {"choice": "primary-1", "task": TASK, "attached": "tok123", "file": "notes.txt", "draft": "and the boiler?", "temporary": "1"}


def _query(location: str) -> dict[str, list[str]]:
    parts = urlsplit(location)
    assert parts.path == "/home"
    return parse_qs(parts.query)


def test_a_model_choice_returns_to_the_same_conversation_with_the_attachment_draft_and_temporary_mode():
    where = _query(atlas_home_web.model_return(PICK, "The next question will use model primary-1."))
    assert where["task"] == [TASK]  # the follow-up continues this conversation
    assert where["attached"] == ["tok123"] and where["file"] == ["notes.txt"]  # the file on the question stays
    assert where["draft"] == ["and the boiler?"]  # the typed question stays in the box
    assert where["temporary"] == ["1"]  # and so does the Temporary tick
    assert where["notice"] == ["The next question will use model primary-1."]


def test_a_model_choice_without_a_conversation_or_attachment_adds_nothing_else():
    where = _query(atlas_home_web.model_return({"choice": "auto"}, "The next question will use Auto."))
    assert set(where) == {"notice"}
    hostile = _query(atlas_home_web.model_return({"choice": "auto", "task": "../../etc", "draft": "x" * 5000}, "ok"))
    assert "task" not in hostile and len(hostile["draft"][0]) == 2000  # a malformed id is dropped; the draft is kept to the Home limit


def test_the_picker_keeps_the_conversation_and_the_question_box_through_the_switch():
    state = {"choice": "auto", "eligible": [{"model_id": "primary-1", "role": "primary", "runtime": "stub"}]}
    picker = atlas_home_web.model_picker(state, TASK)
    assert f"<input type='hidden' name='task' value='{TASK}'>" in picker
    page = atlas_home_web.home_page(_Site(), model_choice=state, follow=TASK).decode()
    assert f"name='task' value='{TASK}'" in page  # the picker is inside the same page as the conversation it continues
    assert "querySelectorAll('[form=\"home-ask\"]')" in page  # the composer's hidden fields (file, tick, follow) are copied into the picker
    assert "add('draft'" in page  # and the typed question, through the same script


def test_the_details_name_the_selected_and_effective_model_and_the_measured_duration():
    model = {"model_id": "deep-1", "role": "deep", "runtime": "stub", "route_reason": "deep_model"}
    record = {"created_at": "2026-12-25T10:00:00.000000Z", "updated_at": "2026-12-25T10:00:02.500000Z", "state": "completed"}
    answer = {
        "model": model,
        "activity": {
            "model_calls": 1,
            "model_selection": "owner",
            "input_tokens": 120,
            "output_tokens": 40,
            "first_token_ms": 310,
            "generation_ms": 1900,
            "tokens_per_second": 21.05,
            "selected_model": "deep-1",
            "sources": [{"source_type": "documents", "passages": 3, "cited": 1}],
        },
    }
    html = atlas_chat_web._details(answer, record)
    assert "You chose this model" in html and "deep-1" in html and "role: deep" in html and "runtime: stub" in html
    assert "<dt>Selected model</dt><dd>deep-1: You chose this model</dd>" in html  # PRD-4-06: the choice and the model that ran are two lines
    assert "<dt>Effective model</dt><dd>deep-1 (role: deep, runtime: stub, deep model)</dd>" in html
    assert "<dt>Tool and search evidence</dt>" in html and "documents: 3 passages retrieved, 1 cited" in html
    assert "deep model" in html  # the routing reason, in words
    assert "Total duration" in html and "2.5 s" in html  # measured by the Core clock, question to last update
    assert "Input tokens" in html and "120" in html and "Output tokens" in html and "40" in html
    assert "Time to first token" in html and "310 ms" in html and "21.05 tokens per second" in html
    assert "Model version" in html and "not reported" in html  # the 1.1 model record carries no version: said, not invented


def test_the_details_say_unavailable_when_the_duration_or_speed_was_not_measured():
    answer = {
        "model": {"model_id": "primary-1", "role": "primary", "runtime": "stub", "route_reason": "primary_model"},
        "activity": {"model_calls": 2, "model_selection": "auto"},
    }
    html = atlas_chat_web._details(answer, {"state": "completed"})
    assert "Total duration" in html and "unavailable" in html
    assert "Generation speed" in html and "unavailable" in html  # two calls: no single speed is stated
    assert "Input tokens" in html and "unavailable" in html
    assert "<dt>Selected model</dt><dd>Auto: Atlas chose this model</dd>" in html  # the choice was recorded as Auto; the model that ran is the effective one
    assert "<dt>Tool and search evidence</dt><dd>no source record is available" in html  # an explicit unavailable state, never an empty list


class _Site:
    core_link = None
    docs = None
    files = None
    mail_connect = None


home = _home_tests.home  # the fixture: the real Handler and signed Core socket


# -- the Core: two distinct eligible models in one conversation, each answer keeps its own model ----------------------------------------------


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, deep=True)
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register("owner-mac-0001", w.owner_key.public_key(), owner=True)
    yield w
    w.close()


def _follow_up(world, core, first: str) -> tuple[str, dict]:
    """A real follow-up: the same request the Home page sends (`follow_up_of` the shown conversation), signed and answered by the Core."""
    question, scope = world.question("en-total")
    client = world.client()
    record = client.post_json(
        "/v1/tasks",
        {
            "objective": question,
            "source_scope": scope,
            "budget": {"max_seconds": 120, "max_retries": 1},
            "idempotency_key": uuid.uuid4().hex,
            "follow_up_of": first,
        },
    )
    task_id = str(record["task_id"])
    client.result(task_id)
    return task_id, core.service.answer_v11(task_id)


def test_two_distinct_eligible_models_answer_a_follow_up_in_one_conversation_and_each_answer_keeps_its_model(world):
    core = _start(world)
    owner(world).set_mode("research")
    assert {m["model_id"] for m in owner(world).model_choice()["eligible"]} == {"deep-1", "primary-1"}  # two distinct descriptors
    owner(world).set_model_choice("deep-1")
    first, before = _ask(world, core)  # a question about the documents (a source)
    owner(world).set_model_choice("primary-1")
    second, after = _follow_up(world, core, first)  # the follow-up, after the switch, in the SAME conversation
    assert core.service.conversation_marks(second) == {"conversation_id": first}  # the follow-up continues the conversation of the first question
    assert before["model"]["model_id"] == "deep-1" and after["model"]["model_id"] == "primary-1"
    assert before["model"]["role"] == "deep" and after["model"]["role"] == "primary"
    assert core.service.answer_v11(first) == before  # the earlier answer, its model and its evidence are unchanged
    assert after["activity"]["model_selection"] == "owner" and after["activity"]["model_calls"] == 1
    assert {item["task_id"] for item in owner(world).conversations()["items"]} == {first, second}


# -- the attachment answer and the kept draft through a model switch (PRD-4-06 on the Home page) ----------------------------------------------


def test_a_model_switch_keeps_the_edited_question_and_the_corrected_picture_words(home, monkeypatch):
    _, _, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [("Repair invoice tota1: EUR 120.00", 0.61)])
    token, _ = attached(web, "letter.png", drawn("Repair invoice"))  # the question box holds QUESTION when the file is attached
    edited = "What did the repair cost in all?"
    # what the Home page posts when the owner changes the model: the picker's choice, and what MODEL_SCRIPT copies from the composer
    form = {"choice": "auto", "attached": token, "draft": edited, "attached_text": TOTAL}
    status, where, _ = raw(web, "POST", "/model-choice", urlencode(form), "application/x-www-form-urlencoded")
    assert status == 303 and where.startswith("/home?")
    page = web.call("GET", where)
    assert f"value='{edited}'" in page and f"value='{QUESTION}'" not in page  # the owner's latest words, not the ones held at attach
    assert f"name='attached' value='{token}'" in page  # the file stays on the question
    assert f">{TOTAL}</textarea>" in page  # and the OCR correction survives the switch


def test_a_cleared_question_box_stays_cleared_through_a_model_switch(home, monkeypatch):
    _, _, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [("Repair invoice tota1: EUR 120.00", 0.61)])
    token, _ = attached(web, "letter.png", drawn("Repair invoice"))
    status, where, _ = raw(web, "POST", "/model-choice", urlencode({"choice": "auto", "attached": token, "draft": ""}), "application/x-www-form-urlencoded")
    assert status == 303
    page = web.call("GET", where)
    assert f"value='{QUESTION}'" not in page  # the earlier text held at attach time does not come back


def test_a_model_switch_keeps_the_conversation_the_next_question_follows(home):
    _, _, web = home
    status, asked, _ = raw(web, "POST", "/chat", urlencode({"q": QUESTION}), "application/x-www-form-urlencoded")
    assert status == 303 and "task=" in asked, asked  # an ordinary question starts a conversation
    task_id = re.search(r"task=([A-Za-z0-9_-]{8,64})", asked).group(1)
    page = web.call("GET", asked)
    assert f"name='follow' value='{task_id}'" in page
    status, where, _ = raw(
        web, "POST", "/model-choice", urlencode({"choice": "auto", "task": task_id, "draft": "and the boiler?"}), "application/x-www-form-urlencoded"
    )
    assert status == 303 and f"task={task_id}" in where
    after = web.call("GET", where)
    assert f"name='follow' value='{task_id}'" in after  # the next question still follows the same conversation
    assert f"name='task' value='{task_id}'" in after  # and the picker carries it again
    assert "value='and the boiler?'" in after


def test_a_model_switch_in_a_real_browser_keeps_the_edited_question_and_the_corrected_words(home, tmp_path, monkeypatch):
    """The owner edits the question box and a picture's words, then changes the model: both come back on the page, in a real browser."""
    playwright = pytest.importorskip("playwright.sync_api")
    if not CHROMIUM:
        pytest.skip("chromium is not installed")
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [("Repair invoice tota1: EUR 120.00", 0.61)])
    _, core, web = home
    base = f"http://127.0.0.1:{web.server.server_port}"
    (tmp_path / "letter.png").write_bytes(drawn("Repair invoice"))
    edited = "What did the repair cost in all?"
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM)
        page = browser.new_page()
        page.goto(f"{base}/?token={web.site.token}")
        with page.expect_navigation():
            page.locator("#attach-file").set_input_files(str(tmp_path / "letter.png"))
        page.locator("input[name=q]").fill(edited)
        page.locator("textarea[name=attached_text]").fill(TOTAL)  # the owner corrects the words read from the picture
        page.locator("select[name=choice]").select_option("primary-1")
        with page.expect_navigation():
            page.get_by_role("button", name="Use this model").click()
        assert page.locator("input[name=q]").input_value() == edited  # the latest question box text, not the one held at attach
        assert page.locator("textarea[name=attached_text]").input_value() == TOTAL  # the OCR correction survives the switch
        assert page.locator(".attached").count() == 1  # and the file stays on the question
        browser.close()
    assert core.model_choice.get() == "primary-1"


def test_an_attachment_answer_shows_the_normal_details_with_the_selected_and_effective_model(home):
    _, _, web = home
    token, _ = attached(web, "repair.txt", LETTER_TEXT.encode())
    answer = web.call("POST", "/chat", {"q": QUESTION, "attached": token})
    assert f">{TOTAL}</span>" in answer  # the exact quote, as before
    assert "<details class='activity'><summary>Details</summary>" in answer  # the same Details block as an ordinary answer
    assert "<dt>Selected model</dt><dd>Auto: Atlas chose this model</dd>" in answer  # the choice the question was asked under
    assert "<dt>Effective model</dt><dd>primary-1 (role: primary, runtime: stub, primary model)</dd>" in answer  # the model that wrote it
    assert (
        "<dt>Tool and search evidence</dt><dd>documents: 1 sections searched, 1 given to the model, 1 cited</dd>" in answer
    )  # the file's permitted source counts
    assert "<dt>Answer-writing model calls</dt><dd>1</dd>" in answer
    assert "Exact quotes from this file only" in answer  # the file's own note stays


def test_an_attachment_answer_under_an_owner_choice_says_the_owner_chose_the_model(home):
    _world, core, web = home
    core.model_choice.set("primary-1")  # the owner's explicit choice (an eligible local model), set through the Core
    token, _ = attached(web, "repair.txt", LETTER_TEXT.encode())
    answer = web.call("POST", "/chat", {"q": QUESTION, "attached": token})
    assert "<dt>Selected model</dt><dd>primary-1: You chose this model</dd>" in answer
    assert "<dt>Effective model</dt><dd>primary-1 (role: primary, runtime: stub, primary model)</dd>" in answer


LETTER_TEXT = "Synthetic repair invoice.\n" + TOTAL + "\nPlease pay by 2027-03-01.\n"


def test_the_task_activity_names_the_owner_choice_apart_from_the_model_that_ran(world):
    core = _start(world)
    _auto, auto = _ask(world, core)
    assert "selected_model" not in auto["activity"] and auto["activity"]["model_selection"] == "auto"  # Auto names no selected model
    owner(world).set_model_choice("primary-1")
    _task, answer = _ask(world, core)
    assert answer["activity"]["selected_model"] == answer["model"]["model_id"] == "primary-1"  # the choice, and the model that ran
    contracts.validate("AnswerEnvelope", answer, "1.1")  # the 1.1 contract names both, and nothing else new


def test_a_cleared_ocr_correction_stays_cleared_through_a_model_switch(home, monkeypatch):
    """An earlier corrected word is cleared in the ordinary form (the words put back to what was read): a model switch must not bring it back."""
    _, _, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [("Repair invoice tota1: EUR 120.00", 0.61)])
    token, _ = attached(web, "letter.png", drawn("Repair invoice"))
    status, _where, _ = raw(
        web, "POST", "/model-choice", urlencode({"choice": "auto", "attached": token, "draft": "", "attached_text": TOTAL}), "application/x-www-form-urlencoded"
    )
    assert status == 303
    status, where, _ = raw(
        web,
        "POST",
        "/model-choice",
        urlencode({"choice": "auto", "attached": token, "draft": "", "attached_text": "Repair invoice tota1: EUR 120.00"}),
        "application/x-www-form-urlencoded",
    )
    assert status == 303
    page = web.call("GET", where)
    assert f">{TOTAL}</textarea>" not in page  # the correction is gone
    assert "tota1" in page  # the words read from the picture are back


def test_an_emptied_ocr_box_clears_a_saved_correction_through_a_model_switch(home, monkeypatch):
    """The owner empties the picture's words box (a submitted empty field, not an absent one) and switches model: the saved correction is cleared."""
    _, _, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [("Repair invoice tota1: EUR 120.00", 0.61)])
    token, _ = attached(web, "letter.png", drawn("Repair invoice"))
    edited = "What did the repair cost in all?"
    status, _where, _ = raw(
        web,
        "POST",
        "/model-choice",
        urlencode({"choice": "auto", "attached": token, "draft": edited, "attached_text": TOTAL}),
        "application/x-www-form-urlencoded",
    )
    assert status == 303
    status, where, _ = raw(
        web,
        "POST",
        "/model-choice",
        urlencode({"choice": "auto", "attached": token, "draft": edited, "attached_text": ""}),
        "application/x-www-form-urlencoded",
    )
    assert status == 303
    page = web.call("GET", where)
    assert f">{TOTAL}</textarea>" not in page  # the saved correction does not come back after the box was emptied
    assert f"value='{edited}'" in page  # the conversation draft is kept
    assert f"name='attached' value='{token}'" in page  # and the file stays on the question


def test_an_emptied_ocr_box_on_a_question_clears_a_saved_correction_and_asks_nothing(home, monkeypatch):
    """PRD-4-06: the owner empties the picture's words box and asks: the emptied box clears the saved correction, so no answer is written from the old words."""
    _, _, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [("Repair invoice tota1: EUR 120.00", 0.61)])
    token, _ = attached(web, "letter.png", drawn("Repair invoice"))
    status, _where, _ = raw(
        web, "POST", "/model-choice", urlencode({"choice": "auto", "attached": token, "draft": "", "attached_text": TOTAL}), "application/x-www-form-urlencoded"
    )
    assert status == 303
    answer = web.call("POST", "/chat", {"q": QUESTION, "attached": token, "attached_text": ""})
    assert "<section class='answer'>" not in answer  # no answer from the cleared (empty) words
    assert f">{TOTAL}</span>" not in answer  # the old saved correction is not quoted


def test_an_absent_ocr_box_keeps_a_saved_correction_through_a_model_switch(home, monkeypatch):
    """A switch that does not submit the words box at all keeps the correction already saved with the file."""
    _, _, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [("Repair invoice tota1: EUR 120.00", 0.61)])
    token, _ = attached(web, "letter.png", drawn("Repair invoice"))
    status, _where, _ = raw(
        web, "POST", "/model-choice", urlencode({"choice": "auto", "attached": token, "draft": "", "attached_text": TOTAL}), "application/x-www-form-urlencoded"
    )
    assert status == 303
    status, where, _ = raw(web, "POST", "/model-choice", urlencode({"choice": "auto", "attached": token, "draft": ""}), "application/x-www-form-urlencoded")
    assert status == 303
    page = web.call("GET", where)
    assert f">{TOTAL}</textarea>" in page  # the correction is still there


def test_an_attachment_answer_reports_the_measured_total_duration_not_unavailable(home):
    _, _, web = home
    token, _ = attached(web, "repair.txt", LETTER_TEXT.encode())
    answer = web.call("POST", "/chat", {"q": QUESTION, "attached": token})
    assert re.search(r"<dt>Total duration</dt><dd>\d+\.\d s</dd>", answer), answer  # measured by the Core for this answer
    assert "<dt>Total duration</dt><dd>unavailable</dd>" not in answer


def test_the_total_duration_is_measured_or_unavailable_and_never_invented():
    from atlas_core.attachment_answer import _elapsed_ms

    start = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)
    assert _elapsed_ms(start, start + timedelta(milliseconds=1234)) == 1234
    assert _elapsed_ms(start + timedelta(seconds=1), start) is None  # a clock that went backwards measures nothing
    assert atlas_chat_web._answer_duration({"total_ms": 2500}, {}) == "2.5 s"
    for bad in ({}, {"total_ms": True}, {"total_ms": -1}, {"total_ms": "2500"}, {"total_ms": 1.5}):
        assert atlas_chat_web._answer_duration(bad, {}) == "unavailable"


def test_a_long_attachment_says_how_many_sections_were_searched_and_how_many_the_model_was_given(home):
    _world, _core, web = home
    filler = "".join(f"Synthetic filler paragraph {n} about the garden. " for n in range(190))  # several sections of at most 1500 characters
    long_text = TOTAL + "\n" + filler[:11_000]
    token, _ = attached(web, "long.txt", long_text.encode())
    answer = web.call("POST", "/chat", {"q": QUESTION, "attached": token})
    shown = re.search(r"documents: (\d+) sections searched, (\d+) given to the model, \d+ cited", answer)
    assert shown, answer
    searched, given = int(shown.group(1)), int(shown.group(2))
    assert searched > given >= 1 and searched == -(-len(long_text) // 1500) and given <= 8
