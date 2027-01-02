"""SCR-01: the Home composer's file and picture states, checked in a real browser with synthetic files.

Each state is reached by a real action and checked on the page the owner sees: chosen, previewed, removed (the words kept),
saved on its own step, asked about, and then let go. Every control that changes a file has its own accessible name, so two
files on one question are never two identical "Save to Documents" buttons. Not covered here: VoiceOver, a real camera or
native capture, and the owner's own screen."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_photos
from test_home_attachment import LETTER, QUESTION, TOTAL, attached, drawn, home, send  # noqa: F401  (the synthetic Home fixture)
from test_site_sessions import CHROMIUM, HAVE_PLAYWRIGHT

pytestmark = pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")


def test_the_file_on_the_question_has_its_own_named_save_and_remove_control(home):  # noqa: F811
    _, _, web = home
    _, page = attached(web, "repair.txt", LETTER.encode())
    assert "aria-label='Save repair.txt to Documents'" in page and "aria-label='Remove repair.txt'" in page
    _, page = attached(web, "quote.txt", b"Synthetic quote for the repair.")  # the newest file replaces the one shown
    assert "aria-label='Save quote.txt to Documents'" in page and "aria-label='Remove quote.txt'" in page
    assert "aria-label='Save repair.txt to Documents'" not in page
    assert page.count("aria-label='Ask a question'") == 1 and "aria-label='Add a file'" in page


def test_a_picture_is_previewed_removed_with_the_words_kept_and_asked_about_in_a_real_browser(home, tmp_path, monkeypatch):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")
    world, core, web = home
    monkeypatch.setattr(atlas_photos, "ocr_words", lambda data: [(TOTAL, 0.99)])
    base = f"http://127.0.0.1:{web.server.server_port}"
    (tmp_path / "letter.png").write_bytes(drawn("Repair invoice total: EUR 120.00"))
    (tmp_path / "repair.txt").write_text(LETTER, encoding="utf-8")
    before = set(world.docs.iterdir())
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(f"{base}/?token={web.site.token}")
            box = page.locator("input[name=q]")
            box.fill(QUESTION)

            # 1. chosen: the picture is previewed in the composer and the question is kept
            page.locator("#main").evaluate("e => e.firstElementChild.setAttribute('data-before', '')")
            page.locator("#attach-file").set_input_files(str(tmp_path / "letter.png"))
            page.locator("section.attached").wait_for()
            chip = page.locator("section.attached")
            assert chip.count() == 1 and box.input_value() == QUESTION
            page.wait_for_function("() => { const i = document.querySelector('section.attached img'); return i && i.complete && i.naturalWidth > 0; }")
            assert "Read for this question only, not saved" in chip.inner_text()

            # 2. removed: the chip goes, the typed question stays, nothing is saved
            page.locator("#main").evaluate("e => e.firstElementChild.setAttribute('data-before', '')")
            page.get_by_role("button", name="Remove letter.png").click()
            page.locator("section.attached").wait_for(state="detached")
            assert page.locator("section.attached").count() == 0 and box.input_value() == QUESTION
            assert {file for file in world.docs.iterdir() if file.name != ".atlas"} == {
                file for file in before if file.name != ".atlas"
            }  # .atlas: the sealed unsent words

            # 3. a text file is chosen, saved on its own step, and its chip shows the saved state
            page.locator("#main").evaluate("e => e.firstElementChild.setAttribute('data-before', '')")
            page.locator("#attach-file").set_input_files(str(tmp_path / "repair.txt"))
            page.get_by_role("button", name="Save repair.txt to Documents").wait_for()
            save = page.get_by_role("button", name="Save repair.txt to Documents")
            assert save.count() == 1
            page.locator("#main").evaluate("e => e.firstElementChild.setAttribute('data-before', '')")
            save.click()
            page.get_by_text("Saved repair.txt to your documents folder.").first.wait_for()
            assert "Saved repair.txt to your documents folder." in page.content()
            assert page.get_by_role("button", name="Save repair.txt to Documents").count() == 0
            assert (world.docs / "repair.txt").read_bytes() == LETTER.encode()

            # 4. asked: Enter sends the question with the saved file; the answer shows the figure and no chip is left
            box.press("Enter")
            page.wait_for_selector("ul.citations")
            assert TOTAL in page.locator("ul.citations").inner_text()
            assert page.locator("input[name=attached]").count() == 0
        finally:
            browser.close()
    assert not core.tasks.ids_in(("queued", "running"))
    assert {file for file in world.docs.iterdir() if file.name != ".atlas"} - before == {world.docs / "repair.txt"}


def test_a_fourth_file_lets_the_oldest_go_and_keeps_the_question_being_typed(home):  # noqa: F811
    _, _, web = home
    for n in range(3):
        attached(web, f"file{n}.txt", LETTER.encode())
    draft = "a question I was still typing"
    status, where, _ = send(web, "/attach", {"q": draft}, "file3.txt", LETTER.encode())
    assert status == 303
    page = web.call("GET", where)
    assert f"value='{draft}'" in page and "let Atlas drop file0.txt" in page and "aria-label='Save file3.txt to Documents'" in page
    assert web.site.staged.get(re.search(r"name='attached' value='([0-9a-f]{32})'", page).group(1)) is not None
