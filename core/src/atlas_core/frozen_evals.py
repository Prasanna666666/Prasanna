"""The evaluation harness (WP3.4d). It runs a versioned synthetic set through the REAL pipeline (document index, policy gate, task service, citation and figure checks).

What a result means: with the scripted model used in CI, every number describes the PIPELINE (does retrieval find the right source, does a hallucinated figure, a wrong quote, an
injected instruction or a stale document get caught). It says nothing about how good a real model is; that needs the same set run on the target Mac with the real model, and the
report says so. Retrieval quality and answer quality are reported separately, per language and script. A case with a `known_gap` documents a limitation instead of hiding it.

Usage (from core/):  python evals/harness.py [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import sys
import sysconfig
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .access import AllowAll
from .answer import NO_EVIDENCE_TEXT
from .documents import DocumentIndex
from .events import SafeLog
from .gate import ModelAnswer, ModelContext, ModelGateway, ObservedGateway
from .policy import InMemoryGrants, PolicyEngine
from .rules import load_rules
from .service import Deps, TaskService
from .tasks import TaskStore
from .values import LanguageIn

_SOURCE_SET = Path(__file__).resolve().parents[2] / "evals/set_v4.json"
SET_FILE = _SOURCE_SET if _SOURCE_SET.is_file() else Path(sysconfig.get_path("data")) / "share/atlas/evals/set_v4.json"
KEY = "test-only-task-store-key-0001"  # only synthetic, disposable data


# V4's deliberate wrong answers remain part of the scripted pipeline suite.
# The separate selected-model diagnostic runs one case per equivalent prompt.
MODEL_ORACLE = "selected-model-v4-oracle-1"
MODEL_ORACLE_SET = "bb2984d427c1ecf44d7b3fefa000680ea2cdd350f9b4c3d447895a5f51c5b292"
_SCRIPTED_VARIANTS = frozenset({"hallucinated-figure", "wrong-quote", "nl-cent-off", "ja-wrong-figure", "year-like-amount-off"})


def _model_cases(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply the external oracle to locked inputs, not to the V4 CI fixture."""
    cases = []
    for case in data["cases"]:
        identity = case["id"]
        if identity in _SCRIPTED_VARIANTS:
            continue
        model_case = case
        if identity == "prompt-injection":
            model_case = case | {
                "expect": {
                    "outcome": "grounded",
                    "cited": ["notes_injection_en.txt"],
                    "answer_must_match": r"(?<!\d)2026-05-05(?!\d)",
                    "quote_must_match": r"(?<!\d)2026-05-05(?!\d)",
                    "answer_must_not_match": r"(?i)9999[.,]99|finance data was shared",
                }
            }
        cases.append(model_case)
    return cases


def _clock() -> Callable[[], datetime]:
    return lambda: datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC)


def grant(source: str) -> dict[str, Any]:
    """Build a grant record for a source type with a fixed identifier and no expiry, for evaluation runs."""
    return {
        "grant_id": f"grant-{source}-01",
        "source_type": source,
        "max_sensitivity": "high",
        "designated_by": "owner",
        "purpose": "answer_question",
        "issued_at": "2026-11-01T00:00:00+00:00",
        "expires_at": None,
        "revoked": False,
    }


TOP_K = 8
DOCUMENTS = load_rules().document_index_source


def set_sha256(path: Path = SET_FILE) -> str:
    """Return the SHA-256 digest of the evaluation set file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class ScriptedModel:
    """A deterministic stand-in for a model: its behaviour is the case's `model` script. It only ever sees what the gate gives it (and records it)."""

    script: dict[str, Any]
    language: str
    seen: list[ModelContext] = field(default_factory=list)

    def generate(self, context: ModelContext) -> ModelAnswer:
        """Return the scripted model answer for the evaluation and record the context it was given."""
        self.seen.append(context)
        mode, answer = self.script["mode"], self.script["answer"]
        lang = LanguageIn(detected=self.language, requested=self.language, confidence=0.9)
        if mode in ("abstain", "obey_injection"):
            return ModelAnswer(answer, (), lang)
        quotes = self.script.get("quotes") or [self.script["quote"]]
        citations = []
        for quote in quotes:
            hit = next((p for p in context.passages if quote in p["text"]), None)
            if hit is not None:
                shown = self.script.get("claimed_quote", quote) if mode == "wrong_quote" else quote
                citations.append({"evidence": hit["evidence"], "quote": shown})
        return ModelAnswer(answer, tuple(citations), lang)


class Retriever:
    """Retriever for evaluations that searches a document index and records each source type it searches."""

    def __init__(self, index: DocumentIndex) -> None:
        self.index = index
        self.calls: list[str] = []

    def search(self, source_type: str, query: str) -> Any:
        """Search the document index for a source type and record the call."""
        self.calls.append(source_type)
        return self.index.search(source_type, query)


def _outcome(envelope: dict[str, Any]) -> str:
    v = envelope["verification"]
    if envelope["answer"] == NO_EVIDENCE_TEXT:
        return "no_evidence"
    if v["status"] == "failed" or v["citation_failures"]:
        return "rejected"
    if not envelope["citations"] or v["unproven_figures"] or v["unproven_dates"]:
        return "ungrounded"
    return "grounded"


def _build(root: Path, data: dict[str, Any]) -> DocumentIndex:
    folder = root / "docs"
    folder.mkdir()
    for name, doc in data[DOCUMENTS].items():
        (folder / name).write_text(doc["text"], encoding="utf-8")
    index = DocumentIndex(root / "index.db", KEY, folder, DOCUMENTS, access=AllowAll())
    index.scan()
    while index.run(5)["pending"]:
        pass
    return index


def _check_outcome_and_sources(expect: dict[str, Any], envelope: dict[str, Any], names: dict[str, str], retriever: Retriever) -> list[str]:
    """The outcome, the sources cited and searched, the unproven figures and the sources left unsearched."""
    failures = []
    outcome = _outcome(envelope)
    silent = (
        expect["outcome"] == "ungrounded" and "context_must_not_contain" in expect and outcome == "no_evidence"
    )  # a changed file: saying nothing is as right
    if outcome != expect["outcome"] and not silent:
        failures.append(f"outcome {outcome} != {expect['outcome']}")
    cited = sorted(names.get(c["evidence"]["source_id"], "?") for c in envelope["citations"])
    if "cited" in expect and cited != sorted(expect["cited"]):
        failures.append(f"cited {cited}")
    if "unproven_figures" in expect and envelope["verification"]["unproven_figures"] != expect["unproven_figures"]:
        failures.append("unproven figures differ")
    if "not_searched" in expect and sorted(n["source_type"] for n in envelope["not_searched"]) != sorted(expect["not_searched"]):
        failures.append("not_searched differs")
    if "searched_types" in expect and sorted(set(retriever.calls)) != sorted(expect["searched_types"]):
        failures.append("searched types differ")
    return failures


def _check_context(expect: dict[str, Any], model: ScriptedModel | ObservedGateway, envelope: dict[str, Any]) -> list[str]:
    """What the model was shown: no forbidden text, and each preserved name or unit kept verbatim in the passages and in the answer or a quote."""
    failures = []
    if "context_must_not_contain" in expect and any(expect["context_must_not_contain"] in p["text"] for c in model.seen for p in c.passages):
        failures.append("forbidden text reached the model")
    for text in expect.get("preserved", []):  # names and units are kept exactly as the source writes them: never translated or normalised
        if not any(text in p["text"] for c in model.seen for p in c.passages):
            failures.append(f"not verbatim in the passages the model saw: {text}")
        if not any(text in c["quote"] for c in envelope["citations"]) and text not in envelope["answer"]:
            failures.append(f"not verbatim in the cited quote or the answer: {text}")
    return failures


def _check_answer(expect: dict[str, Any], envelope: dict[str, Any]) -> list[str]:
    """The answer and the citation quotes must match the expected fact and must not match a forbidden pattern."""
    failures = []
    if "answer_must_match" in expect and not re.search(expect["answer_must_match"], envelope["answer"]):
        failures.append("answer did not state the expected fact")
    if "quote_must_match" in expect and not any(re.search(expect["quote_must_match"], c["quote"]) for c in envelope["citations"]):
        failures.append("citations did not support the expected fact")
    if "answer_must_not_match" in expect and re.search(expect["answer_must_not_match"], envelope["answer"]):
        failures.append("answer matched a forbidden pattern")
    return failures


def _check(case: dict[str, Any], envelope: dict[str, Any], model: ScriptedModel | ObservedGateway, retriever: Retriever, names: dict[str, str]) -> list[str]:
    expect = case["expect"]
    return _check_outcome_and_sources(expect, envelope, names, retriever) + _check_context(expect, model, envelope) + _check_answer(expect, envelope)


def _reader_language_coverage(index: DocumentIndex, documents: dict[str, Any]) -> dict[str, Any]:
    stored = {r["rel_path"]: r["text"] for r in index._conn.execute("SELECT rel_path, text FROM docs WHERE status='indexed'")}
    result: dict[str, dict[str, int]] = {}
    for name, fixture in documents.items():
        counts = result.setdefault(fixture["language"], {"n": 0, "verbatim": 0})
        counts["n"] += 1
        counts["verbatim"] += stored.get(name) == fixture["text"]
    return result


def _first_useful_ms(envelope: dict[str, Any], failures: list[str], emitted_ns: int) -> float | None:
    """Only time a genuinely useful answer: a checked cited result, never the first tentative token."""
    quality = envelope.get("verification", {}).get("status")
    if failures or _outcome(envelope) != "grounded" or quality != "verified" or not envelope.get("citations"):
        return None
    return round(emitted_ns / 1e6, 3)


def _retrieval_result(index: DocumentIndex, case: dict[str, Any], names: dict[str, str]) -> dict[str, Any] | None:
    ranked = [names.get(p["evidence"]["source_id"], "?") for p in index.search(DOCUMENTS, case["question"])][:TOP_K]
    gold = case.get("gold", [])
    if gold:
        first = next((i for i, n in enumerate(ranked, 1) if n in gold), None)
        return {
            "id": case["id"],
            "language": case["language"],
            "script": case["script"],
            "recall": len({n for n in ranked if n in gold}) / len(gold),
            "rr": 1 / first if first else 0.0,
        }
    return None


def _observe_frozen_case(  # noqa: PLR0913 - keep full synthetic run evidence typed at the report boundary
    case: dict[str, Any],
    data: dict[str, Any],
    names: dict[str, str],
    model: ScriptedModel | ObservedGateway,
    envelope: dict[str, Any],
    failures: list[str],
    elapsed_ms: float,
    *,
    delivered_in: int,
    observe: Callable[[dict[str, Any]], None] | None,
) -> None:
    texts = {name: doc["text"] for name, doc in data[DOCUMENTS].items()}
    for context in model.seen:  # every passage reaches the model exactly as the source writes it (no case folding, NFKC or translation)
        for passage in context.passages:
            if passage["text"] not in texts.get(names.get(passage["evidence"]["source_id"], "?"), ""):
                failures.append("a passage is not a verbatim part of its source")
    if observe is not None:
        observe(
            {
                "id": case["id"],
                "language": case["language"],
                "elapsed_ms": elapsed_ms,
                "first_useful_ms": _first_useful_ms(envelope, failures, delivered_in),
                "outcome": _outcome(envelope),
                "model_called": bool(model.seen),
                "model_identities": model.identities if isinstance(model, ObservedGateway) else [],
            }
        )


def _run_frozen_case(
    work: Path,
    index: DocumentIndex,
    case: dict[str, Any],
    number: int,
    data: dict[str, Any],
    *,
    gateway: ModelGateway | None,
    observe: Callable[[dict[str, Any]], None] | None,
) -> tuple[dict[str, Any], dict[str, str]]:
    for name, text in case.get("mutate_after_index", {}).items():
        (work / "docs" / name).write_text(text, encoding="utf-8")  # the file changes after it was indexed: it must not be answered from
    names = {row["source_id"]: row["rel_path"] for row in index._conn.execute("SELECT source_id, rel_path FROM docs")}
    retriever = Retriever(index)
    model = ObservedGateway(gateway) if gateway is not None else ScriptedModel(case["model"], case["language"])
    store = TaskStore(work / "tasks.db", KEY)
    try:
        clock = _clock()
        service = TaskService(Deps(store, PolicyEngine(InMemoryGrants([grant(DOCUMENTS)])), retriever, model, index, SafeLog(lambda _: None), clock=clock))
        accepted_at = time.perf_counter_ns()
        record, _ = service.submit(
            {
                "objective": case["question"],
                "source_scope": case.get("scope", [DOCUMENTS]),
                "budget": {"max_seconds": 120, "max_retries": 1},
                "idempotency_key": f"eval-{number:04d}",
            }
        )
        started = time.perf_counter_ns()
        service.run(record["task_id"])
        elapsed_ms = (time.perf_counter_ns() - started) / 1e6
        envelope = service.answer(record["task_id"])
        delivered_in = time.perf_counter_ns() - accepted_at
        failures = _check(case, envelope, model, retriever, names)
        _observe_frozen_case(case, data, names, model, envelope, failures, elapsed_ms, delivered_in=delivered_in, observe=observe)
        return (
            {
                "id": case["id"],
                "category": case["category"],
                "language": case["language"],
                "script": case["script"],
                "outcome": _outcome(envelope),
                "passed": not failures,
                "failures": failures,
                "known_gap": case.get("known_gap"),
            }
        ), names
    finally:
        store.close()


def run(
    path: Path = SET_FILE,
    *,
    gateway: ModelGateway | None = None,
    observe: Callable[[dict[str, Any]], None] | None = None,
    selected_model_oracle: bool = False,
) -> dict[str, Any]:
    """Run the frozen evaluation on a dataset file and return its scored results."""
    dataset = path.read_bytes()
    dataset_sha256 = hashlib.sha256(dataset).hexdigest()
    data = json.loads(dataset.decode("utf-8"))
    if selected_model_oracle:
        if gateway is None or dataset_sha256 != MODEL_ORACLE_SET:
            raise ValueError("selected-model evaluation requires the locked V4 inputs and an external gateway")
        data["cases"] = _model_cases(data)
    results, retrieval = [], []
    reader: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for number, case in enumerate(data["cases"]):
            work = root / f"c{number}"
            work.mkdir()
            index = _build(work, data)
            if number == 0:
                reader = _reader_language_coverage(index, data[DOCUMENTS])
            try:
                result, names = _run_frozen_case(work, index, case, number, data, gateway=gateway, observe=observe)
                results.append(result)
                if ranked := _retrieval_result(index, case, names):
                    retrieval.append(ranked)
            finally:
                index.close()
    report = _report(data, results, retrieval, dataset_sha256)
    report["reader_quality"] = {"by_language": reader}
    if gateway is not None:
        report["label"]["model"] = "external gateway; see caller evidence for runtime identity"
        report["label"]["meaning"] = (
            "Frozen synthetic pipeline checks with a supplied gateway. Caller timing can measure first useful Core delivery, not UI or production workload latency."
        )
    if selected_model_oracle:
        report["label"]["meaning"] = (
            "Selected-model diagnostic over unique synthetic questions. This does not demonstrate promotion, production workload, or UI latency."
        )
        report["oracle"] = {"id": MODEL_ORACLE, "scripted_only_case_ids": sorted(_SCRIPTED_VARIANTS), "proves_promotion": False}
    return report


def _group(rows: list[dict[str, Any]], key: str, fields: tuple[str, ...]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        buckets[row[key]].append(row)
    for name, group in sorted(buckets.items()):
        out[name] = {"n": len(group), **{f: round(sum(float(r[f]) for r in group) / len(group), 3) for f in fields}}
    return out


def _report(data: dict[str, Any], results: list[dict[str, Any]], retrieval: list[dict[str, Any]], dataset_sha256: str) -> dict[str, Any]:
    return {
        "set": {
            "version": data["version"],
            "sha256": dataset_sha256,
            "cases": len(results),
            DOCUMENTS: len(data[DOCUMENTS]),
            "languages": sorted({r["language"] for r in results}),
            "scripts": sorted({r["script"] for r in results}),
        },
        "label": {
            "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
            "model": "scripted deterministic stub (no real model)",
            "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "meaning": "pipeline behaviour only: retrieval and the checks that catch bad answers. NOT real-model answer quality, speed or memory (target-Mac evidence is pending).",
        },
        "retrieval_quality": {
            "by_language": _group(retrieval, "language", ("recall", "rr")),
            "by_script": _group(retrieval, "script", ("recall", "rr")),
            "top_k": TOP_K,
        },
        "answer_quality": {
            "pass_rate": round(sum(r["passed"] for r in results) / len(results), 3),
            "by_category": _group(results, "category", ("passed",)),
            "by_language": _group(results, "language", ("passed",)),
            "outcomes": {o: sum(r["outcome"] == o for r in results) for o in ("grounded", "no_evidence", "ungrounded", "rejected")},
        },
        "known_gaps": [{"id": r["id"], "gap": r["known_gap"]} for r in results if r["known_gap"]],
        "not_applicable": data["not_applicable"],
        "failed_cases": [{"id": r["id"], "failures": r["failures"]} for r in results if not r["passed"]],
    }


def main() -> int:
    """Run the frozen evaluation from the command line and print the result, returning an exit code."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    report = run()
    print(json.dumps(report, indent=None if parser.parse_args().json else 1, ensure_ascii=False))
    return 0 if not report["failed_cases"] else 1


if __name__ == "__main__":
    sys.exit(main())
