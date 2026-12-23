"""UC-006, UC-007: the website Memory page over a real Core with synthetic data. The owner remembers, corrects, sees why and sees the correction beside an Ask."""

from __future__ import annotations

import contextlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link
import atlas_memory_web
from test_memory import MemoryWorld

from atlas_core.errors import CoreError

OLD, NEW = "The synthetic garage code is 1234", "The synthetic garage code is 9876"


def test_a_correction_on_the_page_keeps_history_and_is_shown_beside_a_later_ask(tmp_path):
    world = MemoryWorld(tmp_path)
    (world.docs / "garage.txt").write_text("The garage code is " + OLD[-4:] + ".", encoding="utf-8")  # the document still holds the old value
    world.runtime.current = "garage"
    world.runtime.scripts["garage"] = {"mode": "honest_all", "lang": "en", "answer": "The garage code is 1234.", "quotes": ["1234"]}
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())
        page = atlas_memory_web.handle("/memory/remember", {"text": OLD, "topic": "garage code"}, link.post).decode()
        assert "Saved." in page and OLD in page and "You told Atlas this." in page
        item = link.post(atlas_memory_web.SEARCH, {"query": "garage"})["items"][0]
        form = {"memory_id": item["memory_id"], "version": str(item["version"]), "text": NEW}
        page = atlas_memory_web.handle("/memory/correct", form, link.post).decode()
        assert "Correction saved." in page and "You corrected an earlier value." in page
        assert "Earlier values" in page and OLD in page and "Version 2" in page
        stale = atlas_memory_web.handle("/memory/correct", form, link.post).decode()
        assert "Nothing changed" in stale
        world.enable(core, "documents")
        world.wait_indexed(core)
        body = {
            "objective": "What is the garage code?",
            "source_scope": ["documents"],
            "budget": {"max_seconds": 60, "max_retries": 0},
            "idempotency_key": "0" * 32,
        }
        task = link.post("/v1/tasks", body)
        with contextlib.suppress(CoreError):  # the started Core's own worker may already have taken this task
            core.service.run(task["task_id"])
        for _ in range(200):
            if link.task(task["task_id"], "")["state"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        assert link.task(task["task_id"], "")["state"] == "completed", link.task(task["task_id"], "").get("terminal_reason")
        cited = link.task(task["task_id"], "answer")["citations"][0]["evidence"]["version_sha256"]
        page = atlas_memory_web.handle("/memory/search", {"query": ""}, link.post).decode()
        assert "Show the source" not in page
        reference = {"task_id": task["task_id"], "citation_index": 0, "expected_version": cited}
        saved = link.post(atlas_memory_web.REMEMBER, {"text": "The garage code came from my note", "citation": reference})
        page = atlas_memory_web.handle("/memory/source", {"memory_id": saved["memory_id"], "version": "1"}, link.post).decode()
        assert "The source" in page and OLD[-4:] in page and "Atlas took this from one of your sources." in page and "Show the source" in page
        shown = atlas_memory_web.saved_facts(link, task["task_id"])
        assert "Your saved facts about this" in shown and "Your correction" in shown and NEW in shown and "Earlier value: " + OLD in shown
        assert "Unresolved conflict" not in shown  # no answer text given
        answer = link.task(task["task_id"], "answer")["answer"]
        assert "Unresolved conflict" in atlas_memory_web.saved_facts(link, task["task_id"], answer)
        import atlas_source_web

        detail = atlas_source_web.page(link, task["task_id"], 0).decode()
        assert "garage.txt" in detail and str(world.docs) not in detail and "Location:" in detail and "Version:" in detail and "Why:" in detail
        assert "Exact passage" in detail and OLD[-4:] in detail
        assert "cannot be shown" in atlas_source_web.page(link, task["task_id"], 7).decode()
        assert "/source?task=" + task["task_id"] + "&amp;n=0" in atlas_chat_web.block(link, task["task_id"], page="/home")
        assert atlas_chat_web._connected(link) == ["documents"]
    finally:
        world.close()


def test_a_source_backed_fact_opens_its_source_and_markup_is_escaped(tmp_path):
    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())
        page = atlas_memory_web.handle("/memory/remember", {"text": "<b>synthetic</b>", "topic": ""}, link.post).decode()
        assert "<b>synthetic</b>" not in page and "&lt;b&gt;synthetic&lt;/b&gt;" in page
        assert "Show the source" not in page  # an owner statement has no source to open
        refused = atlas_memory_web.handle("/memory/source", {"memory_id": "mem-0000000000000000", "version": "1"}, link.post).decode()
        assert "could not be shown" in refused
    finally:
        world.close()


def test_without_a_core_the_page_says_so():
    assert "Core is not connected" in atlas_memory_web.page(None).decode()
