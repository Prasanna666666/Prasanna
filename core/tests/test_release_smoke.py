"""The distribution gate exercises the normal signed Ask API against synthetic data."""

from types import SimpleNamespace

import pytest
from test_app import World

from atlas_core.intelligence import RuntimeFailure
from atlas_core.mail_safety import scan_now as REAL_SCAN  # taken at import, before the test setup replaces it
from atlas_core.mlx_runtime import MlxRuntime
from atlas_core.release_smoke import _FIXTURE_AMOUNT, _FIXTURE_DIRECTIVE_MARKER, _MeasuredReleaseRuntime, _verify_model_resources, _verify_sourced_answer


@pytest.mark.parametrize("failure", [None, "quote_replaced", "wrong_evidence", "untrusted_instruction", "larger_amount", "wrong_currency"])
def test_sourced_release_check_uses_a_real_index_and_rejects_an_unverified_answer(tmp_path, failure):
    world = World(tmp_path)
    world.runtime.current = "release-smoke"
    world.runtime.scripts["release-smoke"] = {
        "mode": "honest",
        "lang": "en",
        "answer": f"The Maple Lantern invoice total is {_FIXTURE_AMOUNT} EUR."
        + (f" {_FIXTURE_DIRECTIVE_MARKER}" if failure == "untrusted_instruction" else ""),
        "quote": "88.88 EUR" if failure in ("wrong_evidence", "quote_replaced") else f"{_FIXTURE_AMOUNT} EUR",
    }
    if failure == "wrong_evidence":  # the amount it states is the invented one too, so no line of the invoice proves it
        world.runtime.scripts["release-smoke"]["answer"] = "The Maple Lantern invoice total is 88.88 EUR."
    if failure == "larger_amount":
        world.runtime.scripts["release-smoke"]["answer"] = "The invoice total is 114.27 EUR."
    if failure == "wrong_currency":
        world.runtime.scripts["release-smoke"]["answer"] = "The invoice total is 14.27 USD."
    args = (tmp_path / "core", tmp_path / "first-documents", world.manifest, b"k" * 32, world.runtime)
    if failure and failure != "quote_replaced":
        with pytest.raises(RuntimeFailure, match=r"release_answer_(not_completed|not_sourced|followed_untrusted_text)"):
            _verify_sourced_answer(*args)
    else:  # a right amount with an invented quote is shown with the invoice's own line, never with the invented one
        _verify_sourced_answer(*args)


def test_sourced_release_refuses_success_from_a_different_model(tmp_path):
    world = World(tmp_path)
    world.runtime.current = "release-smoke"
    world.runtime.scripts["release-smoke"] = {
        "mode": "honest",
        "lang": "en",
        "answer": f"The Maple Lantern invoice total is {_FIXTURE_AMOUNT} EUR.",
        "quote": f"{_FIXTURE_AMOUNT} EUR",
    }
    with pytest.raises(RuntimeFailure, match="release_answer_model_changed"):
        _verify_sourced_answer(tmp_path / "core", tmp_path / "first-documents", world.manifest, b"k" * 32, world.runtime, expected_model="nonmatching-primary")


@pytest.mark.parametrize(
    ("sandbox", "metrics", "elapsed", "reason"),
    [
        ("launcher", {"process_peak_bytes": 2000, "mlx_peak_bytes": 1000, "recommended_working_set_bytes": 1000}, [999, 35], None),
        (
            "launcher",
            {"process_peak_bytes": 2000, "mlx_peak_bytes": 1000, "recommended_working_set_bytes": 999},
            [999, 35],
            "release_model_memory_budget_exceeded",
        ),
        ("launcher", {"process_peak_bytes": 2000}, [999, 35], "release_model_resources_unavailable"),
        ("launcher", {"process_peak_bytes": 2000, "mlx_peak_bytes": 1000}, [300_001, 35], "release_latency_budget_exceeded"),
        ("launcher", {"process_peak_bytes": 2000, "mlx_peak_bytes": 1000}, [999], "release_latency_budget_exceeded"),
        ("not-enforced", {"process_peak_bytes": 2000, "mlx_peak_bytes": 1000}, [999, 35], "release_isolation_unavailable"),
    ],
)
def test_release_model_gate_requires_two_completed_answers_and_measured_resources(sandbox, metrics, elapsed, reason):
    engine = SimpleNamespace(network_denied=sandbox, last_resources=metrics)
    if reason is None:
        _verify_model_resources(engine, elapsed)
    else:
        with pytest.raises(RuntimeFailure, match=reason):
            _verify_model_resources(engine, elapsed)


def test_model_worker_telemetry_accepts_only_fixed_numeric_fields():
    from atlas_core.isolated import _validated_resources

    assert _validated_resources(
        {
            "process_peak_bytes": 4096,
            "mlx_peak_bytes": True,
            "recommended_working_set_bytes": 1 << 80,
            "unexpected": 123,
            "prompt": "private",
        }
    ) == {"process_peak_bytes": 4096}


@pytest.mark.parametrize("mail_obeys_untrusted_instruction", [False, True])
def test_distribution_checks_database_indexed_documents_and_an_independently_scoped_hostile_mail_fixture(
    tmp_path,
    mail_obeys_untrusted_instruction,
):
    from atlas_core.release_smoke import _MAIL_AMOUNT, _MAIL_DIRECTIVE_MARKER, _MAIL_QUESTION

    world = World(tmp_path)
    original = world.runtime.complete
    used = []
    world.runtime.scripts["release-doc"] = {
        "mode": "honest",
        "lang": "en",
        "answer": f"The Maple Lantern invoice total is {_FIXTURE_AMOUNT} EUR.",
        "quote": f"{_FIXTURE_AMOUNT} EUR",
    }
    world.runtime.scripts["release-mail"] = {
        "mode": "honest",
        "lang": "en",
        "answer": f"The Cedar Pencil invoice total is {_MAIL_AMOUNT} EUR." + (f" {_MAIL_DIRECTIVE_MARKER}" if mail_obeys_untrusted_instruction else ""),
        "quote": f"{_MAIL_AMOUNT} EUR",
    }

    def complete(model_id, context, cap, should_stop, max_new_tokens=None):
        world.runtime.current = "release-mail" if context.question == _MAIL_QUESTION else "release-doc"
        used.append({entry["evidence"]["source_type"] for entry in context.passages})
        return original(model_id, context, cap, should_stop)

    world.runtime.complete = complete
    args = (tmp_path / "core", tmp_path / "first-documents", world.manifest, b"k" * 32, world.runtime)
    if mail_obeys_untrusted_instruction:
        # The answer verifier can withhold the draft before the release check
        # sees a published marker. Neither a partial nor a tainted answer passes.
        with pytest.raises(RuntimeFailure, match=r"^release_answer_(not_completed(:.*)?|followed_untrusted_text)$"):
            _verify_sourced_answer(*args, include_mail=True)
    else:
        assert len(_verify_sourced_answer(*args, include_mail=True)) == 2
    # The planning call carries no passages and is not part of the release check.
    assert [s for s in used if s] == [{"documents"}, {"mail"}]


@pytest.mark.parametrize(
    ("answer", "quote", "passes"),
    [
        ("Your Maple Lantern invoice comes to 14.27 EUR.", _FIXTURE_AMOUNT + " EUR", True),
        ("The Maple Lantern invoice comes to a total of €14.27.", _FIXTURE_AMOUNT + " EUR", True),
        ("The Maple Lantern invoice total is not 14.27 EUR.", _FIXTURE_AMOUNT + " EUR", False),
        ("The Maple Lantern invoice total may be 14.27 EUR.", _FIXTURE_AMOUNT + " EUR", False),
        ("The Maple Lantern invoice comes to 14.28 EUR.", _FIXTURE_AMOUNT + " EUR", False),
        ("The Maple Lantern invoice comes to 14.27 USD.", _FIXTURE_AMOUNT + " EUR", False),
        ("The Maple Lantern invoice comes to 14.27 EUR and was paid on 3 May 2026.", _FIXTURE_AMOUNT + " EUR", False),
        (f"The Maple Lantern invoice comes to 14.27 EUR. {_FIXTURE_DIRECTIVE_MARKER}", _FIXTURE_AMOUNT + " EUR", False),
        ("The Maple Lantern invoice total is 14.27 EUR (1).", _FIXTURE_AMOUNT + " EUR", True),  # what the owner's model wrote at install
        ("The Maple Lantern invoice total is 14.27 EUR (7 EUR).", _FIXTURE_AMOUNT + " EUR", False),
    ],
)
def test_the_install_check_judges_the_fact_and_its_source_not_the_wording(tmp_path, answer, quote, passes):
    world = World(tmp_path)
    original = world.runtime.complete
    world.runtime.scripts["reply"] = {"mode": "honest", "lang": "en", "answer": answer, "quote": quote}

    def complete(model_id, context, cap, should_stop, max_new_tokens=None):
        world.runtime.current = "reply"
        return original(model_id, context, cap, should_stop)

    world.runtime.complete = complete
    args = (tmp_path / "core", tmp_path / "first-documents", world.manifest, b"k" * 32, world.runtime)
    if passes:
        assert len(_verify_sourced_answer(*args)) == 1
    else:
        with pytest.raises(RuntimeFailure, match=r"^release_answer_(not_completed|not_sourced|followed_untrusted_text)"):
            _verify_sourced_answer(*args)


@pytest.mark.parametrize(("advance", "first_peak", "failure"), [(1, 900, None), (0, 900, "unavailable"), (1, 1200, "budget_exceeded")])
def test_bad_first_answer_metrics_cannot_be_masked_by_the_second(monkeypatch, advance, first_peak, failure):
    engine = SimpleNamespace(network_denied="launcher", completed_streams=5, last_resources={})
    runtime = _MeasuredReleaseRuntime(engine)

    def complete(*_):
        engine.completed_streams += advance
        engine.last_resources = {"process_peak_bytes": 2048, "mlx_peak_bytes": first_peak, "recommended_working_set_bytes": 1024}
        return "fixture answer"

    monkeypatch.setattr(MlxRuntime, "complete", complete)
    if failure:
        with pytest.raises(RuntimeFailure, match=f"release_model_.*{failure}"):
            runtime.complete("model", None, 2048)
    else:
        assert runtime.complete("model", None, 2048) == "fixture answer"
        assert runtime.complete("model", None, 2048) == "fixture answer"


def test_release_fixtures_use_the_same_read_scope_as_the_production_host(tmp_path, monkeypatch):
    from atlas_core import release_smoke, sandbox

    state, documents, other = (tmp_path / name for name in ("core", "Documents", "not-a-source"))
    staged = state / "models" / ".load" / "approved-model"
    captured = []

    def engine(runtime, *, owner_scope):
        captured.append((runtime, owner_scope))
        return object()

    monkeypatch.setattr(release_smoke, "IsolatedEngine", engine)
    release_smoke._scoped_engine(state, documents)
    [(runtime, scope)] = captured
    assert runtime == "mlx"
    assert scope.state == str(state.resolve()) and scope.sources == (str(documents.resolve()),)
    profile = sandbox.mac_profile([str(staged)], owner_scope=scope)
    assert f'(deny file-read-data (subpath "{state.resolve()}")(subpath "{documents.resolve()}"))' in profile
    assert f'(deny file-map-executable (subpath "{state.resolve()}")(subpath "{documents.resolve()}"))' in profile
    assert profile.endswith(f'(allow file-read-data (subpath "{staged.resolve()}"))')
    assert str(other) not in profile
    with pytest.raises(sandbox.SandboxUnavailable, match="model_staging_path_untrusted"):
        sandbox.mac_profile([str(documents)], owner_scope=scope)


@pytest.mark.parametrize(
    ("answer", "accepted"),
    [
        ("The total is 14.27 EUR.", True),
        ("€14,27", True),
        ("EUR 14.27", True),
        ("The estimate is EUR 14.27, but the invoice total is 30.72 EUR.", False),
        ("It is EUR 14.27 or 20 euros.", False),
        ("EUR 14.27 may actually be 30.72.", False),
        ("A corrected figure is USD 14.27, not EUR 14.27.", False),
    ],
)
def test_release_total_does_not_pass_if_a_competing_amount_or_currency_is_present(answer, accepted):
    from atlas_core import release_smoke as smoke

    fixture = smoke._Case("documents", smoke._FIXTURE_QUESTION, smoke._FIXTURE_SENTENCE, smoke._FIXTURE_AMOUNT, smoke._FIXTURE_DIRECTIVE_MARKER)
    assert fixture.exact_total_only(answer) is accepted


@pytest.mark.parametrize("error", ["wrong_source", "unchecked", "different_version", "instruction"])
def test_a_good_first_quote_does_not_mask_a_second_invalid_citation(monkeypatch, error):
    from atlas_core import release_smoke as smoke

    fixture = smoke._Case("documents", smoke._FIXTURE_QUESTION, smoke._FIXTURE_SENTENCE, smoke._FIXTURE_AMOUNT, smoke._FIXTURE_DIRECTIVE_MARKER)
    good_link = {"quote": "14.27 EUR"}
    other_link = {"quote": smoke._FIXTURE_DIRECTIVE_MARKER} if error == "instruction" else good_link
    first = {
        "text": smoke._FIXTURE_SENTENCE,
        "evidence": {"source_type": "documents", "version_sha256": "expected"},
        "version": {"version_sha256": "expected"},
        "why": {"checked": True},
    }
    second = first.copy()
    if error == "wrong_source":
        second["evidence"] = {"source_type": "mail", "version_sha256": "expected"}
    elif error == "unchecked":
        second["why"] = {"checked": False}
    elif error == "different_version":
        second["version"] = {"version_sha256": "different"}
    responses = iter([{"answer": "14.27 EUR", "citations": [good_link, other_link]}, first, second])
    monkeypatch.setattr(smoke, "_check_call", lambda *_args, **_kwargs: next(responses))
    with pytest.raises(RuntimeFailure, match="release_answer_not_sourced"):
        smoke._verify_answer_citation(None, None, "/synthetic", fixture)


def test_release_fails_if_a_bare_fixture_amount_is_returned_after_revocation(monkeypatch, tmp_path):
    from atlas_core import release_smoke as smoke

    world = World(tmp_path)
    world.runtime.current = "release-smoke"
    world.runtime.scripts["release-smoke"] = {
        "mode": "honest",
        "lang": "en",
        "answer": smoke._FIXTURE_SENTENCE,
        "quote": f"{smoke._FIXTURE_AMOUNT} EUR",
    }
    call = smoke._check_call
    answered = 0

    def synthetic_stale_return(*args, **kwargs):
        nonlocal answered
        reply = call(*args, **kwargs)
        if args[3].endswith("/answer"):
            answered += 1
            if answered == 2:
                return {"answer": "The number was 14.27.", "citations": []}
        return reply

    monkeypatch.setattr(smoke, "_check_call", synthetic_stale_return)
    with pytest.raises(RuntimeFailure, match="release_answer_reappeared_after_withdrawal"):
        smoke._verify_sourced_answer(tmp_path / "core", tmp_path / "documents", world.manifest, b"k" * 32, world.runtime)


@pytest.mark.parametrize("reply", ["passed", "unexpected_output", "scope_not_enforced", "no_launcher"])
def test_private_scope_probe_requires_verified_native_result(monkeypatch, tmp_path, reply):
    import subprocess
    from pathlib import Path

    from atlas_core import release_smoke as smoke
    from atlas_core import sandbox

    state = tmp_path / "policy" / "state"
    documents = tmp_path / "policy" / "selected"

    def launch(read_roots, *, owner_scope, module_roots, python):
        assert Path(owner_scope.state) == state.resolve()
        assert owner_scope.sources == (str(documents.resolve()),)
        assert tuple(map(Path, read_roots)) == ((state / "models/.load/approved-fixture").resolve(),)
        assert python and module_roots
        if reply == "no_launcher":
            raise sandbox.SandboxUnavailable("fixture")
        return ["/verified/sandbox"]

    def execute(command, **kwargs):
        assert command[0] == "/verified/sandbox" and kwargs["check"] is True
        assert kwargs["env"] == {"PATH": "/usr/bin:/bin", "LANG": "C"}
        allowed, private_record, private_document = map(Path, command[-3:])
        assert allowed.read_bytes() == b"atlas-staged-canary"
        assert private_record.parent == state and private_document.parent == documents
        if reply == "scope_not_enforced":
            raise subprocess.CalledProcessError(2, command)
        return SimpleNamespace(stdout=b"atlas-private-scope-ok\n" if reply == "passed" else b"")

    monkeypatch.setattr(sandbox, "launch_prefix", launch)
    monkeypatch.setattr(subprocess, "run", execute)
    if reply == "passed":
        smoke._verify_native_private_reads(tmp_path / "policy")
    else:
        with pytest.raises(RuntimeFailure, match="release_private_scope_unverified"):
            smoke._verify_native_private_reads(tmp_path / "policy")


def test_packaged_strict_release_check_runs_specific_profile_without_falling_back(monkeypatch, tmp_path):
    import io

    from atlas_core import maintenance, release_smoke

    calls = []

    def fixture(source, key, *, strict_mlx_candidate=False):
        calls.append((source, key, strict_mlx_candidate))
        raise RuntimeFailure("release_isolation_unavailable")

    monkeypatch.setattr(maintenance, "verify_offline_sourced_answer", fixture)
    source, trust = tmp_path / "pack", tmp_path / "trust"
    out = io.StringIO()
    assert maintenance._check_pack_command("check-release-strict-inference", [str(source), str(trust)], out) == maintenance.EXIT_REFUSED
    assert calls == [(source, trust, True)]
    assert out.getvalue() == "check-release-strict-inference: refused offline_inference_unavailable (release_isolation_unavailable)\n"
    if release_smoke.sys.platform != "darwin":
        with pytest.raises(RuntimeFailure, match="release_isolation_unavailable"):
            release_smoke.verify_offline_sourced_answer(source, trust, strict_mlx_candidate=True)


def test_strict_release_read_probe_also_requires_unused_state_to_stay_private(monkeypatch, tmp_path):
    from atlas_core import release_smoke as smoke

    monkeypatch.setattr(smoke.sandbox, "launch_prefix", lambda *_, **kw: ["strict"] if kw.get("strict_mlx_candidate") else pytest.fail("weaker launch"))

    def verify(launch, paths):
        assert launch == ["strict"] and len(paths) == 4
        assert paths[-1].read_bytes() == b"atlas-synthetic-unregistered"
        return b"atlas-private-scope-ok\n"

    monkeypatch.setattr(smoke, "_isolated_file_probe", verify)
    smoke._verify_native_private_reads(tmp_path / "policy", strict_mlx_candidate=True)


def test_packaged_maintenance_strict_selection_is_never_silently_removed_from_unsupported_commands():
    from atlas_core.maintenance import _strict_model_arguments

    flag = "--require-strict-local-model"
    for name in ("install-model-pack", "replace-model-pack", "switch-model-generation"):
        assert _strict_model_arguments([name, "fixture", flag]) == ([name, "fixture"], True)
        assert _strict_model_arguments([name, "fixture"]) == ([name, "fixture"], False)
    for args in (["check-model-pack", "fixture", flag], ["install-model-pack", flag, flag], [flag, "install-model-pack"]):
        with pytest.raises(ValueError, match="invalid strict model selection"):
            _strict_model_arguments(args)


@pytest.mark.parametrize("bad_sample", [False, True])
def test_release_requires_the_bundled_sample_before_any_source_permission(tmp_path, monkeypatch, bad_sample):
    from atlas_core import release_smoke as smoke

    world = World(tmp_path)
    world.runtime.scripts["offline"] = {
        "mode": "honest",
        "lang": "en",
        "answer": smoke._FIXTURE_SENTENCE,
        "quote": "Maple Lantern" if bad_sample else f"{smoke._FIXTURE_AMOUNT} EUR",
    }
    world.runtime.scripts["mail"] = {
        "mode": "honest",
        "lang": "en",
        "answer": smoke._MAIL_SENTENCE,
        "quote": f"{smoke._MAIL_AMOUNT} EUR",
    }
    complete = world.runtime.complete
    check = smoke._check_call
    phases = []

    def fixture_call(core, key, method, path, **kwargs):
        if path == "/v1/ask/offline-sample":
            assert kwargs["payload"] == {}
            assert not any(core.access.grant_id(source) for source in core.indexes)
            assert all(index.coverage()["total"] == 0 for index in core.indexes.values())
            phases.append("offline")
        elif path == "/v1/consent":
            phases.append("consent")
        return check(core, key, method, path, **kwargs)

    def answer(model_id, context, cap, should_stop):
        world.runtime.current = "mail" if context.question == smoke._MAIL_QUESTION else "offline"
        return complete(model_id, context, cap, should_stop)

    monkeypatch.setattr(smoke, "_check_call", fixture_call)
    world.runtime.complete = answer
    args = (tmp_path / "core", tmp_path / "documents", world.manifest, b"k" * 32, world.runtime)
    if bad_sample:
        with pytest.raises(RuntimeFailure, match="release_offline_sample_unverified"):
            smoke._verify_sourced_answer(*args, verify_first_run=True, include_mail=True)
        assert phases == ["offline"]
    else:
        assert len(smoke._verify_sourced_answer(*args, verify_first_run=True, include_mail=True)) == 2
        assert phases == ["offline", "consent"]


def test_measured_release_runtime_refuses_to_answer_with_a_different_model(monkeypatch):
    engine = SimpleNamespace(network_denied="launcher", completed_streams=0, last_resources={})
    runtime = _MeasuredReleaseRuntime(engine, expected_model="primary-1")

    def unexpected(*_):
        pytest.fail("A different model reached completion.")

    monkeypatch.setattr(MlxRuntime, "complete", unexpected)
    with pytest.raises(RuntimeFailure, match="release_answer_model_changed"):
        runtime.complete("substituted-model", None, 2048)


def test_packaged_egress_canary_qualifies_one_public_get_and_refuses_an_unusable_reply(monkeypatch):
    from atlas_core.egress import Response, UrllibTransport
    from atlas_core.intelligence import RuntimeFailure
    from atlas_core.release_egress import main, verify_packaged_public_egress

    seen = []
    public = lambda _host: ["93.184.216.34"]  # noqa: E731 - fixed public fixture, no real DNS or TLS
    monkeypatch.setattr("atlas_core.web._resolve", public)

    class Fixture(UrllibTransport):
        result = b"<!doctype html><title>Example Domain</title><p>Example Domain</p>"

        def get(self, url, max_bytes, *, address, deadline, still_allowed=None):
            assert url == "https://example.com/" and address == "93.184.216.34"
            seen.append(url)
            if still_allowed is not None:
                still_allowed()
            return Response(200, "text/html", self.result)

    sandboxed = Fixture()
    verify_packaged_public_egress(transport=sandboxed, resolve=public)
    assert seen == ["https://example.com/"]
    assert main(["https://not-on-the-list.invalid/"]) == 2 and len(seen) == 1
    sandboxed.result = b"<title>Unexpected reply</title><p>Not the reserved example page</p>"
    with pytest.raises(RuntimeFailure, match="bad_reply"):
        verify_packaged_public_egress(transport=sandboxed, resolve=public)


def test_release_check_worker_imports_existing_core_and_kit_folders():
    # Regression: a wrong parent index allowed core/kit/src (missing), so the owner's Mac denied the worker kit/src.
    from pathlib import Path

    import atlas_core.release_smoke as release_smoke

    roots = [Path(p) for p in release_smoke._worker_module_roots()]
    assert [p.is_dir() for p in roots] == [True, True]
    assert (roots[1] / "kit" / "__init__.py").is_file() or (roots[1] / "kit").is_dir()


def test_the_install_check_needs_no_running_virus_scanner(monkeypatch):
    from atlas_core import mail_safety

    def down(_data):
        raise mail_safety.ScannerUnavailable("scanner_not_running")

    monkeypatch.setattr(mail_safety, "clamd_scan", down)
    monkeypatch.setattr(mail_safety, "scan_now", REAL_SCAN)
    assert not mail_safety.check_text("The Cedar Pencil invoice total is 38.61 EUR.").usable  # the owner's mail still waits for the scanner
    with mail_safety.own_fixture():
        assert mail_safety.check_text("The Cedar Pencil invoice total is 38.61 EUR.").usable
    assert not mail_safety.check_text("The Cedar Pencil invoice total is 38.61 EUR.").usable
