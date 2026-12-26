"""Guardrails on what the model can ask for. The model can only call the listed read-only skills, and its chat plan can only name sources
the owner permits. Synthetic data only. These tests run without any installed model."""

from __future__ import annotations

import json

import pytest

from atlas_core import chat_plan, skill_registry, skills

READ_ONLY_SKILLS = {"compute-total", "read-passage", "search-sources"}
WRITE_LIKE = ["send-mail", "delete-document", "upload-file", "post-message", "book-trip", "control-device"]


def _bundle() -> skills.Bundle:
    return skills.load()


def test_the_model_has_exactly_the_three_read_only_skills():
    names = {doc.path.removeprefix("skills/").removesuffix("/SKILL.md") for doc in _bundle().skills}
    assert names == READ_ONLY_SKILLS


@pytest.mark.parametrize("name", WRITE_LIKE)
def test_a_model_call_to_a_write_or_send_skill_is_refused_and_nothing_runs(name):
    text = json.dumps({"skill": name, "args": {}})
    with pytest.raises(skill_registry.CallRefused):
        skill_registry.parse(text, _bundle())


def test_a_model_call_with_extra_arguments_is_refused():
    text = json.dumps({"skill": "search-sources", "args": {"query": "boiler", "send_to": "someone@example.invalid"}})
    with pytest.raises(skill_registry.CallRefused):
        skill_registry.parse(text, _bundle())


PERMITTED = frozenset({"documents", "mail"})


@pytest.mark.parametrize("source", ["photos", "send", "finance", "web"])
def test_a_plan_naming_a_source_the_owner_does_not_permit_is_rejected_whole(source):
    text = json.dumps({"lookups": [{"source": source, "query": "boiler repair"}]})
    plan = chat_plan.validate(text, PERMITTED, "boiler repair cost")
    assert plan.proposed is False and plan.reason == "source_not_permitted"
    assert plan.queries == {"documents": "boiler repair cost", "mail": "boiler repair cost"}


def test_a_plan_with_extra_fields_is_rejected_whole():
    text = json.dumps({"lookups": [{"source": "mail", "query": "boiler", "action": "send"}]})
    plan = chat_plan.validate(text, PERMITTED, "boiler")
    assert plan.proposed is False and plan.reason == "bad_entry"


def test_public_web_is_denied_on_a_fresh_install_and_cannot_be_designated_yet(tmp_path):
    from test_designation import Env

    env = Env(tmp_path)
    assert env.access.permitted("public_web") is False
    assert "public_web" not in env.store.designable()


def test_public_web_is_offered_only_when_a_search_service_is_configured(tmp_path):
    from test_designation import Env

    env = Env(tmp_path)
    assert "public_web" not in env.store.designable()
    env.store.allow_adapter_types(["public_web"])
    assert "public_web" in env.store.designable()


def test_public_web_is_granted_by_the_owners_consent_alone_and_denied_after_revocation(tmp_path):
    from test_designation import Env

    env = Env(tmp_path)
    env.store.allow_adapter_types(["public_web"])
    env.enable("public_web")
    # the grant is recorded, but no chat may read or claim to search public web until its reader exists (step 3)
    assert env.access.permitted("public_web") is False
    assert env.access.grant_id("public_web") is not None
    env.store.revoke("public_web", "owner_revoked")
    assert env.access.permitted("public_web") is False
