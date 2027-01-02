"""Sourced memories preserve provenance without claiming a replacement record or grant is the original."""

import pytest
from test_first_use_workflow import _api
from test_memory import MemoryWorld


@pytest.mark.parametrize("change", ["edit", "regrant"])
def test_exact_source_binding_hides_saved_and_corrected_facts_after_source_changes(tmp_path, change):
    world = MemoryWorld(tmp_path)
    document = world.docs / "memory-fixture.txt"
    document.write_text("Jasmine cabinet fixture: the original label is blue.", encoding="utf-8")
    core = world.build()

    def index_documents():
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass

    try:
        world.enable(core, "documents")
        index_documents()
        signed = _api(world, core)
        search = "/v1/memory/search"
        (match,) = signed("POST", "/v1/library/search", {"query": "Jasmine cabinet", "scope": ["documents"]})["results"]
        source_id = match["source_id"]
        created = signed(
            "POST",
            "/v1/memory/remember",
            {"text": "The Jasmine cabinet label is blue.", "source": {"source_id": source_id}},
            status=201,
        )
        identity = created["memory_id"]
        assert created["provenance"] == {"kind": "source", "source_id": source_id}
        corrected = signed("POST", "/v1/memory/correct", {"memory_id": identity, "expected_version": 1, "text": "The Jasmine cabinet label is amber."})
        assert corrected["history"][0]["provenance"] == created["provenance"]
        assert len(signed("POST", search, {"query": "Jasmine", "current_only": True})["items"]) == 1

        if change == "edit":
            document.write_text("Jasmine cabinet fixture: the replacement label is green.", encoding="utf-8")
        else:
            core.designation.withdraw("documents", "fixture-memory-original-grant-ended")
            world.enable(core, "documents")
        index_documents()
        assert signed("POST", "/v1/memory/search", {"query": "Jasmine", "current_only": True})["items"] == []
        assert signed("POST", "/v1/memory/search", {"query": ""})["items"] == []
        preview = signed("POST", "/v1/memory/privacy-preview", {"source_id": source_id})
        assert preview["memory_ids"] == [identity]
        assert "Jasmine" not in repr(preview)
    finally:
        world.close()


def test_legacy_unbound_facts_stay_deletable_without_becoming_current(tmp_path):
    from conftest import KEY

    from atlas_core.memory import MemoryStore

    path = tmp_path / "memory.db"
    legacy = MemoryStore(path, KEY, known_source=lambda _: True)
    try:
        record = legacy.remember("Private older unbound fact", source={"source_id": "fixture-linked-source"})
    finally:
        legacy.close()

    modern = MemoryStore(path, KEY, source_binding=lambda _: ("current-grant", "a" * 64))
    try:
        assert modern.search()["items"] == []
        preview = modern.privacy_matches("fixture-linked-source")
        assert preview["memory_ids"] == [record["memory_id"]]
        assert "Private older" not in repr(preview)
        assert modern.delete([record["memory_id"]])["deleted"] == [record["memory_id"]]
    finally:
        modern.close()
