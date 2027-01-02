"""The Mac app's first-run default grant (documents, finance, health) must be accepted by the Core, one POST per source where needed.

The Core's consent POST is all-or-nothing: one source that is not designable refuses the whole request. On the Mac host Finance and
Health are held back until a restore drill has passed (G-O05, host.py require_restore_drill). These tests pin that behaviour and the
default set the Mac app asks for (WorkspaceModel.defaultSources). Synthetic data only; the OS provider is a deterministic fake."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import KEY, Clock

from atlas_core.access import GRANTED, FakeOSPermissions, SourceAccess
from atlas_core.designation import DesignationError, DesignationStore, InMemoryAnchor, OnboardingDecision
from atlas_core.rules import load_rules

# Must match WorkspaceModel.defaultSources in native/macos/Sources/AtlasMacUI/WorkspaceModel.swift.
MAC_DEFAULT_SOURCES = ["documents", "finance", "health"]


class Env:
    def __init__(self, folder: Path) -> None:
        self.clock = Clock()
        self.store = DesignationStore(folder / "designation.db", KEY, self.clock, anchor=InMemoryAnchor())
        self.os = FakeOSPermissions(self.clock)
        self.access = SourceAccess(self.store, self.os, self.clock)
        self.n = 0

    def rid(self) -> str:
        self.n += 1
        return f"default-request-{self.n:06d}"

    def enable(self, *types: str) -> dict[str, list[str]]:
        return self.store.apply(OnboardingDecision(enable=frozenset(types)), self.rid())


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_the_mac_default_set_is_known_non_account_bound_and_designable_once_the_adapters_are_configured(env):
    rules = load_rules()
    for source in MAC_DEFAULT_SOURCES:
        assert source in rules.raw["source_types"], source
        assert source not in rules.account_bound_sources, source
        assert rules.deferred_to(source) is None, source
    env.store.allow_adapter_types(["finance", "health"])  # the Mac host, restore drill passed
    assert set(MAC_DEFAULT_SOURCES) <= set(env.store.designable())


def test_with_the_drill_passed_one_request_grants_every_default_source_and_the_restricted_ones_need_no_os_permission(env):
    env.store.allow_adapter_types(["documents", "finance", "health"])
    env.os.set("documents", GRANTED)
    env.enable(*MAC_DEFAULT_SOURCES)
    for source in MAC_DEFAULT_SOURCES:
        assert env.store.lifecycle(source) == "enabled", source
        assert env.access.permitted(source) is True, source
    assert env.access.consent_state()["grants"] and all(not g["revoked"] for g in env.access.consent_state()["grants"])


def test_while_finance_and_health_are_held_back_the_whole_default_request_is_refused_so_documents_is_asked_alone(env):
    env.store.allow_adapter_types(["documents"])  # the Mac host before a restore drill has passed
    with pytest.raises(DesignationError):
        env.enable(*MAC_DEFAULT_SOURCES)
    assert env.store.lifecycle("documents") == "not_configured"  # a refused request grants nothing, documents included
    env.enable("documents")  # the app's per-source fallback: documents on its own is accepted
    assert env.store.lifecycle("documents") == "enabled"
    assert env.store.lifecycle("finance") == "not_configured" and env.store.lifecycle("health") == "not_configured"
