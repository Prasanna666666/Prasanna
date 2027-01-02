"""UC-006: an owner correction replaces the remembered fact in every later answer context. Synthetic facts only."""

from conftest import KEY, Clock

from atlas_core.memory import MemoryStore

OLD = "Quillfeather synthetic depot code is 1184"
NEW = "Quillfeather synthetic depot code is 7326"


def _store(tmp_path):
    clock = Clock()
    return MemoryStore(tmp_path / "memory.db", KEY, clock, known_source=lambda source_id: source_id == "doc-0001"), clock


def test_later_answer_context_after_a_correction_has_the_corrected_text_and_not_the_old_text(tmp_path):
    store, clock = _store(tmp_path)
    try:
        made = store.remember(OLD, topic="depot code", source={"source_id": "doc-0001", "location": "page 1"})
        clock.advance(60)
        store.correct(made["memory_id"], made["version"], NEW)
        question = "What is the depot code?"
        for accepted in (False, True):
            preview = store.context_preview(question, accepted_task=accepted)
            texts = [item["text"] for item in preview["items"]]
            assert texts == [NEW], (accepted, preview)
            assert "1184" not in repr(preview)
            assert all(not item["history"] for item in preview["items"])
    finally:
        store.close()
