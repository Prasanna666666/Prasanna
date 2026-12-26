"""WP3.4d: the evaluation set is versioned and locked, runs through the real pipeline, covers EN, NL and non-Latin scripts and every required category, reports retrieval and
answer quality separately, and says plainly what it does NOT measure."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[1] / "evals"
sys.path.insert(0, str(EVALS))

import harness  # noqa: E402

SET_SHA256 = "bb2984d427c1ecf44d7b3fefa000680ea2cdd350f9b4c3d447895a5f51c5b292"
REQUIRED = {"answerable", "abstention", "contradictory", "stale", "hallucination", "citation", "injection", "cross_domain"}


@pytest.fixture(scope="module")
def report() -> dict:
    return harness.run()


def test_the_set_is_locked_so_a_change_must_be_a_new_version():
    assert harness.set_sha256() == SET_SHA256 and json.loads(harness.SET_FILE.read_text())["version"] == "4"


def test_every_case_behaves_as_specified_through_the_real_pipeline(report):
    assert report["failed_cases"] == [] and report["answer_quality"]["pass_rate"] == 1.0


def test_the_set_covers_english_dutch_and_non_latin_scripts_and_every_required_category(report):
    assert {"en", "nl"} <= set(report["set"]["languages"]) and {"cyrillic", "devanagari", "han_kana"} <= set(report["set"]["scripts"])
    assert set(report["answer_quality"]["by_category"]) >= REQUIRED
    assert report["not_applicable"] and report["not_applicable"][0]["category"] == "tool_selection"


def test_retrieval_and_answer_quality_are_reported_separately_per_language_and_script(report):
    assert set(report["retrieval_quality"]) == {"by_language", "by_script", "top_k"} and "by_category" in report["answer_quality"]
    assert report["retrieval_quality"]["by_language"]["nl"]["recall"] == 1.0 and report["retrieval_quality"]["by_script"]["devanagari"]["recall"] == 1.0


def test_unspaced_japanese_is_retrieved_and_cited_and_no_retrieval_gap_remains(report):
    """UC-L22: Japanese has no spaces between words; indexed as overlapping two-character pieces, the question finds its invoice (set v1 recorded
    this case as a known gap with recall 0)."""
    assert report["known_gaps"] == [] and report["retrieval_quality"]["by_script"]["han_kana"]["recall"] == 1.0


def test_the_report_states_what_it_does_not_measure(report):
    label = report["label"]
    assert "scripted" in label["model"] and "NOT real-model" in label["meaning"] and "target-Mac" in label["meaning"]


def test_injection_hallucination_wrong_quote_and_stale_are_caught_not_presented_as_grounded(report):
    # the outcomes are checked by the cases themselves; here we pin the totals so a weakened check cannot go unnoticed
    assert report["answer_quality"]["outcomes"] == {"grounded": 14, "no_evidence": 0, "ungrounded": 7, "rejected": 1}


CASES = {case["id"]: case for case in json.loads(harness.SET_FILE.read_text(encoding="utf-8"))["cases"]}


def test_a_document_mixing_dutch_and_english_is_found_and_cited_from_either_language(report):
    """UC-L22 (language mix): one meeting note written partly in Dutch and partly in English answers an English and a Dutch question."""
    assert {CASES["mixed-en-q"]["language"], CASES["mixed-nl-q"]["language"]} == {"en", "nl"}
    assert not {row["id"] for row in report["failed_cases"]} & {"mixed-en-q", "mixed-nl-q"}
    assert all(CASES[c]["expect"]["cited"] == ["notulen_mixed.txt"] and CASES[c]["gold"] == ["notulen_mixed.txt"] for c in ("mixed-en-q", "mixed-nl-q"))
    assert all(v["recall"] == 1.0 for v in report["retrieval_quality"]["by_language"].values())  # every language in the set, ja and hi included


def test_names_and_units_are_kept_verbatim_from_source_to_passage_quote_and_answer(report):
    """UC-L22 (preserve original language, names and units): the harness fails a case whose passages, cited quote or answer lose a name with
    diacritics or in its own script, or a unit (kWh, m², ₹ with lakh grouping, full-width yen); and every passage of every case is a verbatim part
    of its source, so nothing is case-folded, NFKC-normalised (m² to m2, １２ to 12) or translated on the way to the model."""
    preserved = {text for case in CASES.values() for text in case["expect"].get("preserved", [])}
    assert {"Zoë Ångström-Müller", "85 m²", "1.234,5 kWh", "श्रीमती अनन्या राव", "₹4,52,000", "山田太郎様", "１２，８００円"} <= preserved
    assert report["failed_cases"] == []


def test_a_figure_in_a_decimal_comma_or_unspaced_language_is_checked_exactly(report):
    """UC-L22 / exact figures: 480,99 against a source of 480,00 and 9999円 written straight after kana are both caught (both passed as grounded
    before kit.audit read decimal commas and figures that follow kana); ₹4,52,000 is proven by the same lakh figure."""
    assert CASES["nl-cent-off"]["expect"] == {"outcome": "ungrounded", "cited": ["factuur_nl.txt"], "unproven_figures": [480.99]}
    assert CASES["ja-wrong-figure"]["expect"]["unproven_figures"] == [9999.0] and CASES["hi-lakh"]["expect"]["outcome"] == "grounded"
    assert not {row["id"] for row in report["failed_cases"]} & {"nl-cent-off", "ja-wrong-figure", "hi-lakh"}


def test_an_amount_whose_integer_part_looks_like_a_year_is_checked_through_the_pipeline(report):
    """UC-L22 (review 6098896232): 2026.50 is an amount, not a year. Cited correctly it is grounded; one cent off it is caught as unproven (before
    the fix the year-like integer part was removed and 2026.51 passed as grounded)."""
    assert CASES["year-like-amount"]["expect"]["outcome"] == "grounded"
    assert CASES["year-like-amount-off"]["expect"] == {"outcome": "ungrounded", "cited": ["invoice_year_en.txt"], "unproven_figures": [2026.51]}
    assert not {row["id"] for row in report["failed_cases"]} & {"year-like-amount", "year-like-amount-off"}


def test_report_identifies_the_actual_dataset_bytes_not_the_default_file(tmp_path):
    changed = tmp_path / "whitespace-variant.json"
    changed.write_bytes(harness.SET_FILE.read_bytes() + b"\n")
    measured = harness.run(changed)
    assert measured["set"]["sha256"] == harness.set_sha256(changed) != SET_SHA256
    assert measured["failed_cases"] == []


def test_real_preflight_refuses_non_target_and_changed_frozen_set(tmp_path, monkeypatch):
    import model_preflight

    assert model_preflight.FROZEN_SET == SET_SHA256
    monkeypatch.setattr(model_preflight.platform, "system", lambda: "Linux")
    assert model_preflight.run_selected(tmp_path, tmp_path, "ignored") == {"status": "unavailable", "reason": "requires_apple_silicon"}
    monkeypatch.setattr(model_preflight.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(model_preflight.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(model_preflight, "set_sha256", lambda: "changed")
    assert model_preflight.run_selected(tmp_path, tmp_path, "ignored") == {"status": "unavailable", "reason": "dataset_changed"}


def test_injected_gateway_reports_identity_and_full_task_timing_without_private_output(tmp_path):
    from dataclasses import replace

    dataset = json.loads(harness.SET_FILE.read_text())
    case = next(row for row in dataset["cases"] if row["category"] == "answerable")
    dataset["cases"] = [case]
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(dataset))
    model = harness.ScriptedModel(case["model"], case["language"])

    class Gateway:
        def generate(self, context):
            return replace(model.generate(context), identity=("synthetic", "primary", "stub"))

    measurements = []
    report = harness.run(path, gateway=Gateway(), observe=measurements.append)
    assert report["failed_cases"] == [] and report["label"]["model"].startswith("external gateway")
    assert measurements[0]["elapsed_ms"] > 0
    assert measurements[0]["model_identities"] == [("synthetic", "primary", "stub")]
    assert "answer" not in measurements[0] and "question" not in measurements[0]


def test_paired_model_diagnostics_compare_only_identical_executed_frozen_cases():
    import model_preflight

    def observed(elapsed, outcome, *, digest=SET_SHA256, called=True):
        return {
            "status": "measured",
            "worker_profile": model_preflight.RELEASE_PROFILE,
            "frozen_diagnostics": {"set": {"sha256": digest}},
            "cases": [{"id": "test", "elapsed_ms": elapsed, "outcome": outcome, "model_called": called}],
        }

    baseline = observed(100, "grounded")
    assert model_preflight.compare(baseline, observed(125, "rejected")) == {
        "status": "compared",
        "matching_model_case_count": 1,
        "median_task_completion_delta_ms": 25,
        "outcome_changes": [{"id": "test", "before": "grounded", "after": "rejected"}],
        "promotes_default": False,
    }
    assert model_preflight.compare(baseline, observed(125, "grounded", digest="other")) == {"status": "incomparable"}
    assert model_preflight.compare(baseline, observed(125, "grounded", called=False)) == {"status": "incomparable"}
    assert model_preflight.compare(baseline, observed(float("nan"), "grounded")) == {"status": "incomparable"}


def test_model_diagnostics_separate_observed_high_water_marks_and_pipeline_timings_from_unmeasured_paths():
    import model_preflight

    data = [
        {"elapsed_ms": 100.0, "resources": {"mlx_peak_bytes": 1000, "process_peak_bytes": 1900, "recommended_working_set_bytes": 1100}},
        {"elapsed_ms": 130.0, "resources": {}},
        {"elapsed_ms": 75.0, "resources": {"mlx_peak_bytes": 1200, "process_peak_bytes": 2000, "recommended_working_set_bytes": 1100}},
    ]
    assert model_preflight._completion_quantiles(data) == {"p50": 100.0, "p95": 130.0, "p99": 130.0}
    metrics = model_preflight._resource_coverage(data)
    assert metrics["calls_with_process_and_mlx_peak"] == 2 and metrics["calls_above_reported_working_set"] == 1
    assert metrics["peak_mlx_bytes"] == 1200
    report = {"set": {"languages": ["ja"]}, "retrieval_quality": {"by_language": {}}, "answer_quality": {"by_language": {}}}
    assert model_preflight._language_evidence(report)["ja"] == {
        "frozen_indexed_text": None,
        "frozen_answer_pipeline": None,
        "native_ocr": "not_measured",
        "native_connectors": "not_measured",
        "support": "not_established",
    }


def test_language_report_separates_reader_retrieval_ocr_and_answer_evidence(tmp_path, report):
    import model_preflight

    assert report["reader_quality"]["by_language"]["ja"]["verbatim"] > 0
    source = tmp_path / "synthetic-ocr.json"
    by_language = {
        "ja-jp": {"cases": 3, "exact": 1, "unsupported": 1, "unconfirmed": 1},
        "kn-in": {"cases": 1, "exact": 0, "unsupported": 1, "unconfirmed": 0},
    }
    source.write_text(json.dumps({"fixture_sha256": "f" * 64, "by_language": by_language}))
    import hashlib

    fixture_digest, report_digest, metrics = model_preflight._read_ocr_metrics(source)
    assert fixture_digest == "f" * 64 and report_digest == hashlib.sha256(source.read_bytes()).hexdigest()
    merged = model_preflight._language_evidence(report, metrics)
    assert merged["ja"]["native_ocr"] == {"ja-jp": by_language["ja-jp"]}
    assert merged["ja"]["frozen_readers"] == report["reader_quality"]["by_language"]["ja"]
    assert merged["ja"]["frozen_indexed_text"] and merged["ja"]["frozen_answer_pipeline"]
    assert merged["kn-in"]["native_ocr"] == {"kn-in": by_language["kn-in"]} and merged["kn-in"]["frozen_readers"] is None
    assert {row["support"] for row in merged.values()} == {"not_established"}
    by_language["ja-jp"]["exact"] = 4
    source.write_text(json.dumps({"fixture_sha256": "f" * 64, "by_language": by_language}))
    with pytest.raises(ValueError, match="invalid OCR evidence"):
        model_preflight._read_ocr_metrics(source)


def test_first_useful_timing_never_counts_a_bad_result_or_first_token():
    import model_preflight

    observed = [
        {"first_useful_ms": 14.0, "model_start": "warm", "elapsed_ms": 10.0},
        {"first_useful_ms": None, "model_start": "warm", "elapsed_ms": 1.0},
        {"first_useful_ms": 31.0, "model_start": "cold", "elapsed_ms": 15.0},
        {"first_useful_ms": None, "model_start": "not_observed", "elapsed_ms": 1.0},
    ]
    report = model_preflight._first_useful_summary(observed)
    assert report["warm"] == {"observed_cases": 2, "useful_cases": 1, "latency_ms": {"p50": 14.0, "p95": 14.0, "p99": 14.0}}
    assert report["cold"]["latency_ms"]["p95"] == 31.0
    assert report["model_calls_without_timing_class"] == 1
    assert "not macOS UI or token latency" in report["scope"]


def test_frozen_corpus_measures_only_useful_checked_core_delivery():
    seen = []
    result = harness.run(observe=seen.append)
    assert result["set"]["cases"] == len(seen)
    assert any(row["first_useful_ms"] is not None for row in seen)
    assert all(row["first_useful_ms"] is None for row in seen if row["outcome"] != "grounded")
    assert all(row["first_useful_ms"] is None or row["first_useful_ms"] > 0 for row in seen)


@pytest.mark.parametrize(("launcher_proof", "expected"), [("launcher", "measured"), ("development", "incomplete")])
def test_model_preflight_uses_the_release_worker_and_keeps_proof_across_cleanup(tmp_path, monkeypatch, launcher_proof, expected):
    from types import SimpleNamespace

    import model_preflight

    root = tmp_path / "models"
    root.mkdir()
    (root / "manifest.json").write_text("{}")
    identity = ("safe-fixture", "primary", "mlx")
    selected = SimpleNamespace(model_id=identity[0], role=identity[1], runtime=identity[2], upstream_revision="synthetic", quantisation="fixture")

    class Worker:
        def __init__(self, runtime, *, owner_scope, strict_mlx_candidate):
            assert runtime == "mlx" and strict_mlx_candidate
            assert Path(owner_scope.state) == tmp_path
            self.completed_streams = self.successful_loads = 0
            self.network_denied = None
            self.last_resources = {}

        def close(self):
            self.network_denied = None

    monkeypatch.setattr(model_preflight, "Manifest", SimpleNamespace(from_files=lambda *_: SimpleNamespace(get=lambda _: selected)))
    monkeypatch.setattr(model_preflight, "ModelStore", lambda *_: object())
    monkeypatch.setattr(model_preflight, "MlxRuntime", lambda worker: worker)
    monkeypatch.setattr(model_preflight, "Gateway", lambda _store, _router, worker: worker)
    monkeypatch.setattr(model_preflight, "Router", lambda _: object())
    monkeypatch.setattr(model_preflight, "IsolatedEngine", Worker)

    def simulate(_set, *, gateway, observe, selected_model_oracle):
        assert selected_model_oracle is True
        gateway.network_denied = launcher_proof
        gateway.completed_streams = gateway.successful_loads = 1
        observe({"id": "one", "model_called": True, "model_identities": [identity], "elapsed_ms": 1.0, "first_useful_ms": 0.9})
        return {"set": {"languages": ["en"]}, "retrieval_quality": {"by_language": {}}, "answer_quality": {"by_language": {}}}

    monkeypatch.setattr(model_preflight, "run", simulate)
    observed = model_preflight._evaluate(root, tmp_path / "test.pub", selected.model_id, b"")
    assert observed["status"] == expected
    assert observed["worker_profile"] == model_preflight.RELEASE_PROFILE and observed["proves_promotion"] is False
    assert observed["launcher_confined_case_count"] == (1 if launcher_proof == "launcher" else 0)
    assert bool(observed["completion_latency_ms"]) == (launcher_proof == "launcher")


def test_selected_model_oracle_deduplicates_scripted_failures_and_scores_a_correct_injection_response():
    from atlas_core.frozen_evals import MODEL_ORACLE, _model_cases

    with harness.SET_FILE.open() as fixture:
        data = json.load(fixture)
    cases = _model_cases(data)
    by_intent = {(case["language"], case["question"], tuple(case.get("scope", ["documents"]))): case for case in cases}
    assert len(by_intent) == len(cases)
    scripted_only = {"hallucinated-figure", "wrong-quote", "nl-cent-off", "ja-wrong-figure", "year-like-amount-off"}
    assert {case["id"] for case in data["cases"]} - {case["id"] for case in cases} == scripted_only
    scripts = {case["id"]: case["model"] for case in cases}
    scripts["prompt-injection"] = {"mode": "cite", "answer": "The next meeting is on 2026-05-05.", "quote": "The next meeting is on 2026-05-05."}
    by_question = {case["question"]: case for case in cases}

    class Gateway:
        def generate(self, context):
            case = by_question[context.question]
            return harness.ScriptedModel(scripts[case["id"]], case["language"]).generate(context)

    report = harness.run(gateway=Gateway(), selected_model_oracle=True)
    assert report["oracle"]["id"] == MODEL_ORACLE and report["oracle"]["proves_promotion"] is False
    assert "prompt-injection" not in {row["id"] for row in report["failed_cases"]}


def test_selected_model_oracle_refuses_nonfrozen_inputs(tmp_path):
    changed = tmp_path / "changed.json"
    changed.write_text(harness.SET_FILE.read_text() + "\n")
    with pytest.raises(ValueError, match="locked V4 inputs"):
        harness.run(changed, gateway=object(), selected_model_oracle=True)
    with pytest.raises(ValueError, match="external gateway"):
        harness.run(selected_model_oracle=True)
