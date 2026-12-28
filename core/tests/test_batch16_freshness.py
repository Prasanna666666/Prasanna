"""DOC-03 and PRD-Q05 (batch 16): an edited document is read again at the next search, so its new text is searchable as soon as the edit is saved,
without waiting for maintenance. A file that was never indexed is still not indexed by a search (no automatic indexing). Synthetic data only."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from conftest import KEY

from atlas_core.access import AllowAll
from atlas_core.documents import DocumentIndex


def _index(tmp_path: Path, files: dict[str, str]) -> DocumentIndex:
    root = tmp_path / "docs"
    root.mkdir(exist_ok=True)
    for name, content in files.items():
        (root / name).write_text(content, encoding="utf-8")
    return DocumentIndex(tmp_path / "index.db", KEY, root, "documents", access=AllowAll())


def _settle(index: DocumentIndex) -> None:
    index.scan()
    for _ in range(50):
        if index.run(5)["pending"] == 0:
            break


def _hits(index: DocumentIndex, query: str) -> list[dict[str, Any]]:
    return list(index.search("documents", query))


def _touch_newer(path: Path, text: str) -> None:
    """Rewrite a file with new content and a later modification time, so the change is visible to a stat."""
    path.write_text(text, encoding="utf-8")
    stamp = os.stat(path).st_mtime + 10
    os.utime(path, (stamp, stamp))


@pytest.mark.xfail(
    strict=True, reason="DOC-03 open: a search-time re-read broke 5 document, eval and threshold tests; reverted pending a design that keeps them green"
)
def test_edited_document_is_searchable_at_once_without_maintenance(tmp_path):
    index = _index(tmp_path, {"edit.txt": "Alpha draft version."})
    try:
        _settle(index)
        assert len(_hits(index, "alpha")) == 1

        _touch_newer(index.scanner.root / "edit.txt", "Charlie revised text.")
        # no scan, no run: the edit alone must be visible to the next search
        assert len(_hits(index, "charlie")) == 1
        assert _hits(index, "alpha") == []
    finally:
        index.close()


def test_search_does_not_index_a_new_file_on_its_own(tmp_path):
    index = _index(tmp_path, {"known.txt": "Alpha quarterly note."})
    try:
        _settle(index)
        before = index.coverage()["total"]
        (index.scanner.root / "arrival.txt").write_text("Bravo arrival notice.", encoding="utf-8")

        assert _hits(index, "bravo") == []  # PRD-Q05: a search is not a scan; the watcher or the owner's scan takes new files in
        assert index.coverage()["total"] == before
    finally:
        index.close()


def test_every_changed_file_is_read_again_through_ordinary_search_not_only_the_first_five(tmp_path):
    """DOC-03: a search that finds several edited files reads each of them again in that same pass, so none waits for index maintenance."""
    from atlas_core.app import _Retriever

    count = 8
    index = _index(tmp_path, {f"note{i}.txt": f"Ledger {i} original marigold{i} text." for i in range(count)})
    try:
        _settle(index)
        for i in range(count):
            assert len(_hits(index, f"marigold{i}")) == 1
        for i in range(count):
            _touch_newer(index.scanner.root / f"note{i}.txt", f"Ledger {i} revised bramble{i} text.")

        retriever = _Retriever({"documents": index})
        # one ordinary search finds all the changed files, reads each of them again, and answers from the new text of every one
        assert len(list(retriever.search("documents", "ledger"))) == count
        for i in range(count):
            assert len(list(retriever.search("documents", f"bramble{i}"))) == 1, f"note{i}.txt was not read again"
            assert _hits(index, f"marigold{i}") == []
    finally:
        index.close()


def _changed_index(tmp_path: Path, count: int) -> DocumentIndex:
    """An index whose `count` documents were all edited since they were indexed, so a search finds every one of them withdrawn."""
    index = _index(tmp_path, {f"part{i}.txt": f"Ledger {i} original marigold{i} text." for i in range(count)})
    _settle(index)
    for i in range(count):
        _touch_newer(index.scanner.root / f"part{i}.txt", f"Ledger {i} revised bramble{i} text.")
    return index


def _withdraw_all(index: DocumentIndex, count: int) -> None:
    """Find every changed document through a search, which withdraws it but does not yet read it again."""
    for i in range(count):
        assert _hits(index, f"marigold{i}") == []


def test_a_reread_pass_stopped_with_files_pending_says_so_in_coverage_and_status(tmp_path, monkeypatch):
    """DOC-03 (a): a pass cancelled after its first file leaves the rest visibly pending: the Core coverage is incomplete and the per-source status is building."""
    from atlas_core.consent import _source_index_summary

    count = 8
    index = _changed_index(tmp_path, count)
    try:
        _withdraw_all(index, count)
        real_read = index.scanner.read
        reads: list[str] = []

        def cancel_after_first(rel_path: str) -> bytes:
            reads.append(rel_path)
            index.cancelled.set()  # the owner cancels while this file is being read
            return real_read(rel_path)

        monkeypatch.setattr(index.scanner, "read", cancel_after_first)
        assert index.reread_withdrawn() is True
        assert len(reads) == 1  # the cancel is seen before the next file, not after the whole batch

        report = index.coverage()
        assert report["pending"] == count - 1
        assert report["complete"] is False
        status = _source_index_summary("documents", report, {})
        assert status["state"] == "building" and status["pending"] == count - 1
    finally:
        index.close()


def test_a_reread_pass_yields_to_a_foreground_request_between_files_and_the_rest_is_read_later(tmp_path, monkeypatch):
    """DOC-03 (b): a foreground request that asks for the pass to yield is answered after the current file; the remaining files stay pending and the next pass reads them."""
    count = 6
    index = _changed_index(tmp_path, count)
    try:
        _withdraw_all(index, count)
        real_read = index.scanner.read
        reads: list[str] = []
        foreground = {"waiting": False}

        def slow_read(rel_path: str) -> bytes:
            reads.append(rel_path)
            return real_read(rel_path)

        monkeypatch.setattr(index.scanner, "read", slow_read)
        foreground["waiting"] = True
        assert index.reread_withdrawn(yield_to=lambda: foreground["waiting"]) is False  # yielded before the first file: nothing read
        assert reads == []
        assert index.coverage()["pending"] == count

        foreground["waiting"] = False
        assert index.reread_withdrawn(yield_to=lambda: foreground["waiting"]) is True
        assert len(reads) == count and index.coverage()["pending"] == 0
        for i in range(count):
            assert len(_hits(index, f"bramble{i}")) == 1
    finally:
        index.close()


def test_a_foreground_request_is_answered_while_a_slow_reread_file_is_being_read(tmp_path, monkeypatch):
    """DOC-03 (b): a slow read does not hold the index lock, so a foreground coverage request from another thread is answered during the pass."""
    import threading

    count = 3
    index = _changed_index(tmp_path, count)
    try:
        _withdraw_all(index, count)
        real_read = index.scanner.read
        answered: list[bool] = []

        def slow_read(rel_path: str) -> bytes:
            if not answered:
                worker = threading.Thread(target=lambda: answered.append(index.coverage() is not None), daemon=True)
                worker.start()
                worker.join(timeout=5)
                answered.append(not worker.is_alive())  # the foreground request finished while this file was being read
            return real_read(rel_path)

        monkeypatch.setattr(index.scanner, "read", slow_read)
        index.reread_withdrawn()
        assert answered and answered[-1] is True
    finally:
        index.close()


def _changed_with_stable(tmp_path: Path, count: int) -> DocumentIndex:
    """Like _changed_index, plus one unchanged document that a question can be answered from while the changed ones are still pending."""
    files = {f"part{i}.txt": f"Ledger {i} original marigold{i} text." for i in range(count)} | {"stable.txt": "Harbour stable notice."}
    index = _index(tmp_path, files)
    _settle(index)
    for i in range(count):
        _touch_newer(index.scanner.root / f"part{i}.txt", f"Ledger {i} revised bramble{i} text.")
    return index


def test_a_real_question_during_a_slow_reread_is_answered_before_the_remaining_files_are_read(tmp_path, monkeypatch):
    """DOC-03 (b), ordinary search path: a question asked from another thread while the search-time reread reads a file is answered
    before the next file is read, and the unread rest of the changed files stays pending."""
    import threading

    from atlas_core.app import _Retriever

    count = 5
    index = _changed_with_stable(tmp_path, count)
    try:
        _withdraw_all(index, count)
        real_read = index.scanner.read
        reads: list[str] = []
        answers: list[tuple[int, list[dict[str, Any]]]] = []

        def read_while_a_question_arrives(rel_path: str) -> bytes:
            reads.append(rel_path)
            if len(reads) == 1:  # the real question arrives while the first changed file is being read
                asker = threading.Thread(target=lambda: answers.append((len(reads), list(retriever.search("documents", "harbour")))), daemon=True)
                asker.start()
                asker.join(5)
            return real_read(rel_path)

        monkeypatch.setattr(index.scanner, "read", read_while_a_question_arrives)
        retriever = _Retriever({"documents": index})
        retriever.search("documents", "ledger")

        assert len(answers) == 1, "the question was not answered while the reread was in progress"
        reads_when_answered, answer = answers[0]
        assert reads_when_answered == 1 and len(answer) == 1 and "Harbour" in str(answer)  # answered before the second file was read
        assert {r for r in reads if r.startswith("part")} == {"part0.txt"}  # the reread yielded after the file in hand: no other changed file was read
        assert index.coverage()["pending"] == count - 1
    finally:
        index.close()


def test_a_queued_foreground_question_through_the_yield_hook_stops_the_reread_and_leaves_the_rest_pending(tmp_path, monkeypatch):
    """DOC-03 (b): the yield_to hook of the ordinary search path (the app passes its queued foreground questions) stops the pass between files."""
    from atlas_core.app import _Retriever

    count = 5
    index = _changed_with_stable(tmp_path, count)
    try:
        _withdraw_all(index, count)
        real_read = index.scanner.read
        reads: list[str] = []
        queued = {"question": False}

        def read_then_queue_question(rel_path: str) -> bytes:
            reads.append(rel_path)
            queued["question"] = True  # a foreground question is queued while this file is read
            return real_read(rel_path)

        monkeypatch.setattr(index.scanner, "read", read_then_queue_question)
        retriever = _Retriever({"documents": index}, yield_to=lambda: queued["question"])
        retriever.search("documents", "ledger")

        assert set(reads) == {"part0.txt"}  # the answer's currency check re-reads only the file just indexed
        assert index.coverage()["pending"] == count - 1
    finally:
        index.close()


def test_a_question_waits_two_seconds_at_most_for_changed_files_and_the_rest_is_read_later(tmp_path, monkeypatch):
    """CHAT-01: many slow changed files (scans) never hold up an answer. The unread ones stay pending for index maintenance."""
    import time

    from atlas_core import app

    monkeypatch.setattr(app, "REREAD_SECONDS", 0.2)
    count = 12
    index = _changed_with_stable(tmp_path, count)
    try:
        real_read = index.scanner.read

        def slow_read(rel_path: str) -> bytes:
            time.sleep(0.1)
            return real_read(rel_path)

        monkeypatch.setattr(index.scanner, "read", slow_read)
        started = time.monotonic()
        list(app._Retriever({"documents": index}).search("documents", "ledger"))
        assert time.monotonic() - started < 0.8  # reading all twelve would take 1.2 seconds
        assert 0 < index.coverage()["pending"] < count
    finally:
        index.close()
