"""The website chat streams the answer as the Core writes it, shows no check or correction lines, and asks for the default sources on first use.

Synthetic data only. The Core is replaced by fakes; the stream reader is tested against a fake HTTP response, so no socket is opened.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link
from atlas_client import AtlasClient

TASK = "task-stream123"


class FakeCore:
    """A CoreLink stand-in: a task record, its answer, the events it has sent so far, and the consent state and enable calls."""

    def __init__(self, record, answer=None, events=(), consent=None, enabled=None):
        self.record, self.answer = record, answer
        self.events = list(events)
        self.consent = consent
        self.enabled = enabled if enabled is not None else {}
        self.enable_calls = []
        self.reads = []

    def task(self, task_id, part):
        if part == "":
            return self.record
        if part == "answer":
            return self.answer
        return None

    def draft_events(self, task_id, after, window=0.0):
        self.reads.append(after)
        return [event for event in self.events if event["seq"] > after]

    def fetch(self, path):
        if path == "/v1/learning/recommendation?workflow=chat":
            return None  # LEARN-01: a finished answer asks for the advisory recommendation; there is none here
        assert path == atlas_chat_web.CONSENT_PATH
        return self.consent

    def enable(self, source, nonce):
        self.enable_calls.append((source, nonce))
        return self.enabled.get(source, {"grants": []})


@pytest.fixture(autouse=True)
def fresh_process_state():
    atlas_chat_web._ASKED.clear()
    atlas_chat_web._DRAFTS.clear()
    yield
    atlas_chat_web._ASKED.clear()
    atlas_chat_web._DRAFTS.clear()


def partial(seq, delta):
    return {"seq": seq, "task_id": TASK, "type": "partial_answer", "delta": delta}


def running():
    return {"task_id": TASK, "state": "running"}


def test_a_partial_answer_is_shown_as_growing_text_before_the_final_answer():
    core = FakeCore(running(), events=[partial(1, "The boiler "), partial(2, "cost 120")])
    assert "id='answer-live' data-state='running'" in atlas_chat_web.block(core, TASK, page=f"/?task={TASK}")  # the page once; the words arrive by themselves
    first = atlas_chat_web.live(core, TASK)
    assert first["text"] == "The boiler cost 120" and not first["done"]

    core.events.append(partial(3, " pounds."))
    assert atlas_chat_web.live(core, TASK)["text"] == "The boiler cost 120 pounds."
    assert core.reads == [0, 2]  # each refresh reads only what is new: no text is shown twice

    core.record = {"task_id": TASK, "state": "completed"}
    core.answer = {"answer": "The boiler cost 120 pounds.", "citations": []}
    assert atlas_chat_web.live(core, TASK) == {"done": True, "now": "", "text": "The boiler cost 120 pounds."}
    final = atlas_chat_web.block(core, TASK, page=f"/?task={TASK}")
    assert "data-state='running'" not in final  # the final answer replaces the draft
    assert final.count("The boiler cost 120 pounds.") == 1
    assert TASK not in atlas_chat_web._DRAFTS


def test_a_source_withdrawn_during_the_answer_shows_no_draft_text():
    core = FakeCore(running(), events=[partial(1, "private words"), {"seq": 2, "task_id": TASK, "type": "error", "error": {"code": "source_denied"}}])
    assert atlas_chat_web.live(core, TASK)["text"] == ""
    core.events.append(partial(3, " more"))
    assert atlas_chat_web.live(core, TASK)["text"] == ""  # once blocked, the task shows no draft until its final answer


def test_a_check_that_failed_adds_no_check_or_correction_line_to_the_answer():
    core = FakeCore(
        {"task_id": TASK, "state": "completed"},
        answer={"answer": "The boiler cost 120.", "citations": [], "verification": {"status": "unverified"}, "limitations": []},
    )
    out = atlas_chat_web.block(core, TASK, page=f"/?task={TASK}")
    assert "The boiler cost 120." in out
    said = re.sub(r"<form class='learning-feedback'.*?</form>", "", out, flags=re.DOTALL)  # LEARN-01: the owner's own rating buttons
    for words in ("Checking", "not verified", "Correction", "correction"):
        assert words not in said


def test_a_question_over_the_old_length_limit_is_still_sent_to_the_core():
    sent = []

    class Post(FakeCore):
        def post(self, path, body):
            sent.append((path, body))
            return {"task_id": TASK, "state": "queued"}

    core = Post(running())
    assert atlas_chat_web.start(core, "word " * 300) == TASK
    assert sent and sent[0][0] == "/v1/tasks"


def test_default_sources_are_asked_for_one_at_a_time_and_a_refusal_does_not_block_the_rest():
    core = FakeCore(running(), consent={"grants": [], "sources": []}, enabled={"finance": None})
    atlas_chat_web.grant_defaults(core)
    assert [source for source, _ in core.enable_calls] == list(atlas_chat_web.DEFAULT_SOURCES)
    assert all(len(nonce) >= 8 for _, nonce in core.enable_calls)
    atlas_chat_web.grant_defaults(core)  # asked at most once per run of the website
    assert len(core.enable_calls) == len(atlas_chat_web.DEFAULT_SOURCES)


def test_a_source_the_owner_disconnected_stays_off_until_the_owner_turns_it_on():
    withdrawn = {"grants": [{"source_type": "documents", "revoked": True, "grant_id": "grant-1"}], "sources": []}
    core = FakeCore(running(), consent=withdrawn)
    atlas_chat_web.grant_defaults(core)
    assert [source for source, _ in core.enable_calls] == [source for source in atlas_chat_web.DEFAULT_SOURCES if source != "documents"]


def test_no_source_line_only_when_nothing_is_granted():
    nothing = {"grants": [{"source_type": "documents", "revoked": True, "grant_id": "g"}], "sources": []}
    assert atlas_chat_web.no_source_connected(FakeCore(running(), consent=nothing)) is True
    granted = {"grants": [{"source_type": "documents", "revoked": False, "grant_id": "g"}], "sources": []}
    assert atlas_chat_web.no_source_connected(FakeCore(running(), consent=granted)) is False
    assert atlas_chat_web.no_source_connected(FakeCore(running(), consent=None)) is False  # the Core did not answer: nothing is claimed


class FakeResponse:
    """An HTTP response whose lines come from a list; a timeout after the last line stands for the end of the window."""

    status = 200

    def __init__(self, lines):
        self._lines = list(lines)
        self._conn = self

    def readline(self):
        if not self._lines:
            raise TimeoutError("window ended")
        return self._lines.pop(0)

    def close(self):
        pass


def test_the_stream_window_keeps_whole_frames_and_drops_a_frame_cut_short():
    client = AtlasClient("/unused", None, "client-test")
    lines = [
        b'data: {"seq": 1, "task_id": "task-stream123", "type": "partial_answer", "delta": "Hel"}\n',
        b"\n",
        b'data: {"seq": 2, "task_id": "task-stream123", "type": "partial_answer", "delta": "lo"}\n',
        b'data: {"seq": 3, "task_id": "task-str',
    ]
    seen = []

    def fake_call(method, target, body=None, **_):
        seen.append((method, target))
        return FakeResponse(lines)

    client._call = fake_call
    client._done = lambda response: None
    events = client.stream_window(TASK, after=0, window=0.5)
    assert seen == [("GET", f"/v1/tasks/{TASK}/events?after=0")]
    assert [event["seq"] for event in events] == [1, 2]
    assert "".join(event["delta"] for event in events) == "Hello"


def test_the_core_link_reads_the_draft_only_for_a_valid_task_id():
    class Client:
        def __init__(self):
            self.calls = []

        def stream_window(self, task_id, after, window):
            self.calls.append((task_id, after, window))
            return [partial(1, "x")]

    client = Client()
    link = atlas_core_link.CoreLink(client)
    assert link.draft_events("../etc/passwd", 0) == [] and client.calls == []
    assert link.draft_events(TASK, 0) == [partial(1, "x")]
    assert client.calls == [(TASK, 0, atlas_core_link.DRAFT_WINDOW)]
