"""CHAT-03: a question sent with a picture is answered from what the device saw in it; the picture is never sent and never opens the photo library."""

from __future__ import annotations

import pytest
from conftest import World, grant, request
from test_api import CLIENT, Harness

from atlas_core.asked_photo import MAX_KEPT, TITLE, AskedPhotos
from atlas_core.contracts import ContractError, validate

SEEN = "Shows dog, grass. brown dog. Written in it: VET 12 MARCH"


class Access:
    def __init__(self, *kinds: str) -> None:
        self.kinds = set(kinds)

    def permitted(self, source_type: str) -> bool:
        return source_type in self.kinds


def test_the_picture_is_evidence_under_a_source_the_question_may_use():
    photos = AskedPhotos(Access("documents", "photos", "mail"))
    assert photos.passage(SEEN, {"photos", "documents"})["evidence"]["source_type"] == "photos"
    phone = photos.passage(SEEN, {"documents", "mail"})  # a paired phone may not ask over the library
    assert phone["evidence"]["source_type"] == "documents" and SEEN in phone["text"]
    assert photos.passage(SEEN, {"mail"})["evidence"]["source_type"] == "mail"
    assert photos.passage(SEEN, set()) is None


def test_it_can_be_cited_only_while_the_grant_stands_and_only_recent_ones_are_kept():
    access = Access("documents")
    photos = AskedPhotos(access)
    found = photos.passage(SEEN, {"documents"})
    source = photos.get(found["evidence"]["source_id"])
    assert source.text == found["text"] and source.title == TITLE and source.version_sha256 == found["evidence"]["version_sha256"]
    access.kinds.clear()
    assert photos.get(found["evidence"]["source_id"]) is None and photos.passage(SEEN, {"documents"}) is None
    access.kinds.add("documents")
    for number in range(MAX_KEPT):
        photos.passage(f"photo {number}", {"documents"})
    assert photos.get(found["evidence"]["source_id"]) is None


def test_a_question_carries_words_about_the_picture_never_the_picture():
    asked = {
        "objective": "What is this?",
        "source_scope": ["documents"],
        "budget": {"max_seconds": 60, "max_retries": 1},
        "idempotency_key": "photo-question-1",
    }
    validate("TaskRequest", asked | {"photo": SEEN}, "1.1")
    for wrong in ("", "x" * 4001, {"jpeg": "AAAA"}):
        with pytest.raises(ContractError):
            validate("TaskRequest", asked | {"photo": wrong}, "1.1")
    with pytest.raises(ContractError):
        validate("TaskRequest", asked | {"photo": SEEN}, "1.0")


# ---- through the real API and service ----------------------------------------------------------------------------------------------------------------------
def _phone(tmp_path, photos: AskedPhotos, facts: list[dict]) -> tuple[Harness, list]:
    """A paired phone (never an owner) asking a Core whose model records what it is given."""
    h = Harness(World(tmp_path, [grant("documents")]), owner=False)
    d = h.w.service._d
    d.asked_photo, d.memory_facts, d.memory_version = photos.passage, lambda _text: facts, lambda _id: 1
    d.paired_owner_active = lambda client: client == CLIENT
    stored = d.sources.get
    d.sources.get = lambda source_id: photos.get(source_id) or stored(source_id)
    given: list = []
    generate = d.model.generate

    def record(*args, **kwargs):
        given.append((args, kwargs))
        return generate(*args, **kwargs)

    d.model.generate = record
    return h, given


def _ask(h: Harness, words: str, key: str, **more) -> str:
    status, made = h.json("POST", "/v1/tasks", request(objective=words, key=key) | more, version="1.1")
    assert status == 201, made
    h.w.service.run(made["task_id"])
    return made["task_id"]


def test_a_phone_asks_about_two_pictures_in_one_chat_with_what_the_owner_told_atlas(tmp_path):
    fact = {
        "memory_id": "m-1",
        "version": 1,
        "text": "I do not eat nuts",
        "topic": "food",
        "confidence": "confirmed",
        "provenance": {"kind": "owner_statement"},
    }
    h, given = _phone(tmp_path, AskedPhotos(Access("documents")), [fact])
    first = _ask(h, "Which of these suit me?", "photo-ask-1", photo="Shows shelf. Written in it: Almond bar | Oat bar")
    assert "Almond bar | Oat bar" in str(given[-1]) and "I do not eat nuts" in str(given[-1])
    second = _ask(h, "And this one?", "photo-ask-2", photo="Shows packet. Written in it: Rice cakes", follow_up_of=first)
    assert "Rice cakes" in str(given[-1]) and "Almond bar" in str(given[-1])
    _ask(h, "Which did you prefer?", "photo-ask-3", follow_up_of=second)
    assert "Rice cakes" in str(given[-1]) and "Almond bar" in str(given[-1])


def test_a_revoked_phone_gets_no_saved_facts_and_a_new_chat_has_no_old_picture(tmp_path):
    fact = {
        "memory_id": "m-1",
        "version": 1,
        "text": "I do not eat nuts",
        "topic": "food",
        "confidence": "confirmed",
        "provenance": {"kind": "owner_statement"},
    }
    h, given = _phone(tmp_path, AskedPhotos(Access("documents")), [fact])
    _ask(h, "Which of these suit me?", "photo-ask-1", photo="Shows shelf. Almond bar")
    h.w.service._d.paired_owner_active = lambda _client: False
    _ask(h, "What is new?", "photo-ask-2")
    assert "nuts" not in str(given[-1]) and "Almond bar" not in str(given[-1])


def test_the_words_seen_in_a_picture_are_never_logged(tmp_path):
    h, _ = _phone(tmp_path, AskedPhotos(Access("documents")), [])
    _ask(h, "What is this?", "photo-ask-1", photo="Shows zebra-crossing-secret")
    assert "zebra-crossing-secret" not in "\n".join(h.w.lines)
