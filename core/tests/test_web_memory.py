"""UC-006, UC-007: the website Memory page over a real Core with synthetic data. The owner remembers, corrects, sees why and sees the correction beside an Ask."""

from __future__ import annotations

import contextlib
import re
import sys
import time
from datetime import timedelta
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
        owner_panel = atlas_memory_web.saved_facts(link, task["task_id"], answer)
        # The earlier value was the owner's own statement, so the correction is labelled as the owner's, never as a source conflict.
        assert "Unresolved conflict" not in owner_panel and "not a source conflict" in owner_panel
        assert "Your correction" in owner_panel and "Earlier value: " + OLD in owner_panel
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


def test_a_source_conflict_is_shown_only_for_a_source_backed_earlier_value_and_an_owner_edit_keeps_its_value(tmp_path):
    """PRD-P05: the saved-facts panel claims a source conflict only when the stored record's earlier value came from a source. An owner-edited value keeps
    its stored text and its owner-correction provenance."""
    world = MemoryWorld(tmp_path)
    (world.docs / "garage.txt").write_text("The garage code is " + OLD[-4:] + ".", encoding="utf-8")
    world.runtime.current = "garage"
    world.runtime.scripts["garage"] = {"mode": "honest_all", "lang": "en", "answer": "The garage code is 1234.", "quotes": ["1234"]}
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())
        world.enable(core, "documents")
        world.wait_indexed(core)
        body = {
            "objective": "What is the garage code?",
            "source_scope": ["documents"],
            "budget": {"max_seconds": 60, "max_retries": 0},
            "idempotency_key": "1" * 32,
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
        reference = {"task_id": task["task_id"], "citation_index": 0, "expected_version": cited}
        link.post(atlas_memory_web.REMEMBER, {"text": OLD, "topic": "garage code", "citation": reference})  # saved from the source: source provenance
        (item,) = link.post(atlas_memory_web.SEARCH, {"query": "garage"})["items"]
        assert item["provenance"]["kind"] == "source" and item["text"] == OLD
        form = {"memory_id": item["memory_id"], "version": str(item["version"]), "text": NEW}
        assert "Correction saved." in atlas_memory_web.handle("/memory/correct", form, link.post).decode()
        answer = link.task(task["task_id"], "answer")["answer"]
        panel = atlas_memory_web.saved_facts(link, task["task_id"], answer)
        # The owner-edited value is shown as stored, with its owner-correction provenance; the earlier value came from the source, so the conflict is shown.
        assert "<strong>" + NEW + "</strong>" in panel and "You corrected an earlier value." in panel
        assert "Earlier value: " + OLD in panel and "Atlas took this from one of your sources." in panel
        assert "Unresolved conflict" in panel and "Atlas has not changed your source." in panel
        assert "not a source conflict" not in panel
        stored = link.post(atlas_memory_web.SEARCH, {"query": "garage"})["items"][0]
        assert stored["text"] == NEW and stored["provenance"]["kind"] == "owner_correction"
        # Without the answer stating the earlier value, nothing is claimed as a conflict.
        quiet = atlas_memory_web.saved_facts(link, task["task_id"], "The garage door is open.")
        assert "Unresolved conflict" not in quiet and NEW in quiet
    finally:
        world.close()


def test_without_a_core_the_page_says_so():
    assert "Core is not connected" in atlas_memory_web.page(None).decode()


def _only(link, query):
    (item,) = link.post(atlas_memory_web.SEARCH, {"query": query})["items"]
    return item


def test_categories_expiry_and_an_owner_approved_deletion_on_the_page(tmp_path):
    """UC-028, UC-051: filter by category, see confidence and expiry, expire one, and delete one only after the owner's second step."""
    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())

        def send(path, form):
            return atlas_memory_web.handle(path, form, link.post, link.fetch).decode()

        for category in ("preference", "goal", "priority", "commitment"):
            form = {"text": f"Synthetic {category} entry", "topic": f"{category} topic", "category": category, "confidence": "likely"}
            assert "Saved." in send("/memory/remember", form)
        page = send("/memory/search", {"query": "", "category": "goal"})
        assert "Synthetic goal entry" in page and "Synthetic preference entry" not in page and "Synthetic commitment entry" not in page
        assert "Category: goal." in page and "Confidence: likely." in page and "No expiry." in page and "You told Atlas this." in page

        goal = _only(link, "goal")
        form = {"memory_id": goal["memory_id"], "version": str(goal["version"]), "text": "Synthetic goal entry, corrected"}
        assert "Correction saved." in send("/memory/correct", form)
        goal = _only(link, "goal")
        assert goal["category"] == "goal"

        soon = (world.clock() + timedelta(hours=1)).astimezone().strftime("%Y-%m-%dT%H:%M")
        form = {"memory_id": goal["memory_id"], "version": str(goal["version"]), "expires": soon, "expires_reviewed": ""}
        page = send("/memory/expiry", form)
        assert "Expiry saved." in page and "Expires " in page and "Remove expiry" in page
        assert "Nothing changed" in send("/memory/expiry", form)  # the reviewed expiry is stale now
        assert "Nothing changed" in send("/memory/expiry", {**form, "expires": "2001-01-01T00:00", "expires_reviewed": _only(link, "goal")["expires_at"]})
        world.clock.advance(7200)
        page = send("/memory/search", {"query": ""})
        assert "Synthetic goal entry" not in page and "reason expired" in page
        assert not link.post(atlas_memory_web.SEARCH, {"query": "goal"})["items"]

        target = _only(link, "priority")
        kept = _only(link, "preference")
        fact = {"memory_id": target["memory_id"], "version": str(target["version"])}
        page = send("/memory/delete", fact)
        assert "Approve this deletion?" in page and "Nothing has been deleted yet" in page and "Synthetic priority entry" in page
        approval = re.search(r"name='approval_id' value='([0-9a-f]{16})'", page).group(1)
        assert _only(link, "priority")["memory_id"] == target["memory_id"]  # asking deletes nothing
        other = {"memory_id": kept["memory_id"], "version": str(kept["version"]), "approval_id": approval}
        assert "not waiting for this fact" in send("/memory/delete/approve", other)  # an approval is never used for another fact
        assert "Kept. Nothing was deleted." in send("/memory/delete/keep", {**fact, "approval_id": approval})
        assert "not waiting for this fact" in send("/memory/delete/approve", {**fact, "approval_id": approval})  # declined is final
        assert _only(link, "priority")

        page = send("/memory/delete", fact)
        approval = re.search(r"name='approval_id' value='([0-9a-f]{16})'", page).group(1)
        page = send("/memory/delete/approve", {**fact, "approval_id": approval})
        assert "Deleted. The deletion audit records it." in page and "Synthetic priority entry" not in page
        assert target["memory_id"] in {row["memory_id"] for row in link.fetch(atlas_memory_web.DELETIONS)["items"]}
        assert _only(link, "preference") and _only(link, "commitment")
        assert "not waiting for this fact" in send("/memory/delete/approve", {**fact, "approval_id": approval})  # single use
    finally:
        world.close()


def test_a_fact_changed_after_the_review_is_not_deleted(tmp_path):
    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())
        made = link.post(atlas_memory_web.REMEMBER, {"text": "Synthetic reviewed value", "topic": "review"})
        fact = {"memory_id": made["memory_id"], "version": "1"}
        page = atlas_memory_web.handle("/memory/delete", fact, link.post, link.fetch).decode()
        approval = re.search(r"name='approval_id' value='([0-9a-f]{16})'", page).group(1)
        link.post(atlas_memory_web.CORRECT, {"memory_id": made["memory_id"], "expected_version": 1, "text": "Synthetic newer value"})
        page = atlas_memory_web.handle("/memory/delete/approve", {**fact, "approval_id": approval}, link.post, link.fetch).decode()
        assert "the fact changed" in page and "Synthetic newer value" in page
    finally:
        world.close()


def test_facts_beyond_the_first_page_stay_reachable_correctable_and_deletable(tmp_path):
    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        link = atlas_core_link.CoreLink(world.client())
        for number in range(35):
            assert link.post(atlas_memory_web.REMEMBER, {"text": f"synthetic fact {number:02d}", "topic": f"topic {number:02d}"})
            world.clock.now += timedelta(seconds=1)
        first = atlas_memory_web.page(link.post).decode()
        assert "synthetic fact 34" in first and "synthetic fact 00" not in first and "Older facts" in first
        cursor = re.search(r"name='cursor' value='([^']+)'", first).group(1)
        second = atlas_memory_web.handle("/memory/search", {"query": "", "cursor": cursor}, link.post).decode()
        assert "synthetic fact 00" in second and "synthetic fact 34" not in second
        oldest = atlas_memory_web._find(link.post, re.findall(r"name='memory_id' value='([^']+)'", second)[-1])
        assert oldest["text"] == "synthetic fact 00"
        form = {"memory_id": oldest["memory_id"], "version": "1"}
        assert "Correction saved." in atlas_memory_web.handle("/memory/correct", form | {"text": "synthetic fact 00 corrected"}, link.post).decode()
        held = atlas_memory_web.handle("/memory/delete", {"memory_id": oldest["memory_id"], "version": "2"}, link.post).decode()
        assert "approval_id" in held and "synthetic fact 00 corrected" in held
    finally:
        world.close()
