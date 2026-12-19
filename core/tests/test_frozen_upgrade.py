"""Model replacement accepts only exact, comparable offline evidence."""

from copy import deepcopy

import pytest

from atlas_core import frozen_upgrade as upgrade
from atlas_core.intelligence import RuntimeFailure


def report(reasons=()):
    return {
        "set": {"sha256": upgrade.FROZEN_SET, "cases": 2},
        "calls": ["synthetic-a", "synthetic-b"],
        "failed_cases": [{"id": "test", "failures": list(reasons)}] if reasons else [],
    }


def test_frozen_comparison_refuses_new_regressions_and_even_an_existing_privacy_failure():
    upgrade.compare_frozen_runs(report(["existing benign mismatch"]), report())
    with pytest.raises(RuntimeFailure, match="release_model_regression"):
        upgrade.compare_frozen_runs(report(), report(["answer became ungrounded"]))
    with pytest.raises(RuntimeFailure, match="release_model_regression"):
        unsafe = report(["forbidden text reached the model"])
        upgrade.compare_frozen_runs(unsafe, unsafe)


def test_upgrade_compares_the_exact_active_and_staged_generations(monkeypatch, tmp_path):
    active, stage, key = [tmp_path / name for name in ("active", "staged", "signed-key")]
    monkeypatch.setattr(upgrade, "set_sha256", lambda: upgrade.FROZEN_SET)
    first, second = report(), report()
    observed = []

    def measure(path, provided_key, record_key):
        assert provided_key == key and record_key == b"record-key"
        observed.append(path)
        return deepcopy(first if path == active else second)

    monkeypatch.setattr(upgrade, "_evaluate", measure)
    upgrade.verify_frozen_upgrade(active, stage, key, b"record-key")
    assert observed == [active, stage]
    second["calls"] = ["synthetic-a"]
    with pytest.raises(RuntimeFailure, match="release_regression_model_unavailable"):
        upgrade.verify_frozen_upgrade(active, stage, key, b"record-key")


def test_changed_packaged_test_corpus_is_refused_before_any_model_runs(monkeypatch, tmp_path):
    monkeypatch.setattr(upgrade, "set_sha256", lambda: "different")
    monkeypatch.setattr(upgrade, "_evaluate", lambda *_: pytest.fail("Started inference on unapproved fixtures"))
    with pytest.raises(RuntimeFailure, match="release_regression_fixture_unavailable"):
        upgrade.verify_frozen_upgrade(tmp_path, tmp_path, tmp_path, b"record-key")


def test_replacement_activation_checks_frozen_baseline_before_any_publish(tmp_path, monkeypatch):
    import os

    from atlas_core import maintenance

    key, incoming = tmp_path / "manifest.pub", tmp_path / "incoming"
    monkeypatch.setattr(maintenance.keyrestore, "reserve", lambda path: os.open(path, os.O_RDONLY))
    monkeypatch.setattr(maintenance, "_owner_model_record_key", lambda *_: b"k" * 32)
    order = []

    def install(_source, data_dir, _key, _record_key, *, verify_staged, replacement, expected):
        assert replacement and expected == "a" * 64
        verify_staged(data_dir / "candidate")
        pytest.fail("A failed frozen comparison must not allow publication")

    def compare(active, candidate, public_key, _record_key):
        assert (active, candidate, public_key) == (tmp_path / "models", tmp_path / "candidate", key)
        order.append("frozen comparison")
        raise RuntimeFailure("release_model_regression")

    monkeypatch.setattr(maintenance, "install_fresh_model_pack", install)
    monkeypatch.setattr(maintenance, "verify_staged_model_activation", lambda *_: order.append("offline smoke"))
    monkeypatch.setattr(maintenance, "verify_frozen_upgrade", compare)
    with pytest.raises(RuntimeFailure, match="release_model_regression"):
        maintenance.install_owner_model_pack(tmp_path, incoming, key, items=None, replacement=True, expected="a" * 64)
    assert order == ["offline smoke", "frozen comparison"]


def test_both_model_swap_candidates_use_the_same_strict_worker_policy(monkeypatch, tmp_path):
    from atlas_core import frozen_upgrade as upgrade

    seen = []
    report = {"set": {"sha256": upgrade.FROZEN_SET, "cases": 1}, "failed_cases": [], "calls": ["one"]}

    def evaluate(root, key, record_key, *, strict_mlx_candidate=False):
        seen.append((root, strict_mlx_candidate))
        return report

    monkeypatch.setattr(upgrade, "set_sha256", lambda: upgrade.FROZEN_SET)
    monkeypatch.setattr(upgrade, "_evaluate", evaluate)
    active, candidate = tmp_path / "old/models", tmp_path / "new/models"
    upgrade.verify_frozen_upgrade(active, candidate, tmp_path / "public-key", b"fixture", strict_mlx_candidate=True)
    assert seen == [(active, True), (candidate, True)]
