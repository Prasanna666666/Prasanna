"""UC-042 / UC-L09: the frozen held-out paraphrase set, the cold/warm latency and memory record, and the same check before a rollback swap.
SYNTHETIC documents and a scripted or faked model only: no model is loaded and no number here is a real model's."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest
from test_frozen_upgrade import report

from atlas_core import frozen_evals
from atlas_core import frozen_upgrade as upgrade
from atlas_core.intelligence import RuntimeFailure


def test_the_held_out_set_is_frozen_reworded_and_passes_the_real_pipeline():
    assert upgrade.heldout_sha256() == upgrade.HELDOUT_SET
    held = json.loads(upgrade.HELDOUT_FILE.read_text(encoding="utf-8"))
    frozen = json.loads(frozen_evals.SET_FILE.read_text(encoding="utf-8"))
    assert held["documents"] == frozen["documents"]
    assert not {c["question"] for c in held["cases"]} & {c["question"] for c in frozen["cases"]}  # held out: no question is reused
    assert {"citation", "injection", "abstention", "stale", "cross_domain", "contradictory", "answerable"} == {c["category"] for c in held["cases"]}
    result = frozen_evals.run(upgrade.HELDOUT_FILE)
    assert result["failed_cases"] == [] and result["set"]["sha256"] == upgrade.HELDOUT_SET


def _measured(warm: float, failures=()):
    held = report(failures) | {"set": {"sha256": upgrade.HELDOUT_SET, "cases": 2}}
    return report() | {"heldout": held, "timings": {"cold_ms": 9000.0, "warm_p50_ms": warm, "warm_p95_ms": warm, "peak_bytes": 1, "calls": 2}}


def _verify(monkeypatch, tmp_path, first, second, **options):
    def measure(path, *_):
        chosen = first if path.name == "active" else second
        if isinstance(chosen, Exception):
            raise chosen
        return deepcopy(chosen)

    monkeypatch.setattr(upgrade, "_evaluate", measure)
    return upgrade.verify_frozen_upgrade(tmp_path / "active", tmp_path / "staged", tmp_path / "key", b"k", **options)


def test_a_held_out_regression_refuses_the_change(monkeypatch, tmp_path):
    with pytest.raises(RuntimeFailure, match="release_model_regression"):
        _verify(monkeypatch, tmp_path, _measured(100), _measured(100, ["outcome ungrounded != grounded"]))


def test_cold_and_warm_latency_are_recorded_and_a_large_warm_regression_refuses(monkeypatch, tmp_path):
    record = _verify(monkeypatch, tmp_path, _measured(3000), _measured(5900))
    assert record["active"]["warm_p50_ms"] == 3000 and record["candidate"]["cold_ms"] == 9000.0
    assert _verify(monkeypatch, tmp_path, _measured(10), _measured(4999))["candidate"]["warm_p50_ms"] == 4999  # under the floor
    with pytest.raises(RuntimeFailure, match="release_latency_regression"):
        _verify(monkeypatch, tmp_path, _measured(3000), _measured(6001))


def test_timings_separate_the_cold_call_from_the_warm_ones():
    assert upgrade._timings([("a", 900.0, 5), ("b", 100.0, 7), ("c", 300.0, 6)]) == {
        "cold_ms": 900.0,
        "warm_p50_ms": 200.0,
        "warm_p95_ms": 300.0,
        "peak_bytes": 7,
        "calls": 3,
    }


def test_a_rollback_from_a_model_that_cannot_run_needs_a_candidate_that_fails_nothing(monkeypatch, tmp_path):
    broken = RuntimeFailure("release_regression_model_unavailable")
    with pytest.raises(RuntimeFailure, match="release_regression_model_unavailable"):
        _verify(monkeypatch, tmp_path, broken, _measured(100))  # an upgrade never skips the baseline
    assert _verify(monkeypatch, tmp_path, broken, _measured(100), rollback=True)["active"] is None
    with pytest.raises(RuntimeFailure, match="release_model_regression"):
        _verify(monkeypatch, tmp_path, broken, _measured(100, ["outcome ungrounded != grounded"]), rollback=True)


def test_the_rollback_swap_runs_the_check_before_the_exchange_and_keeps_the_measurements(tmp_path, monkeypatch):
    import os

    from atlas_core import maintenance

    monkeypatch.setattr(maintenance.keyrestore, "reserve", lambda path: os.open(path, os.O_RDONLY))
    monkeypatch.setattr(maintenance, "_owner_model_record_key", lambda *_: b"k" * 32)
    monkeypatch.setattr(maintenance, "verify_staged_model_activation", lambda *_: None)
    order = []

    def compare(active, candidate, _key, _record_key, *, rollback):
        order.append(("checked", active.name, candidate.name, rollback))
        return {"candidate": {"cold_ms": 1.0}}

    def swap(data_dir, _key, _record_key, verify):
        verify(data_dir / "candidate")
        order.append("exchanged")
        return 1

    monkeypatch.setattr(maintenance, "verify_frozen_upgrade", compare)
    monkeypatch.setattr(maintenance, "swap_to_verified_alternate", swap)
    assert maintenance.switch_owner_model_generation(tmp_path, tmp_path / "key", items=None) == 1
    assert order == [("checked", "models", "candidate", True), "exchanged"]
    assert json.loads((tmp_path / "model-qualification.json").read_text()) == {"candidate": {"cold_ms": 1.0}}
