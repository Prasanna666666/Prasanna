"""DOC-03, SRC-02, UC-005, UC-031 and UC-032 as ordinary website workflows: the real handler on a real socket over a real Core, synthetic data only."""

from __future__ import annotations

import pytest

import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link
import atlas_web
from test_memory import MemoryWorld
from test_web_compare_and_filters import Website, _indexed


def _edit(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    stamp = os.stat(path).st_mtime + 10
    os.utime(path, (stamp, stamp))


def _start(tmp_path, *, consent: bool = True):
    world = MemoryWorld(tmp_path)
    (world.docs / "boiler.txt").write_text("The synthetic boiler service costs EUR 80.\n", encoding="utf-8")
    (world.docs / "gas.txt").write_text("The synthetic boiler runs on gas.\n", encoding="utf-8")
    core = world.build()
    core.start()
    link = atlas_core_link.CoreLink(world.client())
    if consent:
        world.enable(core, "documents")
        world.wait_indexed(core)
        _indexed(core, "documents")
    return world, core, link, Website(world.docs, link)


def _search(web: Website, query: str, **more: str) -> str:
    return web.call("POST", "/chat", {"q": query, "search_only": "1", **more})


def _copies(folder: Path, marker: bytes) -> list[str]:
    return [str(p) for p in folder.rglob("*") if p.is_file() and marker in p.read_bytes()]


def test_a_changed_document_is_read_and_cited_by_the_next_search_with_no_scan_and_no_copy(tmp_path):
    world, core, _link, web = _start(tmp_path)
    try:
        assert "costs EUR 80" in _search(web, "boiler service")
        _edit(world.docs / "boiler.txt", "heading\nThe synthetic zorblax boiler service costs EUR 95.\n")
        page = _search(web, "boiler service")
        assert "costs EUR 95" in page and "EUR 80" not in page
        assert "<strong>boiler.txt</strong><small> line 2</small>" in page
        one_word = _search(web, "zorblax")  # one word also asks the saved index: its old text is never served
        assert "costs EUR 95" in one_word and "EUR 80" not in one_word
        assert _copies(tmp_path, b"zorblax") == [str(world.docs / "boiler.txt")]  # nothing was copied or saved by searching
        (world.docs / "new.txt").write_text("A synthetic quokka note.\n", encoding="utf-8")
        assert "quokka note" in _search(web, "quokka")
        (world.docs / "boiler.txt").unlink()
        assert "costs EUR 95" not in _search(web, "zorblax")
        assert not core.tasks.ids_in(("queued", "running", "completed", "failed"))
    finally:
        web.close()
        world.close()


def test_search_only_uses_the_query_language_and_explains_a_malformed_query(tmp_path):
    world, _core, _link, web = _start(tmp_path)
    try:
        lines = {"a.txt": "harbour fee paid", "b.txt": "harbour crane fee", "c.txt": "airport fee", "d.txt": "harbourside walk"}
        for name, text in lines.items():
            (world.docs / name).write_text(text + "\n", encoding="utf-8")

        def names(query: str) -> set[str]:
            page = _search(web, query)
            assert "Search results" in page, page
            return set(re.findall(r"<strong>([a-d]\.txt)</strong>", page))

        assert names("harbour fee") == {"a.txt", "b.txt"}
        assert names("crane OR airport") == {"b.txt", "c.txt"}
        assert names("(crane OR airport) fee") == {"b.txt", "c.txt"}
        assert names("harbour -crane") == {"a.txt"}
        assert names('"fee paid"') == {"a.txt"}
        assert names("harbour*") == {"a.txt", "b.txt", "d.txt"}
        assert "Mail, photos, other document formats" in _search(web, "harbour -crane")
        for bad, reason in (('"harbour', "not closed"), ("(harbour", "not closed"), ("harbour OR", "needs something after it"), ("()", "empty")):
            page = _search(web, bad)
            assert reason in page and "Nothing was searched" in page and "<strong>a.txt</strong>" not in page
        filtered = _search(web, "harbour -crane", since="2023-01-01")
        assert "Operators cannot be combined with filters" in filtered and "Sources searched" not in filtered
    finally:
        web.close()
        world.close()


def test_search_only_reads_no_document_without_the_grant_or_from_a_swapped_folder(tmp_path):
    world, core, link, web = _start(tmp_path, consent=False)
    try:
        page = _search(web, "boiler service")
        assert "not read, you have not allowed this source" in page and "EUR 80" not in page
        world.enable(core, "documents")
        assert "EUR 80" in _search(web, "boiler service")
        moved = tmp_path / "moved"
        world.docs.rename(moved)
        world.docs.mkdir()
        (world.docs / "other.txt").write_text("boiler service elsewhere\n", encoding="utf-8")
        page = atlas_chat_web.direct_only_search(link, web.site, "boiler service")
        assert "Nothing was read" in page and "elsewhere" not in page
    finally:
        web.close()
        world.close()


@pytest.mark.skip(reason='Home no longer shows the Search only button (owner UI rule, Dec 2026)')
def test_search_only_without_a_core_reads_the_chosen_folder(tmp_path):
    (tmp_path / "note.txt").write_text("synthetic kettle receipt\n", encoding="utf-8")
    web = Website(tmp_path, atlas_core_link.CoreLink(None))
    web.site.core_link = web.site.core_fetch = web.site.core_post = None
    try:
        assert "name='search_only'" in web.call("GET", "/home")
        page = _search(web, "kettle")
        assert "<strong>note.txt</strong>" in page and "The Core is not connected" in page
        for path in ("/changes", "/history", "/capabilities"):
            assert "The Core is not connected" in web.call("GET", path)
    finally:
        web.close()


def _seen(web: Website) -> str:
    page = web.call("GET", "/changes")
    fields = dict(re.findall(r"name='(through_seq|sources_digest|seen_receipt)' value='([^']*)'", page))
    return web.call("POST", "/changes/seen", fields)


def test_what_changed_shows_added_edited_and_removed_and_marking_seen_moves_the_baseline(tmp_path):
    world, core, _link, web = _start(tmp_path)
    try:
        assert "href='/changes'" not in web.call("GET", "/home")  # Home is the chat only; /changes still opens
        assert "have not marked anything as seen" in web.call("GET", "/changes")
        assert "Marked as seen." in _seen(web)
        assert "No changes." in web.call("GET", "/changes")
        stale = dict(re.findall(r"name='(through_seq|sources_digest|seen_receipt)' value='([^']*)'", web.call("GET", "/changes")))
        _edit(world.docs / "boiler.txt", "The synthetic boiler service costs EUR 95.\n")
        (world.docs / "gas.txt").unlink()
        (world.docs / "added.txt").write_text("A synthetic new note.\n", encoding="utf-8")
        _indexed(core, "documents")
        assert "Not marked" in web.call("POST", "/changes/seen", stale)
        page = web.call("GET", "/changes")
        assert "1 added, 1 edited, 1 removed" in page
        assert "<strong>added</strong>: added.txt" in page and "<strong>edited</strong>: boiler.txt" in page
        assert "file time " in page and "<strong>removed</strong>: item d" in page and "some time between " in page
        assert "source: documents" in page
        assert "Marked as seen." in _seen(web)
        assert "No changes." in web.call("GET", "/changes")
    finally:
        web.close()
        world.close()


def test_past_questions_are_searched_pinned_archived_and_deleted_only_after_confirmation(tmp_path):
    world, _core, link, web = _start(tmp_path)
    try:
        assert "No past questions here." in web.call("GET", "/history")
        task_id = atlas_chat_web.start(link, "What does the synthetic boiler service cost?")
        assert task_id
        for _ in range(200):
            if link.task(task_id, "")["state"] in atlas_chat_web.TERMINAL:
                break
            time.sleep(0.05)  # the started Core's own worker takes the task
        page = web.call("GET", "/history")
        assert "kept until you delete them" in page and "synthetic boiler service cost?" in page and f"/home?task={task_id}" in page

        def change(what: str) -> str:
            return web.call("POST", "/history/change", {"task_id": task_id, "change": what, "view": "all"})

        assert "Pinned." in change("pin")
        assert "Archived." in change("archive")
        assert task_id not in web.call("GET", "/history")
        archived = web.call("POST", "/history/search", {"query": "boiler", "view": "archived"})
        assert task_id in archived and "Pinned · Archived" in archived and "Unarchive" in archived
        assert task_id not in web.call("POST", "/history/search", {"query": "zzz", "view": "all"})
        assert "Restored from the archive." in change("unarchive")
        assert "did not make that change" in change("delete")  # deleting goes only through the confirmation

        def ask_delete() -> dict[str, str]:
            confirm = web.call("POST", "/history/delete", {"task_id": task_id})
            assert "cannot be undone" in confirm and "What does the synthetic boiler service cost?</blockquote>" in confirm
            return dict(re.findall(r"name='(task_id|approval_id)' value='([^']*)'", confirm))

        held = ask_delete()
        assert task_id in web.call("GET", "/history")  # nothing was deleted by asking
        assert "Kept. Nothing was deleted." in web.call("POST", "/history/delete/keep", held)
        assert "not waiting for this question" in web.call("POST", "/history/delete/approve", held)  # a declined approval is gone
        held = ask_delete()
        other = {**held, "task_id": "task-another-0001"}
        assert "not waiting for this question" in web.call("POST", "/history/delete/approve", other)
        assert task_id in web.call("GET", "/history")
        assert "Deleted." in web.call("POST", "/history/delete/approve", held)
        assert task_id not in web.call("POST", "/history/search", {"query": "", "view": "all"})
        assert "not waiting for this question" in web.call("POST", "/history/delete/approve", held)  # used once
    finally:
        web.close()
        world.close()


def test_help_lists_each_capability_with_the_cores_actual_state(tmp_path):
    world, _core, link, web = _start(tmp_path)
    try:
        assert "href='/capabilities'" not in web.call("GET", "/home")  # Home is the chat only; /capabilities still opens
        page = web.call("GET", "/capabilities")
        entries = link.fetch("/v1/capabilities")["capabilities"]
        for entry in entries:
            word = atlas_web.home_web.STATE_WORDS[entry["state"]]
            assert f"<li>{entry['id'].replace('_', ' ')}: <strong>{word}</strong>" in page
        assert "documents: <strong>On</strong>" in page and "<h2>Not built yet</h2>" in page
        assert "health ingestion: <strong>Not built</strong>" in page
    finally:
        web.close()
        world.close()
