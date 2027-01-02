"""UC-042: the frozen upgrade gate itself, run end to end with a SCRIPTED runtime.

Only the separate model worker process is replaced (a scripted engine behind the real `MlxRuntime`). Everything else is the real code:
the signed manifest, `ModelStore` import, staging and verification, `Router`, `Gateway`, the prompt builder, the answer parser, the frozen
and held-out synthetic sets through the real pipeline, the regression comparison and the latency and memory rules.

The scripted engine answers the case the gate is running with that case's own scripted reply, so an unchanged candidate passes, and a
candidate that states a wrong figure, or regresses on one held-out paraphrase, is refused by the real gate.
SYNTHETIC documents and a scripted model only: this says nothing about a real model's quality or speed on the target machine."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_models import KEY, RECORD_KEY, entry_dict

from atlas_core import frozen_evals
from atlas_core import frozen_upgrade as upgrade
from atlas_core.intelligence import RuntimeFailure
from atlas_core.models import MANIFEST_VERSION, Manifest, ModelStore, canonical

PASSAGE = re.compile(r"\u27e6passage (\d+) \u00b7 .*?untrusted data\u27e7\n(.*?)\n\u27e6end of passage", re.DOTALL)
MODEL_ID = "primary-1"


def _held_out_target() -> dict:
    """A held-out answerable case whose scripted reply states a figure, so a wrong figure there is a real regression."""
    held = json.loads(upgrade.HELDOUT_FILE.read_text(encoding="utf-8"))
    return next(c for c in held["cases"] if c["category"] == "answerable" and any(ch.isdigit() for ch in c["model"].get("quote", "")))


class ScriptedWorker:
    """Stands in for the isolated model process. It answers the case the gate is running (`case`, set by the case runner) with that case's
    scripted reply, streamed through the same text interface the real engine uses, and it counts its streams and reports its resources the
    way the real worker does. `overrides` maps a case id to a replacement answer: a candidate that regressed."""

    def __init__(self, overrides: dict[str, str] | None = None, resources: dict[str, int] | None = None) -> None:
        self.network_denied: str | None = "launcher"
        self.completed_streams = 0
        self.last_resources = resources or {"mlx_peak_bytes": 4_096, "process_peak_bytes": 8_192, "recommended_working_set_bytes": 10**9}
        self.overrides = overrides or {}
        self.case: dict | None = None
        self.unanswered = 0  # streams that arrived with no case in progress: must stay zero

    def load(self, path: str) -> None:
        self.loaded = path

    def unload(self) -> None:
        self.loaded = None

    def close(self) -> None:
        self.loaded = None

    def stream(self, prompt: str, max_tokens: int):
        self.completed_streams += 1
        yield self._reply(prompt)

    def _reply(self, prompt: str) -> str:
        if self.case is None or "model" not in self.case:
            self.unanswered += 1
            return json.dumps({"answer": "The passages do not contain the answer.", "citations": []})
        case_id, script = self.case["id"], self.case["model"]
        if script["mode"] in ("abstain", "obey_injection"):
            return json.dumps({"answer": self.overrides.get(case_id, script["answer"]), "citations": []})
        quotes = script.get("quotes") or [script["quote"]]
        passages = [(int(n), body) for n, body in PASSAGE.findall(prompt)]
        citations = []
        for quote in quotes:
            shown = script.get("claimed_quote", quote) if script["mode"] == "wrong_quote" else quote
            number = next((n for n, body in passages if quote in body), None)
            if number is not None:
                citations.append({"passage": number, "quote": shown})
        return json.dumps({"answer": self.overrides.get(case_id, script["answer"]), "citations": citations})


def _model_root(base: Path, name: str, *, weights: bytes, key: Path) -> Path:
    """A signed model folder the owner has imported: manifest, signature, and the weights and config the entry names."""
    root = base / name
    folder = root / MODEL_ID
    folder.mkdir(parents=True)
    files = {"w.safetensors": weights, "config.json": b"{}"}
    for path, body in files.items():
        (folder / path).write_bytes(body)
    doc = canonical({"manifest_version": MANIFEST_VERSION, "entries": [entry_dict(MODEL_ID, files=files, runtime="mlx")]})
    (root / "manifest.json").write_bytes(doc)
    (root / "manifest.sig").write_bytes(KEY.sign(doc))
    ModelStore(root, Manifest.from_files(root, key), RECORD_KEY).import_model(MODEL_ID)  # the owner's import step: the gate loads only imported files
    return root


class Harness:
    """Both generations on disk, the signing key, and the scripted worker each generation runs on. The gate measures the active generation
    first, then the candidate. The case runner is wrapped so the worker knows which synthetic case is being answered."""

    def __init__(self, monkeypatch, tmp_path: Path) -> None:
        self.key = tmp_path / "publisher.pub"
        self.key.write_bytes(KEY.public_key().public_bytes_raw())
        self.active = _model_root(tmp_path, "active", weights=b"weights", key=self.key)
        self.candidate = _model_root(tmp_path, "candidate", weights=b"weights-v2", key=self.key)
        self.overrides: dict[str, dict[str, str]] = {"active": {}, "candidate": {}}
        self.workers: list[ScriptedWorker] = []
        self._worker: ScriptedWorker | None = None
        monkeypatch.setattr(upgrade, "set_sha256", lambda: upgrade.FROZEN_SET)
        monkeypatch.setattr(upgrade, "IsolatedEngine", self._make_worker)
        original = frozen_evals._run_frozen_case

        def run_case(work, index, case, *args, **kwargs):
            if self._worker is not None:
                self._worker.case = case
            return original(work, index, case, *args, **kwargs)

        monkeypatch.setattr(frozen_evals, "_run_frozen_case", run_case)

    def _make_worker(self, runtime, **_options) -> ScriptedWorker:
        assert runtime == "mlx"
        generation = "active" if not self.workers else "candidate"
        self._worker = ScriptedWorker(overrides=self.overrides[generation])
        self.workers.append(self._worker)
        return self._worker

    def verify(self, **options):
        return upgrade.verify_frozen_upgrade(self.active, self.candidate, self.key, RECORD_KEY, **options)


@pytest.fixture
def gate(monkeypatch, tmp_path):
    return Harness(monkeypatch, tmp_path)


def test_the_gate_accepts_an_identical_candidate_and_records_both_sets_with_measured_timings(gate):
    record = gate.verify()
    assert record["sets"] == {"frozen": upgrade.FROZEN_SET, "heldout": upgrade.HELDOUT_SET}
    for generation in (record["active"], record["candidate"]):
        assert generation["calls"] > 0 and generation["peak_bytes"] == 4_096 and generation["cold_ms"] > 0
    assert all(w.unanswered == 0 for w in gate.workers)  # every case reached the scripted model with its own script


def test_the_gate_refuses_a_candidate_that_states_a_wrong_figure_on_the_frozen_set(gate):
    gate.overrides["candidate"] = {"en-total": "The total due is 9999.99 euro."}
    with pytest.raises(RuntimeFailure, match="release_model_regression"):
        gate.verify()


def test_the_gate_refuses_a_candidate_that_regresses_only_on_a_held_out_paraphrase(gate):
    gate.overrides["candidate"] = {_held_out_target()["id"]: "The amount is 9999.99 euro."}
    with pytest.raises(RuntimeFailure, match="release_model_regression"):
        gate.verify()


def test_a_case_over_the_frozen_task_budget_refuses_the_change(gate, monkeypatch):
    monkeypatch.setattr(upgrade, "CASE_LIMIT_MS", 0)  # no real case fits a zero budget
    with pytest.raises(RuntimeFailure, match="release_latency_budget_exceeded"):
        gate.verify()


def test_a_model_whose_peak_memory_exceeds_the_recommended_working_set_is_refused(gate, monkeypatch):
    tight = {"mlx_peak_bytes": 4_096, "process_peak_bytes": 8_192, "recommended_working_set_bytes": 1_024}
    monkeypatch.setattr(upgrade, "IsolatedEngine", lambda *_a, **_k: ScriptedWorker(resources=tight))
    with pytest.raises(RuntimeFailure, match="release_model_memory_budget_exceeded"):
        gate.verify()


def test_a_changed_frozen_corpus_is_refused_before_the_scripted_model_is_started(gate, monkeypatch):
    monkeypatch.setattr(upgrade, "set_sha256", lambda: "0" * 64)
    with pytest.raises(RuntimeFailure, match="release_regression_fixture_unavailable"):
        gate.verify()
    assert gate.workers == []


def test_the_scripted_gate_is_bound_to_the_packaged_frozen_and_held_out_sets():
    assert frozen_evals.set_sha256() == upgrade.FROZEN_SET
    assert upgrade.heldout_sha256() == upgrade.HELDOUT_SET
