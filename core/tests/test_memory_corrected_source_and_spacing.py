"""PRD-P05: a corrected fact keeps its earlier source evidence in view as the source of the earlier value only, and ordinary forms keep the owner's spacing."""

from __future__ import annotations

import contextlib
import html
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_goals_web
import atlas_memory_web
import pytest
from test_memory import MemoryWorld

from atlas_core.contracts import validate
from atlas_core.errors import CoreError


@pytest.fixture
def world(tmp_path):
    made = MemoryWorld(tmp_path)
    (made.docs / "garage.txt").write_text("The garage code is 1234.", encoding="utf-8")
    made.runtime.current = "garage"
    made.runtime.scripts["garage"] = {"mode": "honest_all", "lang": "en", "answer": "The garage code is 1234.", "quotes": ["1234"]}
    core = made.build()
    core.start()
    made.core = core
    made.link = atlas_core_link.CoreLink(made.client())
    try:
        yield made
    finally:
        core.close()


def _facts(world):
    return world.client().search_memory("")["items"]


def _cited_fact(world, text):
    world.enable(world.core, "documents")
    world.wait_indexed(world.core)
    task = world.link.post(
        "/v1/tasks",
        {"objective": "What is the garage code?", "source_scope": ["documents"], "budget": {"max_seconds": 60, "max_retries": 0}, "idempotency_key": "1" * 32},
    )
    with contextlib.suppress(CoreError):  # the started Core's own worker may already have taken this task
        world.core.service.run(task["task_id"])
    for _ in range(200):
        if world.link.task(task["task_id"], "")["state"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert world.link.task(task["task_id"], "")["state"] == "completed"
    cited = world.link.task(task["task_id"], "answer")["citations"][0]["evidence"]["version_sha256"]
    reference = {"task_id": task["task_id"], "citation_index": 0, "expected_version": cited}
    return world.link.post(atlas_memory_web.REMEMBER, {"text": text, "citation": reference})


def test_a_corrected_source_fact_shows_the_earlier_source_as_the_earlier_values_only(world):
    saved = _cited_fact(world, "The garage code is 1234")
    form = {"memory_id": saved["memory_id"], "version": "1", "text": "The garage code is 9876"}
    page = atlas_memory_web.handle("/memory/correct", form, world.link.post).decode()
    plain = html.unescape(re.sub(r"<[^>]+>", "", page))
    assert "The earlier value The garage code is 1234 (version 1) came from one of your sources." in plain
    assert "That source is for the earlier value, not the current one." in plain
    assert "Show the source of this earlier value" in page
    record = _facts(world)[0]
    validate("MemoryRecord", record, "1.1")
    assert record["provenance"] == {"kind": "owner_correction"} and "evidence" in record["history"][0]["provenance"]
    assert "action='/memory/source'>" in page and "<button class='btn ghost' type='submit'>Show the source</button>" not in page
    shown = atlas_memory_web.handle("/memory/source", {"memory_id": saved["memory_id"], "version": "1"}, world.link.post).decode()
    plain = html.unescape(re.sub(r"<[^>]+>", "", shown))
    assert "The source of an earlier value" in plain and "1234" in plain
    assert "It is not the source of the current value The garage code is 9876 (version 2)." in plain
    refused = atlas_memory_web.handle("/memory/source", {"memory_id": saved["memory_id"], "version": "2"}, world.link.post).decode()
    assert "The source could not be shown" in refused


SPACED = "Code  4 -  blue\u00a0door"


def test_remember_and_correct_keep_inner_spacing_exactly_and_trim_only_the_ends(world):
    page = atlas_memory_web.handle("/memory/remember", {"text": f"  {SPACED}  ", "topic": "back  door"}, world.link.post).decode()
    assert "Saved." in page and _facts(world)[0]["text"] == SPACED and _facts(world)[0]["topic"] == "back  door"
    assert f"<span style='white-space: pre-wrap'>{html.escape(SPACED)}</span>" in page
    item = _facts(world)[0]
    changed = "Code  5 -  red door"
    atlas_memory_web.handle("/memory/correct", {"memory_id": item["memory_id"], "version": "1", "text": changed}, world.link.post)
    assert _facts(world)[0]["text"] == changed and _facts(world)[0]["history"][0]["text"] == SPACED


@pytest.mark.parametrize("text", ["a\tb", "a\nb"])
def test_a_tab_or_line_break_is_refused_with_a_reason_and_nothing_is_saved(world, text):
    page = atlas_memory_web.handle("/memory/remember", {"text": text, "topic": "x"}, world.link.post).decode()
    assert "Nothing was saved: the fact has a tab or a line break" in html.unescape(page) and _facts(world) == []


def test_goals_keep_the_owners_spacing_in_the_goal_its_milestones_and_corrections(world):
    goal = "Run  a  half marathon"
    atlas_goals_web.handle("/goals/save", {"text": goal, "priority": "medium", "milestones": " Week  one \r\nWeek two"}, world.link)
    listed = world.link.fetch(atlas_goals_web.LIST)["goals"][0]
    assert listed["text"] == goal and [item["title"] for item in listed["milestones"]] == ["Week  one", "Week two"]
    atlas_goals_web.handle("/goals/correct", {"memory_id": listed["goal_id"], "version": str(listed["text_version"]), "text": "Run  10 km"}, world.link)
    assert world.link.fetch(atlas_goals_web.LIST)["goals"][0]["text"] == "Run  10 km"
    refused = atlas_goals_web.handle("/goals/save", {"text": "a\tb", "priority": "medium"}, world.link).decode()
    assert "tab or a line break" in refused


def test_the_goals_page_headings_show_the_goal_with_ordinary_browser_spacing(world):
    # PRD-P05 (26 Dec 2026): headings take the stored text as ordinary markup, so a browser collapses inner runs of spaces as it does for any heading.
    # The stored value and the edit box keep the exact text; no pre-wrap is applied to the heading.
    goal = "Run  a  half marathon"
    atlas_goals_web.handle("/goals/save", {"text": goal, "priority": "medium"}, world.link)
    page = atlas_goals_web.page(world.link).decode()
    assert f"<h2>{goal}</h2>" in page
    assert "<h2 style=" not in page and "pre-wrap" not in page.split("<h2>" + goal, 1)[0].rsplit("<section", 1)[-1]
    assert f"value='{goal}'" in page
    assert world.link.fetch(atlas_goals_web.LIST)["goals"][0]["text"] == goal
