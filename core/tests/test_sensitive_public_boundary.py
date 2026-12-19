"""Sensitive tasks never send a public query; a standalone owner query opens no task data."""

from dataclasses import replace

import pytest
from conftest import World, grant, request
from test_egress import FakeTransport, gateway

from atlas_core.errors import CoreError
from atlas_core.service import ResearchGate


@pytest.mark.parametrize("scope", [("mail",), ("contacts",), ("photos",), ("health",), ("finance",)])
def test_sensitive_scope_blocks_even_an_unrelated_query_before_network(tmp_path, scope):
    world = World(tmp_path, [grant(scope[0])])
    transport = FakeTransport()
    world.service._d.research = ResearchGate(gateway(transport), enabled=True, synthetic_task_research=True)
    task = world.run_new(request(list(scope)))["task_id"]
    with pytest.raises(CoreError, match="forbidden"):
        world.service.research(task, "museum opening hours Amsterdam")
    assert transport.calls == []
    world.service.public_only_search("museum opening hours Amsterdam")
    assert len(transport.calls) == 1


def test_high_item_label_overrides_even_when_documents_are_usually_medium(tmp_path):
    world = World(tmp_path, [grant("documents")])
    world.sources.sources = {identity: replace(row, sensitivity="high") for identity, row in world.sources.sources.items()}
    transport = FakeTransport()
    world.service._d.research = ResearchGate(gateway(transport), enabled=True, synthetic_task_research=True)
    task = world.run_new(request())["task_id"]
    assert world.store.checkpoint(task)[1]["passages"]
    with pytest.raises(CoreError, match="forbidden"):
        world.service.research(task, "museum opening hours Amsterdam")
    assert transport.calls == []
