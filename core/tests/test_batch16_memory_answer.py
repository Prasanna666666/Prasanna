"""UC-006 / UC-007: after an owner correction, the Ask path must use the corrected value and must not quote the old one.

Synthetic facts only. The Ask path reads memory in two places: the task's context preview (`context_preview`, used when the answer context is built) and the
source-priority hint (`context_source_priority`, used to rank already-retrieved passages). Neither may return the superseded text or its history.
"""

from conftest import KEY, Clock

from atlas_core.memory import MemoryStore

OLD = "Batchsixteen synthetic depot code is 1184"
NEW = "Batchsixteen synthetic depot code is 7326"
QUESTION = "What is the batchsixteen depot code?"
SOURCE_ID = "doc-0001"


def _store(tmp_path):
    clock = Clock()
    binding = {SOURCE_ID: ("grant-1", "digest-1")}
    store = MemoryStore(
        tmp_path / "memory.db",
        KEY,
        clock,
        known_source=lambda source_id: source_id == SOURCE_ID,
        source_binding=binding.get,
    )
    return store, clock


def test_ask_path_after_a_correction_uses_the_corrected_value_and_never_the_old_one(tmp_path):
    store, clock = _store(tmp_path)
    try:
        made = store.remember(OLD, topic="batchsixteen depot code", source={"source_id": SOURCE_ID, "location": "page 1"})
        clock.advance(60)
        corrected = store.correct(made["memory_id"], made["version"], NEW)
        assert corrected["version"] == made["version"] + 1

        for accepted in (False, True):
            preview = store.context_preview(QUESTION, accepted_task=accepted)
            texts = [item["text"] for item in preview["items"]]
            assert texts == [NEW], (accepted, preview)
            assert all(not item["history"] for item in preview["items"])
            assert "1184" not in repr(preview)

        # The source-priority hint for the Ask ranking must not revive the superseded source-backed value.
        assert store.context_source_priority(QUESTION, frozenset({SOURCE_ID})) == ()

        # The current-only search used by the task context returns the corrected value only.
        found = store.search("batchsixteen depot code", current_only=True)
        assert [item["text"] for item in found["items"]] == [NEW]
        assert "1184" not in repr(found)
    finally:
        store.close()


def test_correction_then_second_correction_keeps_only_the_latest_value_on_the_ask_path(tmp_path):
    store, clock = _store(tmp_path)
    try:
        made = store.remember(OLD, topic="batchsixteen depot code")
        clock.advance(60)
        first = store.correct(made["memory_id"], made["version"], NEW)
        clock.advance(60)
        third_text = "Batchsixteen synthetic depot code is 5005"
        store.correct(first["memory_id"], first["version"], third_text)

        preview = store.context_preview(QUESTION, accepted_task=True)
        assert [item["text"] for item in preview["items"]] == [third_text]
        assert "1184" not in repr(preview)
        assert "7326" not in repr(preview)
    finally:
        store.close()
