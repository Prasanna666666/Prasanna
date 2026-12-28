"""The answer path streams: draft text reaches the sink while the model is still generating, a long reply is not cut at an old cap, and the
task's event stream carries `partial_answer` events before the closing event, with no draft text kept once the task is finished.

Everything here is synthetic: a fake `mlx_lm` engine and a throwaway encrypted task store. No model, no network, no real owner data.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from test_mlx_runtime import FakeMlx, ctx, runtime, verified

from atlas_core.intelligence import partial_answer_sink, partial_answers
from atlas_core.mlx_runtime import AnswerTextStream
from atlas_core.tasks import _error

KEY = "b" * 64
DECISION = {"decision": "allow", "policy_version": "1", "reason_code": "granted", "permitted_source_types": ["documents"], "denied": []}
NOW = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)


def _run(store, task_id: str) -> None:
    for step in ("policy_checked", "queued", "running"):
        store.transition(task_id, step, NOW)


def _feed_by_char(text: str) -> list[str]:
    stream = AnswerTextStream()
    return [piece for char in text if (piece := stream.feed(char))]


def test_the_answer_text_is_read_out_of_the_reply_as_it_arrives_and_citations_are_not():
    reply = json.dumps({"answer": "Rent is due on the 1st.", "citations": [{"passage": 1, "quote": "due on the 1st"}]})
    assert "".join(_feed_by_char(reply)) == "Rent is due on the 1st."
    assert "citations" not in "".join(_feed_by_char(reply)) and "passage" not in "".join(_feed_by_char(reply))


def test_escapes_split_across_chunks_are_decoded_once_complete():
    reply = '{"answer": "line one\\nline \\u00e9 \\"quoted\\" back\\\\slash", "citations": []}'
    stream = AnswerTextStream()
    pieces = [stream.feed(part) for part in ("{\"answer\": \"line one\\", "n", "line \\u00", "e9 \\\"quoted\\\" back\\\\", "slash\", \"cit")]
    assert "".join(pieces) == 'line one\nline \u00e9 "quoted" back\\slash'


def test_a_plain_reply_is_shown_as_it_arrives_and_a_data_object_without_an_answer_is_not():
    stream = AnswerTextStream()
    assert stream.feed("plain text reply") + stream.feed(" with no JSON at all") == "plain text reply with no JSON at all"
    assert AnswerTextStream().feed('{"skill": "search-sources"}') == ""


def test_tokens_reach_the_sink_before_the_reply_has_finished(tmp_path):
    reply = json.dumps({"answer": "first part second part third part", "citations": []})
    pieces = [reply[i : i + 6] for i in range(0, len(reply), 6)]
    timeline: list[str] = []

    class Streaming(FakeMlx):
        def stream_generate(self, model, tokenizer, prompt, max_tokens):
            for index, piece in enumerate(pieces):
                timeline.append(f"token {index}")
                yield SimpleNamespace(text=piece)

    rt = runtime(Streaming())
    rt.load(verified(tmp_path))
    with partial_answers(lambda text: timeline.append(f"sink {text}")):
        answer = rt.complete("m1", ctx(), 32768)
    assert answer.text == "first part second part third part"
    first_sink = next(i for i, entry in enumerate(timeline) if entry.startswith("sink "))
    assert first_sink < len(pieces) - 1, "the first piece of text was not delivered until the reply had finished"
    assert "".join(entry[5:] for entry in timeline if entry.startswith("sink ")) == "first part second part third part"


def test_a_long_answer_is_delivered_whole_and_not_cut_at_the_old_limit(tmp_path):
    body = "word " * 2500  # about 12,500 characters: far beyond the former 1024-token cap
    reply = json.dumps({"answer": body.strip(), "citations": []})
    pieces: list[str] = []

    class Long(FakeMlx):
        def stream_generate(self, model, tokenizer, prompt, max_tokens):
            for start in range(0, len(reply), 4):
                yield SimpleNamespace(text=reply[start : start + 4])

    rt = runtime(Long())
    rt.load(verified(tmp_path))
    with partial_answers(pieces.append):
        answer = rt.complete("m1", ctx(), 32768)
    assert answer.text == body.strip()
    assert "".join(pieces) == body.strip()


def test_a_failing_sink_does_not_change_or_stop_the_answer(tmp_path):
    reply = json.dumps({"answer": "still complete", "citations": []})

    class Plain(FakeMlx):
        def stream_generate(self, model, tokenizer, prompt, max_tokens):
            for start in range(0, len(reply), 5):
                yield SimpleNamespace(text=reply[start : start + 5])

    def broken(_text: str) -> None:
        raise OSError("socket closed")

    rt = runtime(Plain())
    rt.load(verified(tmp_path))
    with partial_answers(broken):
        assert rt.complete("m1", ctx(), 32768).text == "still complete"


def test_no_sink_is_active_outside_the_block():
    assert partial_answer_sink() is None
    with partial_answers(lambda _text: None):
        assert partial_answer_sink() is not None
    assert partial_answer_sink() is None


def test_partial_answers_precede_the_closing_event_and_are_blanked_once_finished(tmp_path):
    from atlas_core.tasks import TaskStore

    store = TaskStore(tmp_path / "tasks.db", KEY)
    try:
        request = {
            "source_scope": ["documents"],
            "budget": {"max_seconds": 600, "max_retries": 0},
            "idempotency_key": "answer-flow-1",
            "objective": "synthetic question",
        }
        task, _new = store.create(request, DECISION, NOW)
        task_id = task["task_id"]
        _run(store, task_id)
        store.append_partial(task_id, "Rent is ")
        store.append_partial(task_id, "due on the 1st.")
        events = store.events_after(task_id, 0)
        assert [e["type"] for e in events if e["type"] == "partial_answer"] == ["partial_answer", "partial_answer"]
        seqs = [e["seq"] for e in events]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
        store.transition(task_id, "failed", NOW, reason="needs_attention", events=[_error("needs_attention", task_id)])
        after = store.events_after(task_id, 0)
        assert [e["type"] for e in after][-1] == "error"
        drafts = [e for e in after if e["type"] == "partial_answer"]
        assert len(drafts) == 2 and all(e["delta"] == "" for e in drafts)  # sequence numbers kept, text gone
        store.append_partial(task_id, "late text")  # a finished task records no more draft text
        assert not any(e.get("delta") == "late text" for e in store.events_after(task_id, 0))
    finally:
        store.close()


def test_partial_answer_text_is_not_stored_after_a_task_is_cancelled(tmp_path):
    from atlas_core.tasks import TaskStore

    store = TaskStore(tmp_path / "tasks.db", KEY)
    try:
        task, _new = store.create({"source_scope": ["documents"], "budget": {"max_seconds": 600, "max_retries": 0}, "idempotency_key": "answer-flow-2", "objective": "x"}, DECISION, NOW)
        _run(store, task["task_id"])
        store.append_partial(task["task_id"], "draft words")
        store.transition(task["task_id"], "cancelled", NOW, reason="cancelled", events=[_error("task_cancelled", task["task_id"])])
        assert all(e.get("delta", "") == "" for e in store.events_after(task["task_id"], 0))
    finally:
        store.close()
