"""SCR-01: leaving Home and coming back, or restarting the website, keeps the open conversation and the unsent words; New chat lets them go;
without the cache key nothing is written to disk. Synthetic data only."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_cache_box  # noqa: E402
from atlas_home_keep import Kept  # noqa: E402
from test_home_attachment import home  # noqa: E402, F401  (the synthetic Home fixture)
from test_site_sessions import CHROMIUM, HAVE_PLAYWRIGHT  # noqa: E402

DRAFT = "a synthetic unsent question"
TASK = "task-synthetic-0001"


@pytest.fixture
def key():
    atlas_cache_box.activate(os.urandom(32))
    yield
    atlas_cache_box.deactivate()


def test_what_was_kept_survives_a_restart_sealed(tmp_path, key):
    Kept(tmp_path).keep(task=TASK, draft=DRAFT)
    saved = (tmp_path / ".atlas" / "home.sealed").read_bytes()
    assert DRAFT.encode() not in saved and TASK.encode() not in saved
    assert Kept(tmp_path).get() == {"task": TASK, "draft": DRAFT}
    Kept(tmp_path).clear()
    assert Kept(tmp_path).get() == {}


def test_without_the_key_it_is_kept_only_while_the_website_runs(tmp_path):
    atlas_cache_box.deactivate()
    kept = Kept(tmp_path)
    kept.keep(draft=DRAFT)
    assert kept.get() == {"draft": DRAFT} and Kept(tmp_path).get() == {} and list(tmp_path.iterdir()) == []


@pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")
def test_the_unsent_words_are_there_after_going_to_today_and_back_and_new_chat_clears_them(home):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")
    _, _, web = home
    base = f"http://127.0.0.1:{web.server.server_port}"
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(f"{base}/?token={web.site.token}")
            with page.expect_request_finished(lambda r: r.url.endswith("/home/draft")):
                page.locator("input[name=q]").fill(DRAFT)
            page.goto(f"{base}/today?view=records")
            page.locator("aside a[href='/home']").first.click()
            assert page.locator("#home-ask input[name=q]").input_value() == DRAFT
            page.goto(f"{base}/home?new=1")
            assert page.locator("#home-ask input[name=q]").input_value() == ""
        finally:
            browser.close()


def test_a_file_waiting_on_the_question_is_still_there_on_a_plain_return(home):  # noqa: F811
    from test_home_attachment import LETTER, attached

    _, _, web = home
    attached(web, "repair.txt", LETTER.encode())
    web.call("GET", "/today?view=records")
    assert "aria-label='Remove repair.txt'" in web.call("GET", "/home")
    assert "aria-label='Remove repair.txt'" not in web.call("GET", "/home?new=1")
