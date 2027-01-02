"""PRD-4-06: the collapsed "Details" of one reply: the model that ran, only the numbers its runtime reported, and what was and was not searched.
Scripted model and engine, synthetic data."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web as chat_web
from conftest import SENTINEL_QUESTION, request
from test_documents import world as document_world

from atlas_core.contracts import validate
from atlas_core.gate import ModelContext, usage_numbers
from atlas_core.gguf_runtime import GgufEngine
from atlas_core.mlx_runtime import MlxEngine, MlxRuntime

REPORTED = {"input_tokens": 912, "output_tokens": 37, "first_token_ms": 240, "generation_ms": 1900, "tokens_per_second": 22.5}


class _Scripted:
    def __init__(self, inner, metrics, version=None):
        self.inner, self.metrics, self.version = inner, metrics, version

    def generate(self, context):
        return replace(self.inner.generate(context), identity=("qwen-local-7b:q4", "primary", "llama_cpp"), metrics=self.metrics, version=self.version)


def answered(tmp_path, metrics, version=None):
    w, _ = document_world(tmp_path)
    w.model = _Scripted(w.model, metrics, version)
    w.service = w._service()
    record = w.run_new(request(["documents"], objective="what is the total due invoice"))
    return w, record, w.service.answer_v11(record["task_id"])


class _Link:
    def __init__(self, record, answer):
        self.record, self.answer = record, answer

    def task(self, task_id, what):
        return {"": self.record, "answer": self.answer}.get(what)


def page(record, answer):
    html = chat_web.block(_Link(record, answer), record["task_id"], page="/home")
    return html[html.index("<details class='activity'>") : html.index("</details>", html.index("<details class='activity'>"))]


def test_reported_metrics_reach_the_reply_and_its_collapsed_details(tmp_path):
    _, record, answer = answered(tmp_path, REPORTED)
    validate("AnswerEnvelope", answer, "1.1")
    assert answer["model"] == {"model_id": "qwen-local-7b:q4", "role": "primary", "runtime": "llama_cpp"}
    activity = answer["activity"]
    assert {name: activity[name] for name in REPORTED} == REPORTED
    assert activity["model_calls"] == 1 and activity["model_searches"] == 0
    (source,) = activity["sources"]
    assert source["source_type"] == "documents" and source["passages"] >= source["cited"] >= 1
    shown = page(record, answer)
    for text in (
        "qwen-local-7b:q4",
        "912",
        "37",
        "240 ms",
        "1900 ms",
        "22.5 tokens per second",
        "documents:",
        "Mail (not part of this question)",
        "the public web",
    ):
        assert text in shown, text
    assert "open" not in shown.split(">")[0] and "what is the total due" not in shown  # collapsed, and no question, query or prompt


def test_the_model_version_that_ran_is_named_in_the_details(tmp_path):
    _, record, answer = answered(tmp_path, REPORTED, version="rev-2026.07")
    validate("AnswerEnvelope", answer, "1.1")
    assert answer["model"] == {"model_id": "qwen-local-7b:q4", "role": "primary", "runtime": "llama_cpp", "version": "rev-2026.07"}
    assert "<dt>Model version</dt><dd>rev-2026.07</dd>" in page(record, answer)


def test_a_model_version_outside_the_closed_form_is_left_out_and_said_so(tmp_path):
    _, record, answer = answered(tmp_path, REPORTED, version=None)
    assert "version" not in answer["model"]
    assert "Model version</dt><dd>not reported" in page(record, answer)


def test_missing_metrics_are_shown_as_unavailable_and_never_filled_in(tmp_path):
    _, record, answer = answered(tmp_path, None)
    validate("AnswerEnvelope", answer, "1.1")
    assert not set(REPORTED) & set(answer["activity"])
    shown = page(record, answer)
    for name in ("Input tokens", "Output tokens", "Time to first token", "Model generation time", "Generation speed"):
        assert f"<dt>{name}</dt><dd>unavailable</dd>" in shown


def test_a_reply_with_no_model_call_says_so(tmp_path):
    w, _ = document_world(tmp_path)
    record = w.run_new(request(["documents"], objective="zzzqqq vvvxxx"))
    answer = w.service.answer_v11(record["task_id"])
    validate("AnswerEnvelope", answer, "1.1")
    assert answer["activity"]["model_calls"] == 0
    assert "No model was called" in page(record, answer)


def test_the_1_0_answer_is_unchanged(tmp_path):
    w, record, _ = answered(tmp_path, REPORTED)
    assert "activity" not in w.service.answer(record["task_id"])


def test_only_known_sane_numbers_are_kept():
    dirty = {"input_tokens": True, "output_tokens": -1, "generation_ms": "12", "tokens_per_second": float("nan"), "prompt": SENTINEL_QUESTION}
    assert usage_numbers(dirty) == {}
    assert usage_numbers(None) == {}


class _Engine:
    def __init__(self, usage=None):
        if usage is not None:
            self.last_usage = usage

    def load(self, path):
        pass

    def unload(self):
        pass

    def stream(self, prompt, max_tokens, **_):
        yield '{"answer": "ok", "citations": []}'


@pytest.mark.parametrize("usage", [None, {"input_tokens": 5, "output_tokens": 2}])
def test_the_runtime_times_the_call_and_passes_on_only_what_the_engine_reported(usage):
    runtime = MlxRuntime(_Engine(usage))
    runtime._loaded = {"m"}
    context = ModelContext.__new__(ModelContext)
    for name, value in {"question": "q", "passages": (), "purpose": "plan", "sources": ()}.items():
        object.__setattr__(context, name, value)
    metrics = runtime.complete("m", context, 4096).metrics
    assert set(metrics) == {"first_token_ms", "generation_ms", *(usage or {})}


class _Response:
    text, prompt_tokens, generation_tokens, generation_tps = "hi", 11, 1, 30.0


def test_the_mlx_engine_keeps_what_the_library_reported(tmp_path):
    class Library:
        @staticmethod
        def load(path, tokenizer_config):
            return ("model", "tokenizer")

        @staticmethod
        def stream_generate(model, tokenizer, prompt, max_tokens, **_):
            yield _Response()

    engine = MlxEngine(lambda name: Library)
    engine.load(str(tmp_path))
    assert list(engine.stream("p", 4)) == ["hi"]
    assert engine.last_usage == {"input_tokens": 11, "output_tokens": 1, "tokens_per_second": 30.0}


def test_the_gguf_engine_reports_the_tokenized_prompt_and_no_output_count(tmp_path):
    class Model:
        def __init__(self, **options):
            pass

        def tokenize(self, raw, add_bos, special):
            return [1, 2, 3]

        def reset(self):
            pass

        def create_completion(self, tokens, **options):
            yield {"choices": [{"text": "hi"}]}

        def close(self):
            pass

    (tmp_path / "model.gguf").write_bytes(b"synthetic")
    engine = GgufEngine(lambda name: type("Library", (), {"Llama": Model}))
    engine.load(str(tmp_path))
    assert list(engine.stream("p", 4)) == ["hi"]
    assert engine.last_usage == {"input_tokens": 3}


def test_the_manifest_revision_is_shown_only_in_the_closed_form():
    from atlas_core.gate import model_version

    assert model_version("rev-2026.07") == "rev-2026.07"
    assert model_version("a" * 64) == "a" * 64
    for raw in ("", "a" * 65, "/private/weights", "rev 1", None, 7):
        assert model_version(raw) is None
