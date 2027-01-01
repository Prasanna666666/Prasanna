"""UC-039 (folder-arrival watcher) and UC-L26 (search coverage: per-source newest indexed item, unspaced-language retrieval). Synthetic files only."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest
from conftest import KEY
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import World
from test_consent_api import OWNER, owner

from atlas_core import contracts
from atlas_core.consent import ConsentService
from atlas_core.documents import Change, DocumentIndex, Found, diff_snapshot, iso_utc, source_id_for
from atlas_core.evidence import resolve
from atlas_core.policy import PermissionRevoked

T0 = 1_790_000_000.0


class Toggle:
    """A grant that the test can withdraw at any moment."""

    def __init__(self) -> None:
        self.on = True

    def permitted(self, source_type: str) -> bool:
        return self.on

    def grant_id(self, source_type: str) -> str | None:
        return source_type if self.permitted(source_type) else None

    def retain_granted(self, observed: dict[str, str]) -> set[str]:
        return {source for source, grant in observed.items() if self.grant_id(source) == grant}


class Crash(Exception):
    pass


def put(root: Path, name: str, text: str, stamp: float) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.utime(path, (stamp, stamp))


def open_index(tmp_path: Path, access: Toggle | None = None) -> DocumentIndex:
    (tmp_path / "docs").mkdir(exist_ok=True)
    return DocumentIndex(tmp_path / "index.db", KEY, tmp_path / "docs", "documents", access=access or Toggle())


def drain(index: DocumentIndex, rounds: int = 100) -> None:
    for _ in range(rounds):
        index.apply_arrivals(10)
        index.run(10)
        if index.arrivals_queued() == 0 and index.coverage()["pending"] == 0:
            return
    raise AssertionError("the watcher did not settle")


def applied(index: DocumentIndex) -> int:
    with index._lock:
        return int(index._meta("arrivals_applied", "0"))


def found(index: DocumentIndex, query: str) -> list[str]:
    return [p["text"] for p in index.search("documents", query)]


# ---- UC-039: incremental arrivals, durable cursor, restart replay ---------------------------------------------------------------------------------
def test_new_changed_and_removed_files_are_journalled_once_and_applied_incrementally(tmp_path):
    index = open_index(tmp_path)
    root = tmp_path / "docs"
    put(root, "a.txt", "alpha ledger ARRIVAL-SENTINEL-1", T0)
    put(root, "b.txt", "bravo ledger", T0 + 1)
    assert index.detect_arrivals() == 2 and index.detect_arrivals() == 0  # the same files are never journalled twice
    drain(index)
    assert found(index, "alpha") == ["alpha ledger ARRIVAL-SENTINEL-1"] and applied(index) == 2
    put(root, "a.txt", "alpha changed text", T0 + 5)
    (root / "b.txt").unlink()
    put(root, "c/new.md", "charlie arrived", T0 + 6)
    changes = index.watch_arrivals(10)
    assert changes == {"detected": 3, "applied": 3}
    drain(index)
    assert found(index, "alpha") == ["alpha changed text"] and found(index, "bravo") == [] and found(index, "charlie") == ["charlie arrived"]
    assert applied(index) == 5 and index.arrivals_queued() == 0 and index.coverage()["complete"]
    index.close()


def test_arrivals_missed_while_stopped_are_replayed_exactly_once_after_a_restart(tmp_path):
    index = open_index(tmp_path)
    root = tmp_path / "docs"
    put(root, "a.txt", "alpha first", T0)
    index.watch_arrivals()
    drain(index)
    index.close()  # Atlas is stopped; meanwhile files arrive, change and go
    put(root, "late.txt", "delta arrived while stopped", T0 + 10)
    put(root, "a.txt", "alpha edited while stopped", T0 + 11)
    index = open_index(tmp_path)
    assert index.detect_arrivals() == 2  # noticed on the first look after the restart
    assert index.coverage()["scan_complete"] is False  # noticed but not yet applied: never reported as up to date
    index.close()  # stopped again before any of it was applied
    index = open_index(tmp_path)
    assert index.detect_arrivals() == 0 and index.arrivals_queued() == 2  # the journal survived; the look does not record them again
    assert index.apply_arrivals() == 2 and index.apply_arrivals() == 0  # replayed once, then nothing
    drain(index)
    assert found(index, "delta") == ["delta arrived while stopped"] and found(index, "alpha") == ["alpha edited while stopped"]
    assert applied(index) == 3
    index.close()


def test_a_crash_mid_application_rolls_that_entry_back_and_the_restart_applies_each_entry_once(tmp_path):
    index = open_index(tmp_path)
    root = tmp_path / "docs"
    for n in range(4):
        put(root, f"f{n}.txt", f"echo{n} text", T0 + n)
    assert index.detect_arrivals() == 4
    seen = {"n": 0}

    def crash_on_third(name: str) -> None:
        if name == "arrival:mid_commit":
            seen["n"] += 1
            if seen["n"] == 3:
                raise Crash

    index.hook = crash_on_third
    with pytest.raises(Crash):
        index.apply_arrivals()
    assert applied(index) == 2 and index.arrivals_queued() == 2  # the third entry rolled back whole: cursor, journal and document together
    index.close()
    index = open_index(tmp_path)
    assert index.apply_arrivals() == 2 and applied(index) == 4 and index.arrivals_queued() == 0
    drain(index)
    assert sorted(t for n in range(4) for t in found(index, f"echo{n}")) == [f"echo{n} text" for n in range(4)]
    index.close()


def test_a_crash_while_recording_records_nothing_and_the_next_look_records_each_change_once(tmp_path):
    index = open_index(tmp_path)
    put(tmp_path / "docs", "a.txt", "foxtrot", T0)

    def crash(name: str) -> None:
        if name == "arrival:recorded":
            raise Crash

    index.hook = crash
    with pytest.raises(Crash):
        index.detect_arrivals()
    index.hook = None
    assert index.arrivals_queued() == 0  # nothing half-recorded
    assert index.detect_arrivals() == 1 and index.detect_arrivals() == 0
    index.close()


def test_revocation_stops_the_watcher_before_anything_is_listed_or_read(tmp_path, monkeypatch):
    access = Toggle()
    index = open_index(tmp_path, access)
    root = tmp_path / "docs"
    put(root, "a.txt", "golf one", T0)
    put(root, "b.txt", "golf two", T0 + 1)
    index.detect_arrivals()
    touched: list[str] = []
    real_listing, real_read = index.scanner._listing, index.scanner.read
    monkeypatch.setattr(index.scanner, "_listing", lambda parts: touched.append("list") or real_listing(parts))
    monkeypatch.setattr(index.scanner, "read", lambda rel: touched.append("read") or real_read(rel))

    def withdraw_after_first(name: str) -> None:
        if name == "arrival:before" and applied(index) == 1:
            access.on = False  # withdrawn between two entries of one batch

    index.hook = withdraw_after_first
    with pytest.raises(PermissionRevoked):
        index.apply_arrivals()
    assert applied(index) == 1 and index.arrivals_queued() == 1  # the second entry was not applied
    index.hook = None
    for step in (index.detect_arrivals, index.apply_arrivals, index.watch_arrivals, lambda: index.run(5)):
        with pytest.raises(PermissionRevoked):
            step()
    assert touched == []  # no listing and no file read once withdrawn
    index.purge()  # what a revocation triggers
    assert index.arrivals_queued() == 0 and index._conn.execute("SELECT count(*) FROM watch_snapshot").fetchone()[0] == 0
    index.close()


def test_a_burst_is_taken_in_bounded_batches_and_a_question_is_answered_while_a_batch_is_held(tmp_path):
    index = open_index(tmp_path)
    root = tmp_path / "docs"
    put(root, "old.txt", "hotel answer kept", T0)
    index.watch_arrivals()
    drain(index)
    for n in range(300):
        put(root, f"burst/{n:03}.txt", f"india burst {n}", T0 + 100 + n)
    assert index.detect_arrivals() == 300
    assert index.apply_arrivals(50) == 50 and index.arrivals_queued() == 250  # a bounded batch, never the whole burst
    assert index.run(20)["indexed_now"] == 20  # and a bounded indexing slice
    held, release = threading.Event(), threading.Event()

    def hold(name: str) -> None:
        if name == "arrival:before" and not held.is_set():
            held.set()
            release.wait(10)

    index.hook = hold
    worker = threading.Thread(target=index.apply_arrivals, args=(50,))
    worker.start()
    assert held.wait(10)
    answer: list[list[str]] = []
    asker = threading.Thread(target=lambda: answer.append(found(index, "hotel")))
    asker.start()
    asker.join(5)
    assert answer == [["hotel answer kept"]]  # the foreground question was answered while the background batch was held
    release.set()
    worker.join(10)
    index.hook = None
    drain(index, rounds=200)
    assert index.coverage()["searched"] == 301 and applied(index) == 301
    index.close()


def test_an_unsupported_arrival_is_reported_by_reason_and_never_read(tmp_path, monkeypatch):
    index = open_index(tmp_path)
    put(tmp_path / "docs", "scan.xyz", "juliet", T0)
    reads: list[str] = []
    real_read = index.scanner.read
    monkeypatch.setattr(index.scanner, "read", lambda rel: reads.append(rel) or real_read(rel))
    index.watch_arrivals()
    drain(index)
    items, more = index.unreadable()
    assert [(i["file_id"], i["reason_code"]) for i in items] == [(source_id_for("scan.xyz"), "unsupported_format")] and not more
    assert reads == [] and index.coverage()["unsupported"] == 1 and not index.coverage()["complete"]
    index.close()


def test_removals_are_never_inferred_from_a_cut_off_or_partly_unreadable_listing():
    known = {"a.txt": (1, T0, "file"), "sub/b.txt": (1, T0, "file"), "c.txt": (1, T0, "file")}
    listed = [Found("a.txt", 1, T0, "file")]
    assert diff_snapshot(known, listed, cut_off=True) == [
        Change("c.txt", "withheld", 1, T0, "unobserved"),
        Change("sub/b.txt", "withheld", 1, T0, "unobserved"),
    ]
    partial = [*listed, Found("sub", 0, None, "unreadable_directory")]
    assert diff_snapshot(known, partial, cut_off=False) == [
        Change("sub", "added", 0, None, "unreadable_directory"),
        Change("c.txt", "removed", 0, None, "file"),
        Change("sub/b.txt", "withheld", 1, T0, "unobserved"),
    ]
    blind = diff_snapshot(known, [Found(".", 0, None, "unreadable_directory")], cut_off=False)
    assert blind[0] == Change(".", "added", 0, None, "unreadable_directory")
    assert len(blind) == 4 and all(change.change == "withheld" for change in blind[1:])


# ---- UC-L26: unspaced-language retrieval ----------------------------------------------------------------------------------------------------------
def test_a_japanese_question_finds_its_japanese_passage_including_one_character_words_and_width_variants(tmp_path):
    index = open_index(tmp_path)
    root = tmp_path / "docs"
    put(root, "請求.txt", "請求書 2026年3月\n\n支払総額は5800円です。\n\n猫の本を買った。", T0)
    put(root, "other.txt", "An English note about the weather.", T0 + 1)
    put(root, "kana.txt", "ｶﾀｶﾅ表記のメモ ＰＤＦ版", T0 + 2)
    index.watch_arrivals()
    drain(index)
    total = list(index.search("documents", "支払総額はいくらですか"))
    # the best file first; search returns the text around the match (DECISIONS 60) as one exact, citable stretch
    assert "支払総額は5800円です。" in total[0]["text"] and resolve(total[0]["evidence"], index) == total[0]["text"]
    for one in ("猫", "本"):  # a one-character word, found in that file and in no other
        [passage] = list(index.search("documents", one))
        assert "猫の本を買った。" in passage["text"] and resolve(passage["evidence"], index) == passage["text"]
    assert found(index, "カタカナ") == ["ｶﾀｶﾅ表記のメモ ＰＤＦ版"]  # half-width katakana matched in its ordinary form
    assert found(index, "pdf") == ["ｶﾀｶﾅ表記のメモ ＰＤＦ版"]  # full-width Latin matched as ordinary letters
    assert found(index, "犬") == []  # a character that is not there is not found
    index.close()


# ---- UC-L26: the index status reports each source's own newest indexed item ---------------------------------------------------------------------------
class _Report:
    def __init__(self, newest_ts, searched=1, total=1, pending=0, failed=None):
        self.value = {
            "searched": searched,
            "total": total,
            "pending": pending,
            "scan_complete": True,
            "paused": None,
            "failed_reasons": failed or {},
            "newest_ts": newest_ts,
        }

    def coverage(self):
        return self.value


def test_the_index_status_reports_each_permitted_sources_own_newest_item_and_state():
    access = Toggle()
    status = ConsentService(
        None, access, {"mail": _Report(T0 + 50), "documents": _Report(T0, searched=2, total=3, failed={"corrupt": 1}), "notes": _Report(None, 0, 2, 2)}
    ).index_status()
    contracts.validate("IndexStatus", status, "1.1")
    assert status["newest_indexed"] == iso_utc(T0 + 50)
    assert status["sources"] == [
        {"source_type": "documents", "state": "needs_attention", "indexed": 2, "total": 3, "pending": 0, "newest_indexed": iso_utc(T0)},
        {"source_type": "mail", "state": "idle", "indexed": 1, "total": 1, "pending": 0, "newest_indexed": iso_utc(T0 + 50)},
        {"source_type": "notes", "state": "building", "indexed": 0, "total": 2, "pending": 2, "newest_indexed": None},  # nothing indexed: null, never borrowed
    ]
    access.on = False
    withdrawn = ConsentService(None, access, {"documents": _Report(T0)}).index_status()
    assert withdrawn["sources"] == [] and withdrawn["newest_indexed"] is None


def test_the_signed_index_status_carries_the_real_newest_indexed_time_of_each_source(tmp_path):
    w = World(tmp_path, mail=True)
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register(OWNER, w.owner_key.public_key(), owner=True)
    try:
        core = w.build()
        core.start()
        w.os.set("documents", "granted")
        w.os.set("mail", "granted")
        state = owner(w).enable(["documents", "mail"])
        core.consent.request_index_run()  # PRD-Q05: the owner's explicit "Index now" opt-in
        w.wait_indexed(core, "documents")
        w.wait_indexed(core, "mail")
        status = owner(w).index_status()
        contracts.validate("IndexStatus", status, "1.1")
        per = {s["source_type"]: s for s in status["sources"]}
        assert set(per) == {"documents", "mail"}
        for name in ("documents", "mail"):
            own = core.indexes[name].coverage()["newest_ts"]
            assert own is not None and per[name]["newest_indexed"] == iso_utc(own) and per[name]["indexed"] == core.indexes[name].coverage()["searched"]
        newest_file = max(p.stat().st_mtime for p in w.docs.rglob("*") if p.is_file())
        assert per["documents"]["newest_indexed"] == iso_utc(newest_file)  # the newest document's own modification time
        mail_grant = next(g["grant_id"] for g in state["grants"] if g["source_type"] == "mail")
        owner(w).withdraw(mail_grant)
        after = owner(w).index_status()
        assert [s["source_type"] for s in after["sources"]] == ["documents"]  # a withdrawn source is not described at all
    finally:
        w.close()


def test_background_limited_snapshot_withholds_previous_index_and_restores_it_once_seen(tmp_path):
    index = open_index(tmp_path)
    root = tmp_path / "docs"
    put(root, "first.txt", "maple receipt", T0)
    put(root, "last.txt", "amber invoice", T0 + 1)
    index.scan()
    index.run()
    assert index.coverage()["complete"] and found(index, "amber")
    index.scanner._max_files = 1
    assert index.detect_arrivals() == 1
    assert index.detect_arrivals() == 0  # its unobserved event is journaled exactly once
    assert index.apply_arrivals() == 1
    progress = index.coverage()
    assert (progress["coverage_limited"], progress["complete"], progress["searched"], progress["total"]) == (True, False, 1, 1)
    assert found(index, "amber") == [] and (root / "last.txt").read_text() == "amber invoice"
    index.close()
    index = open_index(tmp_path)
    index.scanner._max_files = 1
    assert index.detect_arrivals() == 0 and not found(index, "amber")
    index.scanner._max_files = 10
    assert index.detect_arrivals() == 1
    drain(index)
    assert index.coverage()["complete"] and found(index, "amber")
    index.close()
