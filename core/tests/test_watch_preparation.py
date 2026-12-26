"""Proactive local drafts require explicit approval of the source rule and cannot write or send."""

from test_domains import DomainWorld

from atlas_core.rules import load_rules
from atlas_core.service import WATCH_REVIEW_QUESTION


def _index(world, core):
    kind = load_rules().document_index_source
    index = core.indexes[kind]
    index.scan()
    index.run(20)
    grant = core.access.grant_id(kind)
    return core.source_watch.polled(kind, index.fingerprints(), index.coverage()["complete"], world.clock(), grant_id=grant)


def test_opt_in_rule_prepares_only_exact_changed_records_and_at_most_once_daily(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        # Keep the fixture narrow so a draft cannot accidentally cite a different source.
        for file in world.docs.iterdir():
            file.unlink()
        (world.docs / "unchanged.txt").write_text("The unchanged balance is 999.00 EUR.")
        kind = load_rules().document_index_source
        world.enable(core, kind)
        assert _index(world, core) == 0
        changed = world.docs / "new.txt"
        changed.write_text("The October rent is 412.30 EUR.")
        assert _index(world, core) == 1
        assert core.tasks.next_work() is None
        core.source_watch.configure({"watcher_id": kind, "prepare_review": True})
        revised = world.docs / "changed.txt"
        revised.write_text("The October rent is 412.30 EUR. This record was added.")
        assert _index(world, core) == 1
        task, background = core.tasks.next_work()
        assert background and core.tasks.objective(task) == WATCH_REVIEW_QUESTION
        saved = core.tasks.checkpoint(task)[1]["watched_review"]
        assert len(saved["refs"]) == 1 and "rent" not in repr(saved)
        (world.docs / "third.txt").write_text("A second change will not make another draft today.")
        assert _index(world, core) == 1
        assert core.tasks.ids_in(("queued",)) == [task]

        index = core.indexes[kind]
        _, permit = core.service._d.policy.decide([kind], world.clock())
        rows = core.service._watch_passages(saved, permit)
        assert len(rows.passages) == 1 and rows.passages[0]["text"] == revised.read_text()
        assert "999.00" not in repr(rows.passages)
        assert index.coverage()["complete"]
        assert not world.runtime.loaded()
        from conftest import request

        world.runtime.current = "rent"
        owner, _ = core.service.submit(request([kind], objective="What is the October rent?", key="warm-owner-question"))
        assert core.tasks.next_work() == (owner["task_id"], False)
        core.service.run(owner["task_id"])
        assert world.runtime.loaded()
        assert core.tasks.next_work() == (task, True)
        outcome = core.service.run(task)
        assert outcome["state"] in {"completed", "partially_completed"}
        answer = core.service.answer_v11(task)
        assert answer["citations"] and all(c["evidence"]["source_id"] in saved["refs"] for c in answer["citations"])
        assert "partial_work" in answer["limitations"]
    finally:
        world.close()


def test_pause_or_revoke_never_reads_or_publishes_pending_preparation(tmp_path, monkeypatch):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        kind = load_rules().document_index_source
        world.enable(core, kind)
        core.source_watch.configure({"watcher_id": kind, "prepare_review": True})
        _index(world, core)
        (world.docs / "changed.txt").write_text("The October rent is 412.30 EUR.")
        _index(world, core)
        task, _ = core.tasks.next_work()
        core.source_watch.configure({"watcher_id": kind, "paused": True})

        def no_read(_):
            raise AssertionError("a paused watcher must no longer read any source for this queued draft")

        monkeypatch.setattr(core.service._d, "watch_fingerprints", no_read)
        result = core.service.run(task)
        assert result["state"] == "failed"
        assert "retrieval_started" not in core.tasks.checkpoint(task)[1]
        core.source_watch.stop(kind, "source_revoked")
        report = core.source_watch.listing()["watchers"]
        assert next(row for row in report if row["watcher_id"] == kind)["prepare_review"] is False
    finally:
        world.close()


def test_changes_beyond_the_draft_limit_are_counted_on_the_watcher_row(tmp_path):
    from atlas_core.source_watch import MAX_PREPARED_ITEMS

    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        for file in world.docs.iterdir():
            file.unlink()
        kind = load_rules().document_index_source
        world.enable(core, kind)
        assert _index(world, core) == 0
        core.source_watch.configure({"watcher_id": kind, "prepare_review": True})
        for n in range(MAX_PREPARED_ITEMS + 2):
            (world.docs / f"batch{n:02d}.txt").write_text(f"Batch record {n} states the total is {100 + n}.00 EUR.")
        assert _index(world, core) == MAX_PREPARED_ITEMS + 2
        row = next(w for w in core.source_watch.listing()["watchers"] if w["watcher_id"] == kind)
        assert row["review_left_out"] == 2
        task, background = core.tasks.next_work()
        assert background and len(core.tasks.checkpoint(task)[1]["watched_review"]["refs"]) == MAX_PREPARED_ITEMS
    finally:
        world.close()


def test_only_a_material_change_is_surfaced_a_touch_or_an_unpermitted_source_is_not(tmp_path):
    """PRD-4-03: an unchanged re-save (new time, same content) surfaces nothing; a real content change surfaces once; a source without a grant is not watched."""
    import os

    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        for file in world.docs.iterdir():
            file.unlink()
        note = world.docs / "note.txt"
        note.write_text("The synthetic insurance renews on 2027-01-15.")
        kind = load_rules().document_index_source
        assert not core.source_watch.due(kind, world.clock())  # nothing is looked at before a grant
        world.enable(core, kind)
        assert _index(world, core) == 0  # the first look only sets the baseline
        stat = note.stat()
        os.utime(note, (stat.st_atime + 3600, stat.st_mtime + 3600))
        assert _index(world, core) == 0  # touched, not changed: not material
        note.write_text("The synthetic insurance renews on 2027-02-15.")
        assert _index(world, core) == 1  # the content changed: surfaced once
        assert _index(world, core) == 0  # and not again
    finally:
        world.close()
