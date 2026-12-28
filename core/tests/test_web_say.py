"""CMP-01: Chat is the only place to type. No other page shows a form with a text box, nor a row or card that held only such a form."""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_say_web as say
from test_operations_api import OpsWorld
from test_web_independent_workspaces import LocalSite

BOX = r"<textarea|<input(?![^>]*type=.(?:hidden|submit|checkbox|radio|file|date|time|number|range|color|button))[^>]*>"
SHOW_OWN_FORMS = """// a page's own form is hidden behind the chat line; these tests are about that form, so it is shown to them
document.addEventListener('DOMContentLoaded', () => {
  const shown = new CSSStyleSheet(); shown.replaceSync('html body .own-form.own-form.own-form{display:block !important}');
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, shown];
});
"""


def in_sight(page):
    """The page without its own forms, which stay in it hidden."""
    return re.sub(r"<div hidden class='own-form'>.*?</form>.*?</div>", "", page, flags=re.DOTALL)


FORM = "<form method='post' action='/trips/add'><label>Place <input name='place'></label><button>Add trip</button></form>"


def test_the_form_and_what_held_only_the_form_are_not_shown():
    page = f"<main><h1>Trips</h1><ul><li>Lisbon</li></ul><div class='rows'><details><summary>Add a trip</summary>{FORM}</details></div><section><h2>New trip</h2>{FORM}</section></main>"
    seen = re.sub(r"<style>.*?</style>", "", say.rewrite(page))
    outside = re.split(r"<div hidden class='own-form'>", seen)[0]
    assert outside == "<main><h1>Trips</h1><ul><li>Lisbon</li></ul>" and seen.count("<div hidden") == 2 and seen.count("/trips/add") == 2


def test_what_a_form_told_the_owner_and_the_rows_of_its_list_stay():
    form = "<form method='post' action='/ask'><p>Three months.</p><table><tr><td><input type='checkbox' name='pick_0' value='u1'>Shop 15.00</td></tr></table><input name='question'></form>"
    outside = say.rewrite(f"<main>{form}</main>").split("<div hidden")[0]
    assert "Three months." in outside and "Shop 15.00" in outside and "<input" not in outside


def test_forms_without_a_text_box_and_files_are_left_alone():
    for form in (
        "<form method='post' action='/x'><button>Go</button></form>",
        "<form method='post' action='/x'><input type='date' name='d'><button>Go</button></form>",
        "<form method='post' action='/x'><input type='file' name='f'><input name='t'></form>",
    ):
        assert say.rewrite(form) == form


def test_every_page_of_the_website_has_no_text_box(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    local = LocalSite(tmp_path / "web")
    local.site.core_link = atlas_core_link.CoreLink(world.client())
    try:
        world.enable(core, "documents")
        for path in ("/memory", "/emergency", "/actions?view=bulk", "/practice", "/calendar", "/history", "/week", "/household", "/setup"):
            status, body, _headers = local.call("GET", path)
            boxes = re.findall(BOX, in_sight(body.decode()))
            assert status == 200 and not boxes, (path, boxes)
    finally:
        local.close()
        world.close()


def test_an_old_page_opens_the_screen_that_took_its_place(tmp_path):
    local = LocalSite(tmp_path / "web")
    local.site.old_pages_closed = True
    try:
        for old, new in say.OLD_PAGES.items():
            status, _body, headers = local.call("GET", old)
            assert (status, headers["Location"]) == (303, new), old
    finally:
        local.close()
