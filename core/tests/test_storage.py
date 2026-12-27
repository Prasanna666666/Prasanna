"""Stage 4, UC-044: usage by category and what disk pressure may and may not do."""

from __future__ import annotations

from pathlib import Path

import pytest

from atlas_core.storage import ACTIONS, GIB, NEVER, pressure_of, report

pytestmark = pytest.mark.criterion(15)


def fake_disk(total, free):
    return lambda path: (total, total - free, free)


def test_usage_is_reported_by_category_and_originals_are_not_counted(tmp_path):
    data = tmp_path / "core"
    (data / "models" / "m").mkdir(parents=True)
    (data / "history").mkdir()
    (data / "tasks.db").write_bytes(b"t" * 100)
    (data / "documents.db").write_bytes(b"d" * 300)
    (data / "mail.db").write_bytes(b"m" * 200)
    (data / "designation.db").write_bytes(b"s" * 50)
    (data / "models" / "m" / "w").write_bytes(b"w" * 1000)
    (data / "history" / "h.db").write_bytes(b"h" * 20)
    (data / "stray.bin").write_bytes(b"x" * 7)
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "b").write_bytes(b"b" * 11)
    r = report(data, backups_dir=backups, budget_bytes=1000, usage=fake_disk(100 * GIB, 60 * GIB))
    assert r.bytes_by_category == {
        "tasks": 100,
        "designation": 50,
        "owner_edits": 0,
        "sensitive_records": 0,
        "action_audit": 0,
        "indexes": 500,
        "models": 1000,
        "history": 20,
        "other": 7,
        "backups": 11,
    }
    assert r.over_budget is True and r.pressure == "ok" and r.actions == ()


def test_a_background_file_disappearing_during_accounting_does_not_break_the_report(tmp_path, monkeypatch):
    models = tmp_path / "models"
    models.mkdir()
    temporary = models / "pending"
    temporary.write_bytes(b"pending")
    (models / "stable").write_bytes(b"stable")
    real_stat = Path.stat

    def stat_then_remove(path, *args, **kwargs):
        info = real_stat(path, *args, **kwargs)
        if path == temporary:
            path.unlink()
        return info

    monkeypatch.setattr(Path, "stat", stat_then_remove)
    used = report(tmp_path, usage=fake_disk(100 * GIB, 50 * GIB))
    assert used.bytes_by_category["models"] == len(b"pendingstable")
    assert not temporary.exists()


def test_every_durable_store_the_core_creates_has_its_own_category_and_only_strays_are_other(tmp_path):
    """ATLAS-OPS-038: owner edits, Finance, Health and the action audit (with their WAL/SHM files) are not counted as 'other'."""
    data = tmp_path / "core"
    data.mkdir()
    sizes = {
        "edits.db": 3,
        "edits.db-wal": 4,
        "finance-records.db": 5,
        "finance-records.db-shm": 6,
        "health-records.db": 7,
        "health-records.db-wal": 8,
        "actions-audit.jsonl": 9,
        "devices.json": 2,
        "stray.log": 1,
    }
    for name, size in sizes.items():
        (data / name).write_bytes(b"x" * size)
    got = report(data, usage=fake_disk(100 * GIB, 60 * GIB)).bytes_by_category
    assert (got["owner_edits"], got["sensitive_records"], got["action_audit"], got["designation"], got["other"]) == (7, 26, 9, 2, 1)


@pytest.mark.parametrize(
    ("free_gib", "total_gib", "level"),
    [
        (60, 100, "ok"),
        (9, 100, "low"),
        (5, 100, "low"),
        (2.5, 100, "critical"),
        (1.5, 100, "critical"),
        (200, 1000, "ok"),
        (50, 1000, "low"),
        (25, 1000, "critical"),
    ],
)
def test_pressure_levels_follow_the_stricter_of_the_fraction_and_the_floor(free_gib, total_gib, level):
    assert pressure_of(int(free_gib * GIB), total_gib * GIB) == level


def test_pressure_can_pause_derived_work_and_warn_but_never_delete_anything():
    for level, actions in ACTIONS.items():
        assert not set(actions) & set(NEVER), level
        assert all(a.startswith(("tell_", "pause_", "defer_", "refuse_")) for a in actions), level
    assert "tell_owner" in ACTIONS["low"] and "pause_index_growth" in ACTIONS["critical"] and ACTIONS["ok"] == ()


def test_a_report_of_an_empty_or_missing_folder_is_zero_not_an_error(tmp_path):
    r = report(tmp_path / "nothing", usage=fake_disk(100 * GIB, 50 * GIB))
    assert sum(r.bytes_by_category.values()) == 0 and r.over_budget is False


def test_a_nearly_full_disk_stops_every_index_from_growing_and_says_so_and_recovery_resumes_it(tmp_path):
    import time

    from test_app import World

    world = World(tmp_path, mail=True)
    state = {"free": 500 * GIB}
    try:
        core = world.build()
        core.config.disk_usage = lambda path: (1000 * GIB, 1000 * GIB - state["free"], state["free"])
        state["free"] = 1 * GIB  # critical: below 3% and below 2 GiB
        core.start()
        world.enable(core, "documents", "mail")
        deadline = time.monotonic() + 10  # wait until both indexes have reported the pause, then check what they hold
        while any(core.indexes[n].coverage()["paused"] != "disk_pressure" for n in ("documents", "mail")) and time.monotonic() < deadline:
            time.sleep(0.01)
        for name in ("documents", "mail"):
            cov = core.indexes[name].coverage()
            assert cov["paused"] == "disk_pressure" and cov["total"] == 0 and cov["complete"] is False  # nothing was taken in, and the pause is visible
        assert world.mailbox.reads == 0
        state["free"] = 800 * GIB  # space is back
        world.wait_indexed(core)
        assert core.indexes["documents"].coverage()["paused"] is None and core.indexes["documents"].coverage()["total"] > 0
    finally:
        world.close()


def test_a_question_queued_during_an_index_slice_runs_before_more_index_work(tmp_path, monkeypatch):
    from test_app import World

    world = World(tmp_path, mail=True)
    try:
        core = world.build()
        core.config.disk_usage = lambda path: (1000 * GIB, 100 * GIB, 900 * GIB)
        world.enable(core, "documents", "mail")
        core.tick()  # make the fixture available to the real task service
        documents, mail = core.indexes["documents"], core.indexes["mail"]
        run_documents, run_mail = documents.run, mail.run
        events = []
        queued = []

        def queue_during_documents(limit, *, yield_to=None):
            if not queued:
                question, scope = world.question("en-total")
                task, _ = core.service.submit(
                    {"objective": question, "source_scope": scope, "budget": {"max_seconds": 120, "max_retries": 1}, "idempotency_key": "during-index-slice"}
                )
                queued.append(task["task_id"])
                events.append("queued")
            run_documents(limit, yield_to=yield_to)

        def observe_mail(limit, *, yield_to=None):
            events.append("mail")
            assert core.tasks.answer(queued[0])["citations"]  # the real question produced a grounded answer before mail resumed
            run_mail(limit, yield_to=yield_to)

        monkeypatch.setattr(documents, "run", queue_during_documents)
        monkeypatch.setattr(mail, "run", observe_mail)
        core.tick()
        assert events == ["queued"]
        core.tick()
        assert events == ["queued", "mail"]
    finally:
        world.close()


def test_low_disk_throttles_index_and_critical_disk_refuses_same_volume_backup_until_recovery(tmp_path, monkeypatch):
    from test_app import World

    available = 50 * GIB
    w = World(tmp_path)
    core = w.build()
    try:
        core.config.disk_usage = lambda path: (1000 * GIB, 1000 * GIB - available, available)
        w.enable(core, "documents")
        observed = []
        docs = core.indexes["documents"]
        real_run = docs.run

        def run(limit, *, yield_to=None):
            observed.append(limit)
            return real_run(limit, yield_to=yield_to)

        monkeypatch.setattr(docs, "run", run)
        dest = tmp_path / "dest"
        dest.mkdir()
        core.tick()
        assert observed == [4]
        assert not core._backup_storage_allows(dest)
        available = GIB
        core.tick()
        assert observed == [4] and docs.coverage()["paused"] == "disk_pressure"
        available = 400 * GIB
        core.tick()
        assert observed == [4, 20] and docs.coverage()["paused"] is None
        assert core._backup_storage_allows(dest)
    finally:
        w.close()
