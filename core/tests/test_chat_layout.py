"""CMP-01: in a real browser a short conversation sits just above the question box, and the chat is not pushed aside. Synthetic text only."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from test_chat_web import link
from test_site_sessions import CHROMIUM
from test_workspaces_web import Web

ANSWER = "The boiler repair cost 120 euros."
# the space between the answer and the box, and where the page starts
MEASURE = """(text) => {
  const said = [...document.querySelectorAll('.chat-log *')].filter(e => e.textContent.trim() === text).pop().getBoundingClientRect();
  const box = document.querySelector('.composer').getBoundingClientRect();
  return {gap: box.top - said.bottom, below: innerHeight - box.bottom, left: document.body.getBoundingClientRect().left};
}"""


@pytest.mark.parametrize(("width", "height", "below"), [(1280, 850, 2), (390, 844, 2)])
def test_a_short_conversation_sits_just_above_the_box(tmp_path, width, height, below):
    playwright = pytest.importorskip("playwright.sync_api")
    (tmp_path / "docs").mkdir()
    web = Web(tmp_path / "docs", tmp_path / "docs")
    web.site.core_link, _ = link(
        {
            "/v1/tasks/task-abc12345": {"task_id": "task-abc12345", "state": "completed"},
            "/v1/tasks/task-abc12345/answer": {"answer": ANSWER, "citations": []},
        }
    )
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
            context = browser.new_context(viewport={"width": width, "height": height})
            context.add_cookies([{"name": "atlas_token", "value": web.site.token, "domain": "127.0.0.1", "path": "/"}])
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{web.server.server_address[1]}/home?task=task-abc12345")
            seen = page.evaluate(MEASURE, ANSWER)
            browser.close()
    finally:
        web.close()
    assert 0 < seen["gap"] < 160 and seen["left"] == 0 and abs(seen["below"]) <= below, seen
