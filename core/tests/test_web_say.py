"""CMP-01: the website's pages have no box to type in but one chat line. What is said there fills the page's own form through the Core's model (scripted
here), is shown first, and is saved only by the page's own button."""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_say_web as say
from test_operations_api import OpsWorld
from test_web_independent_workspaces import LocalSite

from atlas_core.gate import ModelAnswer
from atlas_core.mlx_runtime import build_prompt
from atlas_core.task_plan import plan_owner_task

FORM = (
    "<h2>Trips</h2><form method='post' action='/trips/add'><input type='hidden' name='token' value='t1'><label>Place <input name='place' required></label>"
    "<label>From <input type='date' name='start'></label><label>Kind <select name='kind'><option value='w'>Work</option><option value='p' selected>Private</option></select></label>"
    "<button>Add trip</button></form>"
)
BOX = r"<textarea|<input(?![^>]*type=.(?:hidden|submit|checkbox|radio|file|date|time|number|range|color|button))[^>]*>"


class Link:
    """The website's connection, with a scripted plan."""

    def __init__(self, reply):
        self.reply, self.asked = reply, []

    def task_plan(self, body):
        self.asked.append(body)

        class Model:
            def generate(_self, context):
                build_prompt(context)
                return ModelAnswer(text=json.dumps(self.reply))

        return plan_owner_task(Model(), body) if self.reply is not None else {"state": "model_unavailable"}


SHOW_OWN_FORMS = """// a page's own form is hidden behind the chat line; these tests are about that form, so it is shown to them
document.addEventListener('DOMContentLoaded', () => {
  const shown = new CSSStyleSheet(); shown.replaceSync('html body .own-form.own-form.own-form{display:block !important}');
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, shown];
});
"""


def in_sight(page):
    """The page without its own forms, which stay in it hidden behind the chat line."""
    return re.sub(r"<div hidden class='own-form'>.*?</form></div>", "", page, flags=re.DOTALL)


def shown(link, sentence, page=FORM):
    kept = say.Said()
    body = say.rewrite("/trips", f"<main>{page}</main>", kept)
    token = re.search(r"name='say' value='(\w+)'", body).group(1)
    return body, say.answer(link, kept, {"say": token, "page": "/trips", "q": sentence})


def test_the_form_becomes_the_one_chat_line_and_its_values_are_shown_before_the_pages_own_button_sends_them():
    link = Link({"form": "form1", "values": {"place": "Lisbon <b>", "start": "2027-05-02", "kind": "work", "token": "stolen", "unknown": "x"}})
    body, (status, page, _where) = shown(link, "Work trip to Lisbon on 2 May")
    seen = in_sight(body)
    assert "/trips/add" not in seen and len(re.findall(BOX, seen)) == 1 and "add trip" in body
    asked = link.asked[0]["forms"][0]
    assert [field["name"] for field in asked["fields"]] == ["place", "start", "kind"] and "t1" not in json.dumps(
        asked
    )  # the page's own token is not shown to the model
    out = page.decode()
    assert status == 200 and "action='/trips/add'" in out and "Lisbon &lt;b&gt;" in out and "<b>" not in out
    sent = dict(re.findall(r"<input type='hidden' name='(\w+)' value='([^']*)'>", out.split("card said")[1].split("</form>")[0]))
    assert {key: html.unescape(value) for key, value in sent.items()} == {"token": "t1", "place": "Lisbon <b>", "start": "2027-05-02", "kind": "w"}


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        (None, "not ready"),
        ({"form": "form9", "values": {"place": "x"}}, "did not fit"),
        ({"form": "form1", "values": {"start": "next week"}}, "did not fit"),
        ({"form": "form1", "values": {"start": "2027-05-02"}}, "Still needed: Place"),
    ],
)
def test_nothing_can_be_sent_when_the_model_gives_no_form_a_wrong_value_or_not_all_that_is_needed(reply, words):
    _body, (_status, page, _where) = shown(Link(reply), "something")
    assert words in page.decode() and "/trips/add" not in page.decode()


def test_a_search_opens_its_result_and_a_conversation_goes_straight_to_its_page():
    found = shown(
        Link({"form": "form1", "values": {"q": "boiler"}}),
        "find the boiler",
        "<form method='get' action='/history'><input name='q'><button>Search</button></form>",
    )[1]
    assert found[0] == 303 and found[2] == "/history?q=boiler"
    talk = say.rewrite(
        "/practice", "<main><form method='post' action='/practice/next' data-talk><label>Your reply <input name='reply'></label></form></main>", say.Said()
    )
    assert "action='/practice/next'" in talk and "name='reply'" in in_sight(talk) and "/say" not in talk


def test_a_list_with_a_question_box_keeps_its_rows_beside_the_question():
    form = "<form method='post' action='/ask' data-asks><table><tr><td><input type='checkbox' name='pick_0' value='u1'></td></tr></table><input name='question'></form>"
    page = say.rewrite("/money", f"<main>{form}</main>", say.Said())
    assert "name='pick_0' value='u1'" in page and "name='question'" in page and "/say" not in page


def test_forms_without_a_text_box_files_and_unknown_tokens_are_left_alone():
    for form in (
        "<form method='post' action='/x'><button>Go</button></form>",
        "<form method='post' action='/x'><input type='file' name='f'><input name='t'></form>",
        "<form method='post' action='https://elsewhere.test/'><input name='t'></form>",
    ):
        assert say.rewrite("/x", form, say.Said()) == form
    assert say.answer(Link({}), say.Said(), {"say": "gone", "page": "//elsewhere.test", "q": "x"})[2] == "/home"


def test_every_page_of_the_website_has_no_text_box_but_the_chat_line(tmp_path):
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
            assert status == 200 and len(boxes) <= 1 and all("aria-label='Tell Atlas'" in box for box in boxes), (path, boxes)
        body = local.call("GET", "/calendar")[1].decode()
        token = re.search(r"name='say' value='(\w+)'", body).group(1)
        local.site.core_link.task_plan = lambda _body: {"state": "model_unavailable"}
        assert b"nothing was changed" in local.call("POST", "/say", {"say": token, "page": "/calendar", "q": "Dentist on Tuesday"})[1]
    finally:
        local.close()
        world.close()
