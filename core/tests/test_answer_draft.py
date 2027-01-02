"""Live answer streaming: the answer text is shown as the model produces it, the checked final still closes the answer, and a failed check is not a refusal."""

from __future__ import annotations

from collections.abc import Iterator
from typing import ClassVar

from conftest import StubModel, World, grant, request

from atlas_core.gate import _CONTEXT_MINT, ModelContext
from atlas_core.intelligence import partial_answer_sink, partial_answers
from atlas_core.mlx_runtime import AnswerTextStream, MlxRuntime
from atlas_core.tasks import TRANSITIONS

TOKENS = ["The total ", "due is ", "1250.50 euro."]


class StreamingModel(StubModel):
    """Emits the answer token by token through the live stream, then returns the checked answer as before.
    `live` records what the task's stream held while the model was still answering."""

    world: World | None = None
    live: ClassVar[list[dict]] = []

    def generate(self, context: ModelContext):
        sink = partial_answer_sink()
        for token in TOKENS:
            if sink is not None:
                sink(token)
        if self.world is not None:
            self.live = [e for tid in self.world.store.ids_in(tuple(TRANSITIONS)) for e in self.world.store.events_after(tid, 0)]
        return super().generate(context)


def _pieces(events: list[dict]) -> list[str]:
    return [e["delta"] for e in events if e["type"] == "partial_answer"]


def test_live_pieces_come_before_the_checked_final_and_together_make_the_answer(tmp_path):
    model = StreamingModel()
    w = World(tmp_path, [grant("documents")], model=model)
    model.world = w
    record = w.run_new(request())
    events = w.service.events_after(record["task_id"], 0)
    kinds = [e["type"] for e in events]
    assert kinds.index("partial_answer") < kinds.index("final")
    assert "".join(_pieces(model.live)) == "".join(TOKENS)  # what the client saw while the model was answering
    assert "".join(_pieces(events)) == ""  # and the finished task keeps none of it
    assert [e["seq"] for e in events] == sorted({e["seq"] for e in events})  # one increasing sequence
    assert all(e["task_id"] == record["task_id"] for e in events if e["type"] == "partial_answer")
    assert record["state"] == "completed" and "error" not in kinds


def test_a_failed_check_is_published_as_unverified_with_no_refusal_or_note(tmp_path):
    w = World(tmp_path, [grant("documents")], model=StreamingModel())
    w.model.mode = "bad_quote"  # the citation check fails
    record = w.run_new(request())
    events = w.service.events_after(record["task_id"], 0)
    kinds = [e["type"] for e in events]
    assert "final" in kinds and "error" not in kinds
    assert record["state"] == "partially_completed"
    assert all(e["answer"]["verification"]["status"] == "failed" for e in events if e["type"] == "final")


def test_live_pieces_are_blanked_once_the_task_has_finished(tmp_path):
    w = World(tmp_path, [grant("documents")], model=StreamingModel())
    record = w.run_new(request())
    assert _pieces(w.store.events_after(record["task_id"], 0)) == [""] * len(TOKENS)  # the sequence stays, the text does not
    assert "".join(_pieces(w.service.events_after(record["task_id"], 0))) == ""


def test_the_first_attempt_only_streams(tmp_path):
    w = World(tmp_path, [grant("documents")], model=StreamingModel())
    record, _ = w.service.submit(request())
    assert w.store.streamed(record["task_id"]) is False
    w.store.append_partial(record["task_id"], "x")
    assert w.store.streamed(record["task_id"]) is True


class FakeEngine:
    """Emits a structured reply one token at a time, as an engine streams it."""

    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens

    def load(self, path: str) -> None:
        pass

    def unload(self) -> None:
        pass

    def stream(self, prompt: str, max_tokens: int) -> Iterator[str]:
        yield from self.tokens


def test_the_runtime_hands_each_new_piece_of_the_answer_to_the_sink_as_it_is_produced():
    raw = ['{"answer": "Hello ', "there", ' \\"friend\\"', '", "citations": []}']
    runtime = MlxRuntime(FakeEngine(raw))
    runtime._loaded.add("m")
    context = ModelContext("hi", (), False, "permit", _CONTEXT_MINT)
    seen: list[str] = []
    with partial_answers(seen.append):
        answer = runtime.complete("m", context, 10_000, lambda: False)
    assert "".join(seen) == 'Hello there "friend"' and answer.text == 'Hello there "friend"'
    assert len(seen) >= 3  # pieces arrive as the tokens do, not all at the end


def test_partial_answer_stream_shows_only_the_written_answer_text():
    stream = AnswerTextStream()
    assert "".join(stream.feed(c) for c in ['{"answer": "a\\n', '"']) == "a\n"
    assert "".join(AnswerTextStream().feed(c) for c in ['{"citations": []', "}"]) == ""
    broken = AnswerTextStream()
    assert "".join(broken.feed(c) for c in ['{"answer": "a\\', "u00"]) == "a"
    assert AnswerTextStream().feed("plain reply") == "plain reply"


def test_a_reasoning_block_that_never_closed_is_not_an_answer():
    from atlas_core.mlx_runtime import _without_thinking

    assert _without_thinking("<|channel>thought\nThinking Process: 1.") == ""
    assert _without_thinking("<|channel>thought\nx<channel|>The total is 4.") == "The total is 4."
