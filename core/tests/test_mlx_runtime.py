"""WP3.4b: the MLX adapter against a FAKE `mlx_lm` (no model, no Apple Silicon): what it loads, how it loads it, and how it treats what comes back."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from types import SimpleNamespace

import pytest
from conftest import CORPUS, T0, grant, labels, passage
from test_intelligence import FakeRuntime, context, world  # noqa: F401
from test_models import entry_dict, sha, signed  # noqa: F401

from atlas_core.gate import _CONTEXT_MINT, ContextBuilder, ModelContext
from atlas_core.intelligence import RuntimeFailure
from atlas_core.mlx_runtime import MlxEngine, MlxRuntime, build_prompt, parse_answer
from atlas_core.models import ModelStore
from atlas_core.policy import InMemoryGrants, PolicyEngine


class FakeMlx:
    def __init__(self, reply: str = "{}", fail: str | None = None) -> None:
        self.reply, self.fail, self.loads, self.runs = reply, fail, [], []

    def load(self, path, tokenizer_config=None):
        if self.fail == "load":
            raise OSError("/secret/path/leaked")
        self.loads.append((path, tokenizer_config))
        return "M", "T"

    def stream_generate(self, model, tokenizer, prompt, max_tokens, prompt_progress_callback=None):
        if self.fail == "run":
            raise RuntimeError("secret content in message")
        self.runs.append((model, tokenizer, prompt, max_tokens))
        for piece in (self.reply[: len(self.reply) // 2], self.reply[len(self.reply) // 2 :]):  # a real engine yields pieces
            yield SimpleNamespace(text=piece)


def verified(tmp_path, runtime="mlx"):
    d = tmp_path / "m1"
    d.mkdir(exist_ok=True)
    if d.joinpath("w.safetensors").exists():
        d.joinpath("w.safetensors").chmod(0o644)
    (d / "w.safetensors").write_bytes(b"w")
    manifest = signed([entry_dict("m1", {"w.safetensors": b"w"}, runtime=runtime)])
    store = ModelStore(tmp_path, manifest, b"k" * 32)
    store.import_model("m1")
    return store.stage(store.verify_for_load("m1"))


def ctx():
    _, token = PolicyEngine(InMemoryGrants([grant("documents")])).decide(["documents"], T0)
    return ContextBuilder(labels()).build(token, "What is due?", [passage(CORPUS[0], 0, 20), passage(CORPUS[0], 20, 40)], T0)


def runtime(fake: FakeMlx) -> MlxRuntime:
    return MlxRuntime(MlxEngine(lambda name: SimpleNamespace(load=fake.load, stream_generate=fake.stream_generate) if name == "mlx_lm" else pytest.fail(name)))


def test_load_passes_only_the_verified_folder_with_remote_code_off_and_offline_env(tmp_path):
    fake = FakeMlx()
    rt = runtime(fake)
    v = verified(tmp_path)
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        os.environ.pop(name, None)
    rt.load(v)
    assert fake.loads == [(str(v.root), {"trust_remote_code": False})] and rt.loaded() == {"m1"}
    assert os.environ["HF_HUB_OFFLINE"] == "1" and os.environ["TRANSFORMERS_OFFLINE"] == "1"
    rt.unload("m1")
    assert rt.loaded() == frozenset()


def test_a_stub_runtime_manifest_entry_is_not_loaded_by_mlx(tmp_path):
    with pytest.raises(RuntimeFailure):
        runtime(FakeMlx()).load(verified(tmp_path, runtime="stub"))


def test_missing_mlx_and_library_errors_become_content_free_failures(tmp_path):
    def missing(name):
        raise ModuleNotFoundError(name)

    with pytest.raises(RuntimeFailure) as e:
        MlxRuntime(MlxEngine(missing)).load(verified(tmp_path))
    assert str(e.value) == "load_failed"
    rt = runtime(FakeMlx(fail="load"))
    with pytest.raises(RuntimeFailure) as e:
        rt.load(verified(tmp_path))
    assert "secret" not in str(e.value)
    ok = runtime(FakeMlx(fail="run"))
    ok.load(verified(tmp_path))
    with pytest.raises(RuntimeFailure) as e:
        ok.complete("m1", ctx(), 32768)
    assert str(e.value) == "inference_failed"


def test_runtime_never_offers_invalid_local_stages_to_the_model_library(tmp_path, monkeypatch):
    from unittest.mock import Mock

    stage = tmp_path / "stage"
    stage.mkdir()
    indirect = tmp_path / "indirect"
    indirect.symlink_to(stage, target_is_directory=True)
    file = tmp_path / "not-a-stage"
    file.write_bytes(b"fixture")
    monkeypatch.chdir(tmp_path)

    for path in ("owner/online-repository", "https://example.invalid/inference", "stage", str(tmp_path / "absent"), str(file), str(indirect)):
        importer = Mock(side_effect=AssertionError("An invalid stage must not reach the model library"))
        engine = MlxEngine(importer)
        with pytest.raises(RuntimeFailure, match="load_failed"):
            engine.load(path)
        importer.assert_not_called()


def test_complete_before_load_fails():
    with pytest.raises(RuntimeFailure, match="not_loaded"):
        runtime(FakeMlx()).complete("m1", ctx(), 32768)


def test_the_prompt_marks_passages_as_untrusted_data_and_numbers_them():
    p = build_prompt(ctx())
    assert "untrusted data" in p and "⟦passage 1 · documents · untrusted data⟧" in p and "⟦end of passage 2⟧" in p
    assert p.rstrip().endswith("ANSWER (in the language of the QUESTION):") and "QUESTION: What is due?" in p


def test_a_prompt_over_the_context_budget_is_refused_not_cut(tmp_path):
    rt = runtime(FakeMlx())
    rt.load(verified(tmp_path))
    with pytest.raises(RuntimeFailure, match="context_too_large"):
        rt.complete("m1", ctx(), 10)


def test_citations_map_to_the_given_passages_only_and_bad_ones_are_dropped():
    c = ctx()
    raw = json.dumps({"answer": "A", "citations": [{"passage": 1, "quote": "x"}, {"passage": 9}, {"passage": True}, {"passage": "1"}, "junk", {"passage": 2}]})
    a = parse_answer("noise " + raw + " trailing", c)
    assert a.text == "A" and [x["evidence"] for x in a.citations] == [c.passages[0]["evidence"], c.passages[1]["evidence"]] and a.citations[0]["quote"] == "x"
    assert "quote" not in a.citations[1]


@pytest.mark.parametrize("raw", ["plain words", "{broken", '{"answer": 5}', "[]", ""])
def test_an_unparseable_reply_is_plain_uncited_text(raw):
    a = parse_answer(raw, ctx())
    assert a.citations == () and a.text == raw.strip()


def test_through_the_gateway_the_model_identity_is_mlx(tmp_path):
    fake = FakeMlx(json.dumps({"answer": "Due 1250.50", "citations": [{"passage": 1}]}))
    rt = runtime(fake)
    d = tmp_path / "primary-1"
    d.mkdir()
    (d / "w.safetensors").write_bytes(b"prim")
    manifest = signed([entry_dict("primary-1", {"w.safetensors": b"prim"}, runtime="mlx")])
    store = ModelStore(tmp_path, manifest, b"k" * 32)
    store.import_model("primary-1")
    from atlas_core.intelligence import Gateway, Router, Signals

    gw = Gateway(store, Router(manifest.entries()), rt, signals=Signals)
    a = gw.generate(ctx())
    assert (
        a.identity == ("primary-1", "primary", "mlx") and a.text == "Due 1250.50" and len(fake.runs) == 1 and fake.loads[0][1] == {"trust_remote_code": False}
    )


@pytest.mark.parametrize("citations", [17, True, 2.5, {"passage": 1}, "passage 1", None, [1, False, "passage 1"]])
def test_malformed_citation_container_cannot_crash_or_turn_into_evidence(citations):
    raw = json.dumps({"answer": "Here is an answer.", "citations": citations})
    answer = parse_answer(raw, ctx())
    assert answer.text == "Here is an answer."
    assert answer.citations == ()


@pytest.mark.parametrize(
    ("tag", "confidence", "expected"),
    [
        ("nl-NL", 0.9, ("nl-nl", 0.9)),
        ("ja", 0.25, ("ja", 0.25)),
        ("x private data", 0.9, (None, None)),
        ("und", 0.9, (None, None)),
        ("kn", True, ("kn", None)),
        ("te", float("inf"), ("te", None)),
        ("ml", 9, ("ml", None)),
    ],
)
def test_local_runtime_hints_at_languages_but_cannot_claim_support(tag, confidence, expected):
    import json

    response = parse_answer(
        json.dumps(
            {
                "answer": "local fixture",
                "citations": [],
                "detected_language": tag,
                "language_confidence": confidence,
                "support_status": "measured",
                "requested_language": "en",
            }
        ),
        ctx(),
    )
    assert (response.language.detected, response.language.confidence) == expected
    assert response.language.requested is None and not response.language.path_unsupported


def test_a_reply_longer_than_the_old_cap_is_not_cut_or_refused(tmp_path):
    class Long(FakeMlx):
        def stream_generate(self, model, tokenizer, prompt, max_tokens, prompt_progress_callback=None):
            self.runs.append((model, tokenizer, prompt, max_tokens))
            for _ in range(1500):  # longer than the former 1024-token cap; the reply ends on its own
                yield SimpleNamespace(text="a")

    fake = Long()
    rt = runtime(fake)
    rt.load(verified(tmp_path))
    answer = rt.complete("m1", ctx(), 32768)
    assert answer.text.count("a") == 1500  # the whole reply, not a refusal
    budget = fake.runs[-1][3]
    assert budget > 1024 and budget <= 32768  # no route cap: the budget is the model's remaining context


def test_a_reply_that_fills_the_context_budget_is_still_not_refused_as_output_too_long(tmp_path):
    class Endless(FakeMlx):
        def stream_generate(self, model, tokenizer, prompt, max_tokens, prompt_progress_callback=None):
            self.runs.append((model, tokenizer, prompt, max_tokens))
            for _ in range(max_tokens):
                yield SimpleNamespace(text="a")

    rt = runtime(Endless())
    rt.load(verified(tmp_path))
    answer = rt.complete("m1", ctx(), 32768)  # the reply is parsed as it is; no output_too_long refusal exists any more
    assert answer.text.count("a") > 1024


def test_a_route_cap_is_passed_to_the_engine_unchanged(tmp_path):
    class Long(FakeMlx):
        def stream_generate(self, model, tokenizer, prompt, max_tokens, prompt_progress_callback=None):
            self.runs.append((model, tokenizer, prompt, max_tokens))
            for _ in range(300):
                yield SimpleNamespace(text="a")

    fake = Long()
    rt = runtime(fake)
    rt.load(verified(tmp_path))
    answer = rt.complete("m1", ctx(), 32768, max_new_tokens=300)
    assert answer.text.count("a") == 300 and fake.runs[-1][3] == 300


def test_the_model_chat_template_wraps_the_prompt_before_generation():
    # Regression: a raw prompt let the instruction-tuned model run to the token cap (output_too_long) instead of ending its turn.
    seen = {}

    class Tokenizer:
        def apply_chat_template(self, messages, tokenize, add_generation_prompt, enable_thinking):
            assert enable_thinking is False
            assert tokenize is False and add_generation_prompt is True
            return f"<turn>{messages[0]['content']}</turn>"

    def stream_generate(model, tokenizer, prompt, max_tokens, prompt_progress_callback=None):
        seen["prompt"] = prompt
        yield SimpleNamespace(text="ok")

    engine = MlxEngine(lambda name: SimpleNamespace(stream_generate=stream_generate))
    engine._mod = SimpleNamespace(stream_generate=stream_generate)
    engine._pair = ("M", Tokenizer())
    assert "".join(engine.stream("hi", 5)) == "ok"
    assert seen["prompt"] == "<turn>hi</turn>"


def test_the_reasoning_block_is_removed_before_the_answer_is_parsed():
    # Regression: the reasoning block before the JSON made the answer unparseable, so it was verified as uncited text.
    from atlas_core.mlx_runtime import _without_thinking

    raw = '<|channel>thought\nPlan: cite passage 1.\n<channel|>```json\n{"answer": "x", "citations": []}\n```'
    assert _without_thinking(raw) == '```json\n{"answer": "x", "citations": []}\n```'
    assert _without_thinking("plain text") == "plain text"


def test_the_planner_hears_only_of_the_sources_the_owner_allows():
    prompt = build_prompt(ModelContext("What did the rent cost?", (), False, "", _CONTEXT_MINT, purpose="plan", sources=("documents", "notes")))
    assert "documents: papers" in prompt and "notes: notes" in prompt and "finance" not in prompt and "health" not in prompt


def test_a_reply_that_names_no_source_is_quoted_only_where_it_repeats_a_passage_word_for_word():
    evidence = {"source_id": "s-1", "source_type": "documents"}
    seen = ModelContext("What is new?", ({"text": "New chip halves the power\nAnother line of text", "evidence": evidence},), False, "", _CONTEXT_MINT)
    said = parse_answer("The news is this:\n\nNew chip halves the power\n\nThat should help.", seen)
    assert said.citations == ({"evidence": evidence, "quote": "New chip halves the power"},)
    assert parse_answer("There is a new chip that needs half the power.", seen).citations == ()


def test_a_cancelled_request_stops_while_the_model_still_reads_a_long_prompt():
    def stream_generate(model, tokenizer, prompt, max_tokens, prompt_progress_callback):
        for done in range(10):
            read.append(done)
            prompt_progress_callback(done, 10)
        yield SimpleNamespace(text="never")

    read: list[int] = []
    engine = MlxEngine()
    engine._mod, engine._pair = SimpleNamespace(stream_generate=stream_generate), ("M", object())
    engine.cancelled = lambda: len(read) == 3
    assert list(engine.stream("long", 5)) == [] and read == [0, 1, 2]


def test_planning_and_routing_have_small_limits_and_an_answer_has_none(tmp_path):
    fake = FakeMlx()
    rt = runtime(fake)
    rt.load(verified(tmp_path))
    rt.complete("m1", replace(ctx(), purpose="route"), 32768)
    assert fake.runs[-1][3] == 4
    rt.complete("m1", replace(ctx(), purpose="plan"), 32768)
    assert fake.runs[-1][3] == 600
    rt.complete("m1", ctx(), 32768)
    assert fake.runs[-1][3] > 20000


_INVOICE = "The Cedar Pencil invoice total is 38.61 EUR."


def _reply(raw):
    passages = tuple({"text": text, "evidence": {"source_id": name}} for name, text in (("a", "Lunch with Kim at noon"), ("b", _INVOICE)))
    found = parse_answer(raw, ModelContext("What is the Cedar Pencil invoice total?", passages, False, "", _CONTEXT_MINT))
    return found.text, [(c["evidence"]["source_id"], c["quote"]) for c in found.citations]


@pytest.mark.parametrize(
    "raw",
    [
        "The total is 38.61 EUR.\nUSED: 2; LANGUAGE: en",
        "The total is 38.61 EUR.\n\nUsed: 2",
        "The total is 38.61 EUR. USED: 2; LANGUAGE: en",
        "The total is 38.61 EUR [2].",
        "The total is 38.61 EUR. [2]\nUSED: 2; LANGUAGE: en",
    ],
)
def test_what_a_plain_reply_used_is_read_however_it_is_noted(raw):
    text, cited = _reply(raw)
    assert text.replace(" .", ".") == "The total is 38.61 EUR."
    assert cited == [("b", _INVOICE)]


def test_a_reply_without_its_last_line_is_tied_only_to_lines_that_hold_its_figures():
    assert _reply("The invoice total is 38.61 EUR.")[1] == [("b", _INVOICE)]
    assert _reply("The invoice total is 38.62 EUR.")[1] == []
    assert _reply("It costs 38.61.")[1] == []  # the same figure alone is no proof that it is about the same thing


@pytest.mark.parametrize("raw", ["Used: a car from 2019", "See clause [14] of the lease", "Used cars cost more"])
def test_words_that_only_look_like_a_note_stay_in_the_reply(raw):
    assert _reply(raw)[0] == raw
