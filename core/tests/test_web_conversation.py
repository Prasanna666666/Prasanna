"""PRD-P04 and PRD-P05, including the temporary chat: the one-chat Home over a real Core with a scripted local model and synthetic data. A follow-up keeps its conversation
across a restart, current saved facts reach the model and are shown as why they were used, and a temporary chat reads and saves none."""

from __future__ import annotations

import http.client
import http.server
import re
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_web
from test_memory import MemoryWorld, owner_delete

from atlas_core.gate import ModelAnswer
from atlas_core.mlx_runtime import build_prompt

PREFERENCE, CORRECTED = "I am vegetarian", "I am pescatarian now"
FIRST, FOLLOW = "Any ideas for supper tonight?", "What about the second option?"
OPTIONS = "1. lentil curry 2. mushroom risotto"


class Chat:
    """A started Core, the website in front of it, and a scripted local model that records every context it is given."""

    def __init__(self, tmp_path: Path, extra_files: dict[str, str] | None = None) -> None:
        self.world = MemoryWorld(tmp_path)
        for name, text in (extra_files or {}).items():
            (self.world.docs / name).write_text(text, encoding="utf-8")
        (self.world.docs / "supper.txt").write_text("Supper ideas tonight: chicken pie, lentil curry, mushroom risotto.", encoding="utf-8")
        self.seen: list = []
        self.world.runtime.complete = self._complete
        self.site = atlas_web.Site(self.world.docs, save_topics=False)
        atlas_web.Handler.site = self.site
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.start()
        self.world.enable(self.core, "documents")
        self.world.wait_indexed(self.core)

    def start(self) -> None:
        self.core = self.world.build()
        self.core.start()
        self.link = atlas_core_link.CoreLink(self.world.client())
        self.site.core_link, self.site.core_fetch, self.site.core_post = self.link, self.link.fetch, self.link.post

    def restart(self) -> None:
        self.core.close()
        self.world.cores.clear()
        for model_id in list(self.world.runtime.loaded()):  # a new process starts with no model in memory
            self.world.runtime.unload(model_id)
        self.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.site.close()
        self.world.close()

    def _complete(self, model_id, context, max_context, should_stop=lambda: False):
        self.seen.append(context)
        if "second option" in context.question:
            offered = context.turns[-1][1] if context.turns else ""
            return ModelAnswer("The second one is mushroom risotto." if "2. mushroom risotto" in offered else "Which list do you mean?")
        facts = " ".join(context.facts)
        if "vegetarian" in facts:
            return ModelAnswer(OPTIONS)
        return ModelAnswer("Fish stew." if "pescatarian" in facts else "Chicken pie.")

    def request(self, method: str, path: str, form: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        headers = {"Host": "127.0.0.1", "Cookie": f"{atlas_web.COOKIE}={self.site.token}"}
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(method, path, body=urlencode(form) if form is not None else None, headers=headers)
        response = conn.getresponse()
        return response.status, response.getheader("Location"), response.read().decode()

    def ask(self, question: str, page: str = "", **extra) -> tuple[str, str]:
        """Submit the Home form as shown on `page` (its hidden fields included); returns the finished task's page."""
        hidden = dict(re.findall(r"<input type='hidden' form='home-ask' name='(\w+)' value='([^']*)'>", page))
        status, location, _ = self.request("POST", "/chat", {"q": question, **hidden, **extra})
        assert status == 303 and location.startswith("/home?task="), location
        task_id = parse_qs(urlsplit(location).query)["task"][0]
        for _ in range(400):
            if self.link.task(task_id, "")["state"] in ("completed", "partially_completed", "failed", "cancelled", "expired"):
                break
            time.sleep(0.02)
        status, _, body = self.request("GET", location)
        assert status == 200
        return task_id, body

    def answer(self, task_id: str) -> dict:
        return self.link.task(task_id, "answer")


@pytest.fixture
def chat(tmp_path):
    made = Chat(tmp_path)
    yield made
    made.close()


def test_a_follow_up_after_a_restart_keeps_the_conversation_and_shows_why_a_fact_was_used(chat):
    saved = chat.link.post("/v1/memory/remember", {"text": PREFERENCE, "topic": "diet", "category": "preference"})
    first, page = chat.ask(FIRST)
    assert OPTIONS in page and "Why used" in page and f"Saved fact: {PREFERENCE}" in page and "version 1, your own statement" in page
    assert chat.seen[-1].facts == (PREFERENCE,) and chat.seen[-1].turns == ()
    assert "name='follow' value=" in page  # the next question follows the shown conversation (hidden field; Home shows no control)
    chat.restart()
    second, page = chat.ask(FOLLOW, page)
    assert "The second one is mushroom risotto." in page and f"/home?task={first}'>Earlier question 1" in page
    assert chat.seen[-1].turns == ((FIRST, OPTIONS),) and chat.seen[-1].facts == (PREFERENCE,)
    prompt = build_prompt(chat.seen[-1])
    assert PREFERENCE in prompt and FIRST in prompt and "2. mushroom risotto" in prompt
    assert chat.link.task(second, "")["conversation_id"] == first
    assert chat.answer(second)["used_context"] == {"facts": [{"memory_id": saved["memory_id"], "version": 1}], "turns": [first]}


def test_only_the_four_latest_earlier_turns_reach_a_follow_up_in_one_conversation(chat):
    """PRD-P04: a Home conversation of six questions gives the model at most the four latest earlier turns; the oldest one is not carried."""
    questions = [f"Supper question number {n} about tonight?" for n in range(1, 7)]
    page = ""
    for question in questions:
        _, page = chat.ask(question, page)
    turns = chat.seen[-1].turns
    assert [question for question, _ in turns] == questions[1:5]
    assert all(answer == "Chicken pie." for _, answer in turns)
    assert questions[0] not in build_prompt(chat.seen[-1])


@pytest.mark.parametrize("change", ["correct", "expire", "delete"])
def test_a_corrected_expired_or_deleted_fact_never_influences_a_later_answer(chat, change):
    owner = chat.world.client()
    saved = owner.remember(PREFERENCE, category="preference")
    _, page = chat.ask(FIRST)
    assert OPTIONS in page
    if change == "correct":
        owner.correct_memory(saved["memory_id"], 1, CORRECTED)
    elif change == "expire":
        owner.set_memory_expiry(saved["memory_id"], 1, (chat.world.clock() + timedelta(seconds=60)).isoformat())
        chat.world.clock.advance(120)
    else:
        owner_delete(owner, [saved["memory_id"]])
    _, later = chat.ask("Could you suggest what to cook for supper?", page)
    context = chat.seen[-1]
    assert context.turns == ((FIRST, ""),)  # the question stays; the answer shaped by the old fact is not carried forward
    assert "vegetarian" not in build_prompt(context) and "lentil" not in "".join(answer for _, answer in context.turns)
    if change == "correct":
        assert context.facts == (CORRECTED,) and "Fish stew." in later and CORRECTED in later
    else:
        assert context.facts == () and "Chicken pie." in later
    assert PREFERENCE not in later


def test_a_temporary_chat_neither_reads_nor_saves_memory_and_normal_chat_returns(chat):
    owner = chat.world.client()
    owner.remember(PREFERENCE, category="preference")
    _, home = chat.request("GET", "/home")[1:]
    assert "name='temporary'" not in home and "Temporary chat" not in home  # Home has no temporary-chat checkbox
    first, page = chat.ask(FIRST, temporary="1")
    assert "Chicken pie." in page and "Why used" not in page and "name='temporary' value='1'" in page  # the temporary chat is carried on the page, hidden
    assert "Your saved facts about this" not in page
    assert chat.seen[-1].facts == () and chat.link.task(first, "")["temporary"] is True
    _, page = chat.ask("I also dislike olives. " + FOLLOW, page)
    assert chat.seen[-1].facts == () and chat.seen[-1].turns == ((FIRST, "Chicken pie."),)
    assert [item["text"] for item in owner.search_memory("")["items"]] == [PREFERENCE]  # nothing new was saved
    _, normal = chat.ask("Any ideas for supper?")  # back on a fresh Home: the preference applies again and no temporary turn is carried
    assert OPTIONS in normal and chat.seen[-1].facts == (PREFERENCE,) and chat.seen[-1].turns == ()
    chat.ask(FIRST, normal, temporary="1")  # posting the temporary flag from an ordinary chat starts a new temporary one
    assert chat.seen[-1].turns == () and chat.seen[-1].facts == ()
    mixed = {"objective": "x", "source_scope": ["documents"], "budget": {"max_seconds": 60, "max_retries": 0}, "idempotency_key": "f" * 32}
    assert chat.link.post("/v1/tasks", {**mixed, "follow_up_of": first}) is None  # an ordinary question never continues a temporary one


def test_a_deleted_earlier_question_is_not_carried_into_a_follow_up(chat):
    first, _ = chat.ask(FIRST)
    held = chat.link.post("/v1/conversations/change", {"task_id": first, "change": "delete"})
    chat.world.client().approve(held["approval_id"])
    chat.link.post("/v1/conversations/change", {"task_id": first, "change": "delete", "approval_id": held["approval_id"]})
    status, location, _ = chat.request("POST", "/chat", {"q": FOLLOW, "follow": first})
    assert status == 303 and "did+not+take" in location


def test_the_chat_keeps_earlier_turns_on_screen_and_drops_one_the_core_no_longer_has(chat, monkeypatch):
    first, page = chat.ask(FIRST)
    second, page = chat.ask(FOLLOW, page)
    shown = [page.index(f"<p class='bubble you'>{words}</p>") for words in (FIRST, FOLLOW)]
    assert shown == sorted(shown) and f"href='/home?task={first}'>Sources and details</a>" in page
    real = chat.link.task
    monkeypatch.setattr(chat.link, "task", lambda task_id, part: None if task_id == first else real(task_id, part))
    page = chat.request("GET", f"/home?task={second}")[2]
    assert f"<p class='bubble you'>{FOLLOW}</p>" in page and f"<p class='bubble you'>{FIRST}</p>" not in page
