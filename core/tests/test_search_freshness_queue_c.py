"""PRD-Q05 and the freshness half of SRC-02/SRC-04 (PR #8 reviewer queue C): nothing is indexed before the owner consents, and a file that is added,
edited or deleted is reflected by the normal search path (unified search over the document index) after the watcher runs. Synthetic data only."""

from __future__ import annotations

from test_domains import DomainWorld

from atlas_core.unified_search import unified_search

KIND = "documents"
CADENCE_SECONDS = 60 * 60  # longer than every watcher cadence, so each tick is a due look


def _clear_documents(world) -> None:
    for file in world.docs.iterdir():
        file.unlink()


def _find(core, query: str) -> set[str]:
    out = unified_search(query, indexes={KIND: core.indexes[KIND]}, access=core.access)
    return {hit["evidence"]["source_id"] for hit in out["results"]}


def _run_until(core, world, rounds: int = 20) -> None:
    """Give the Core enough due rounds for the watcher to look, index what changed, and settle."""
    for _ in range(rounds):
        core.tick()
        world.clock.advance(CADENCE_SECONDS)


def test_unconsented_source_is_not_indexed_eagerly(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        _clear_documents(world)
        (world.docs / "private.txt").write_text("The unconsented ledger total is 4711.00 EUR.", encoding="utf-8")
        for _ in range(5):
            core.tick()
            world.clock.advance(CADENCE_SECONDS)
        assert core.indexes[KIND].coverage()["total"] == 0
        assert _find(core, "ledger") == set()
    finally:
        world.close()


def test_added_edited_and_deleted_files_are_searchable_after_the_watcher_runs(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        _clear_documents(world)
        (world.docs / "keep.txt").write_text("Alpha quarterly note.", encoding="utf-8")
        (world.docs / "edit.txt").write_text("Alpha draft version.", encoding="utf-8")
        (world.docs / "gone.txt").write_text("Alpha obsolete memo.", encoding="utf-8")
        world.enable(core, KIND)
        _run_until(core, world)
        assert len(_find(core, "alpha")) == 3

        (world.docs / "added.txt").write_text("Bravo arrival notice.", encoding="utf-8")
        (world.docs / "edit.txt").write_text("Charlie revised text.", encoding="utf-8")
        (world.docs / "gone.txt").unlink()
        _run_until(core, world)

        assert len(_find(core, "bravo")) == 1  # the added file is searchable
        assert len(_find(core, "charlie")) == 1  # the edited file shows its new text
        assert len(_find(core, "alpha")) == 1  # the edited file's old text and the deleted file are gone
    finally:
        world.close()


def test_started_core_does_not_index_before_consent(tmp_path):
    import time

    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        _clear_documents(world)
        (world.docs / "private.txt").write_text("The unconsented ledger total is 4711.00 EUR.", encoding="utf-8")
        core.start()  # the real background workers run; nothing has been consented to
        time.sleep(0.5)
        assert core.indexes[KIND].coverage()["total"] == 0
    finally:
        core.close()
        world.close()
