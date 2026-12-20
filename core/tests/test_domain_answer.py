"""G-021 / PRD §10: owner-authorised Finance and Health answers reach the model only through the gate, under a current grant for that domain."""

from datetime import UTC, datetime

import pytest

from atlas_core.domain_answer import answer_domain_question
from atlas_core.errors import CoreError
from atlas_core.gate import ModelAnswer
from atlas_core.values import LanguageIn

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
FINANCE_LINES = ["2026-12-03 Synthetic grocer 42.10 EUR", "2026-12-05 Synthetic rent 900.00 EUR"]


class Model:
    """A synthetic local model: quotes the first passage it is given, or runs a supplied hook first."""

    def __init__(self, hook=None, text=None):
        self.calls = 0
        self.hook = hook
        self.text = text

    def generate(self, context):
        self.calls += 1
        if self.hook is not None:
            self.hook(context)
        context.revalidate()
        (cited,) = context.passages[:1]
        text = self.text if self.text is not None else cited["text"]
        return ModelAnswer(text, ({"evidence": cited["evidence"], "quote": cited["text"]},), LanguageIn(detected="en", requested="en", confidence=0.9))


def clock():
    return NOW


def test_granted_finance_question_is_answered_with_a_checked_citation():
    grants = {"finance": "finance-1"}
    model = Model()
    envelope = answer_domain_question("finance", FINANCE_LINES, "What was the rent?", grants.get, model, clock)
    assert model.calls == 1
    assert envelope["citations"], envelope
    assert all(c["evidence"]["source_type"] == "finance" for c in envelope["citations"])


def test_no_finance_grant_means_source_denied_and_the_model_is_never_called():
    model = Model()
    with pytest.raises(CoreError) as refused:
        answer_domain_question("finance", FINANCE_LINES, "What was the rent?", {}.get, model, clock)
    assert refused.value.args[0] == "source_denied"
    assert model.calls == 0


def test_a_health_grant_never_opens_finance():
    grants = {"health": "health-1"}
    model = Model()
    with pytest.raises(CoreError) as refused:
        answer_domain_question("finance", FINANCE_LINES, "What was the rent?", grants.get, model, clock)
    assert refused.value.args[0] == "source_denied"
    assert model.calls == 0


def test_a_grant_revoked_while_the_model_runs_stops_the_answer():
    grants = {"finance": "finance-1"}

    def revoke(context):
        grants.pop("finance")

    model = Model(hook=revoke)
    with pytest.raises(CoreError) as refused:
        answer_domain_question("finance", FINANCE_LINES, "What was the rent?", grants.get, model, clock)
    assert refused.value.args[0] == "source_denied"


def test_a_claim_the_sources_do_not_support_is_withheld():
    grants = {"health": "health-1"}
    model = Model(text="Your resting heart rate was 41 bpm last week.")
    lines = ["2026-12-10 Synthetic resting heart rate 58 bpm"]
    envelope = answer_domain_question("health", lines, "What was my resting heart rate?", grants.get, model, clock)
    assert "41 bpm" not in envelope["answer"]


def test_unknown_or_non_restricted_domain_is_refused_before_any_model_call():
    model = Model()
    with pytest.raises(CoreError) as refused:
        answer_domain_question("documents", FINANCE_LINES, "What was the rent?", {"documents": "d"}.get, model, clock)
    assert refused.value.args[0] == "invalid_request"
    assert model.calls == 0


def test_lines_beyond_the_answer_window_are_disclosed_as_truncated_not_silently_dropped():
    lines = [f"2026-12-{(n % 28) + 1:02d} Synthetic item {n} 1.00 EUR" for n in range(230)]
    envelope = answer_domain_question("finance", lines, "What was the rent?", {"finance": "finance-1"}.get, Model(), clock)
    assert "context_truncated" in envelope["limitations"]


def test_a_very_long_line_is_disclosed_as_truncated_too():
    envelope = answer_domain_question("finance", ["2026-12-03 " + "x" * 600], "What was the rent?", {"finance": "finance-1"}.get, Model(), clock)
    assert "context_truncated" in envelope["limitations"]


def test_the_owner_route_answers_a_granted_domain_and_refuses_when_the_grant_ends(tmp_path, caplog):
    import json

    from core_factory import build_config
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_client import RunScripted
    from test_domains import FINANCE

    from atlas_core.api import Request
    from atlas_core.app import Core
    from atlas_core.identity import ClientRegistry, sign_request
    from atlas_core.models import ModelStore
    from atlas_core.records import InMemoryRecords

    owner, phone = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    registry = ClientRegistry()
    registry.register("desktop-owner", owner.public_key(), owner=True)
    registry.register("paired-phone", phone.public_key(), owner=False)
    c = build_config(tmp_path / "atlas", tmp_path / "private.sock", None)
    c.clients = registry
    c.records = {"finance": (InMemoryRecords("finance", FINANCE[:1]), "f" * 40)}
    c.os_permissions.set("finance", "granted")
    c.runtime = RunScripted({"rent": {"mode": "honest_all", "lang": "en", "answer": "The rent was 900.00 EUR.", "quotes": ["900.00"]}})
    c.runtime.current = "rent"
    weights = c.data_dir / "models" / "primary-1"
    weights.mkdir(parents=True)
    (weights / "w.safetensors").write_bytes(b"w")
    ModelStore(weights.parent, c.manifest, c.model_record_key).import_model("primary-1")
    core = Core(c)

    def call(method, route, payload, signer=owner, client="desktop-owner", version="1.1"):
        data = json.dumps(payload).encode()
        headers = sign_request(signer, client, method, route, data, c.clock(), version=version)
        return core.api.handle(Request(method, route, headers, data))

    body = {"domain": "finance", "question": "What was the rent?", "lines": FINANCE_LINES}
    path = "/v1/domain/ask"
    try:
        assert call("POST", "/v1/consent", {"sources": ["finance"]}).status == 201
        assert call("POST", path, body, phone, "paired-phone").status == 403
        assert call("POST", path, body, version="1.0").status == 404
        assert call("POST", path, body | {"domain": "health"}).status == 403
        assert call("POST", path, body | {"lines": []}).status == 400
        response = call("POST", path, body)
        assert response.status == 200, response.body
        result = json.loads(response.for_delivery().body)
        assert result["citations"] and all(c["evidence"]["source_type"] == "finance" for c in result["citations"])
        core.designation.withdraw("finance", "fixture-withdrawal")
        refused = response.for_delivery()
        assert refused.status == 403 and b"900.00" not in refused.body
        assert call("POST", path, body).status == 403
        assert not core.tasks.ids_in(("queued", "running", "completed", "failed", "cancelled", "expired"))  # nothing saved as a task
        assert "What was the rent?" not in caplog.text and "900.00" not in caplog.text  # the question and the records are never logged
    finally:
        assert core.close()


def test_finance_and_health_are_kept_in_separate_stores_with_their_own_keys(tmp_path):
    from core_factory import build_config
    from test_domains import FINANCE, HEALTH

    from atlas_core.app import Core
    from atlas_core.records import InMemoryRecords

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from atlas_core.identity import ClientRegistry

    registry = ClientRegistry()
    registry.register("desktop-owner", Ed25519PrivateKey.generate().public_key(), owner=True)
    c = build_config(tmp_path / "atlas", tmp_path / "private.sock", None)
    c.clients = registry
    c.records = {
        "finance": (InMemoryRecords("finance", FINANCE[:1]), "f" * 40),
        "health": (InMemoryRecords("health", HEALTH[:1]), "h" * 40),
    }
    core = Core(c)
    try:
        assert set(core.indexes) == {"finance", "health"}
        assert (c.data_dir / "finance.db").exists() and (c.data_dir / "health.db").exists()
        assert (c.data_dir / "finance.db").read_bytes() != (c.data_dir / "health.db").read_bytes()
    finally:
        assert core.close()
