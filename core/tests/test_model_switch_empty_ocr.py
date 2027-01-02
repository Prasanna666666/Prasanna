"""UC-L09: a picture whose OCR finds no words keeps an empty words box, so the owner can type the words before asking. The typed words survive a
model switch (the redirect) and are the only text the chosen model is given. SYNTHETIC picture and words; scripted stub runtime only, no model is loaded."""

from __future__ import annotations

import time
from urllib.parse import urlencode

import atlas_photos
from test_home_attachment import TOTAL, attached, drawn, raw
from test_model_choice_home import home  # noqa: F401  (the real Home server and the two-model Core)
from test_model_switch_followup import DEPENDENT, _record  # the scripted-runtime recorder


def test_an_empty_ocr_picture_shows_an_empty_words_box_and_nothing_is_sent_until_words_are_typed(home, monkeypatch):  # noqa: F811
    world, _, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [])
    calls = _record(world)
    token, page = attached(web, "blank.png", drawn(" "))
    assert "name='attached_text'" in page and "No words were found in this picture" in page
    page = web.call("POST", "/chat", {"q": DEPENDENT, "attached": token, "attached_text": ""})
    assert "<section class='answer'>" not in page and f"name='attached' value='{token}'" in page
    assert calls == [], "an empty box asks no model"


def test_typed_words_for_an_empty_ocr_picture_survive_a_model_switch_and_only_they_reach_the_chosen_model(home, monkeypatch):  # noqa: F811
    world, core, web = home
    world.enable(core, "documents")
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [])
    token, page = attached(web, "blank.png", drawn(" "))
    assert "name='attached_text'" in page  # the owner sees the empty box and types into it
    calls = _record(world)
    status, where, _ = raw(
        web,
        "POST",
        "/model-choice",
        urlencode({"choice": "primary-1", "attached": token, "draft": DEPENDENT, "attached_text": TOTAL}),
        "application/x-www-form-urlencoded",
    )
    assert status == 303 and f"attached={token}" in where
    page = web.call("GET", where)
    assert f">{TOTAL}</textarea>" in page and f"name='attached' value='{token}'" in page  # the typed words stay on the question
    status, where, _ = raw(web, "POST", "/chat", urlencode({"q": DEPENDENT, "attached": token, "attached_text": TOTAL}))
    assert status == 303 and "task=" in where  # CHAT-03: a question with a picture is an ordinary chat question
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not any(TOTAL in p["text"] for _, context in calls for p in context.passages):
        time.sleep(0.05)
    given = [(model, context) for model, context in calls if any(TOTAL in p["text"] for p in context.passages)]
    assert given, "the typed words are the evidence the model is given"
    assert {model for model, _ in calls} == {"primary-1"}, "the chosen model answers, and no other"
