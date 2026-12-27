"""SCR-01 (phone My life grouping, PRD-Q06): Quick find lists its destinations in labelled groups, not one flat list.

Checks in a real headless browser at 390x844 with deviceScaleFactor 1, with SYNTHETIC data only: the groups appear in the order My life,
Today and Home, Activity and settings, More; My life holds the domain workspaces in rail order; every destination of the flat list is
still present once; typing a query hides groups with no match and the first visible match is the Enter target; the dialog fits the
phone width. Owner visual approval is separate."""

from __future__ import annotations

import http.server
import re
import sys
import threading
from html import unescape
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_shell  # noqa: E402
import atlas_web  # noqa: E402
from test_site_sessions import CHROMIUM  # noqa: E402

playwright = pytest.importorskip("playwright.sync_api")

GROUPS = ["My life", "Today and Home", "Activity and settings", "More"]
MY_LIFE_ORDER = ["Photos", "Documents", "Health", "Travel", "Finance", "Home & Energy"]

GROUP_TEXT = """
() => Array.from(document.querySelectorAll('#pal-list .pal-group')).map(sec => ({
  title: sec.querySelector('h3').textContent.trim(),
  hidden: sec.hidden,
  links: Array.from(sec.querySelectorAll('li:not([hidden]) a')).map(a => a.textContent.trim()),
}))
"""

FIT = """
() => {
  const dialog = document.getElementById('palette');
  const r = dialog.getBoundingClientRect();
  return {scroll: document.documentElement.scrollWidth, width: window.innerWidth, left: r.left, right: r.right};
}
"""


def test_the_groups_are_built_from_the_rail_and_every_destination_appears_once():
    html = atlas_shell._palette_groups()
    titles = re.findall(r"<h3 id='[^']*'>([^<]*)</h3>", html)
    assert titles == GROUPS, titles
    labels = [unescape(label) for label in re.findall(r"<a href='[^']*'>([^<]*)</a>", html)]
    assert len(labels) == len(set(labels)), labels
    assert labels[: len(MY_LIFE_ORDER)] == MY_LIFE_ORDER, labels
    assert "Activity" in labels and "Settings" in labels and "Search" in labels


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    docs = tmp_path_factory.mktemp("scr01q") / "docs"
    docs.mkdir()
    (docs / "synthetic-note.txt").write_text("A synthetic note for the quick find test.", encoding="utf-8")
    site = atlas_web.Site(docs, save_topics=False)
    site.mail_connect = None
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        context = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=1)
        context.add_cookies([{"name": "atlas_token", "value": site.token, "domain": "127.0.0.1", "path": "/"}])
        yield context, f"http://127.0.0.1:{server.server_address[1]}"
        browser.close()
    server.shutdown()
    server.server_close()


def test_on_a_phone_quick_find_opens_grouped_and_fits_the_width(served):
    context, base = served
    page = context.new_page()
    try:
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.goto(base + "/today").status == 200  # Quick find is on the other pages; Home has none
        page.locator("#palette-open-small").click()
        assert page.locator("#palette").evaluate("d => d.open")
        groups = page.evaluate(GROUP_TEXT)
        assert [g["title"] for g in groups] == GROUPS, groups
        assert groups[0]["links"] == MY_LIFE_ORDER, groups[0]
        all_links = [name for g in groups for name in g["links"]]
        assert len(all_links) == len(set(all_links)), all_links
        for name in ("Home", "Today", "Mail", "Radar", "Calendar", "Dates", "Goals"):
            assert name in all_links, name
        fit = page.evaluate(FIT)
        assert fit["scroll"] <= fit["width"] + 1, fit
        assert fit["left"] >= 0 and fit["right"] <= fit["width"] + 1, fit
    finally:
        page.close()


def test_typing_hides_groups_without_a_match_and_enter_opens_the_first_match(served):
    context, base = served
    page = context.new_page()
    try:
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.goto(base + "/today").status == 200  # Quick find is on the other pages; Home has none
        page.locator("#palette-open-small").click()
        page.locator("#pal-input").fill("mail")
        groups = {g["title"]: g for g in page.evaluate(GROUP_TEXT)}
        assert groups["My life"]["hidden"] is True and groups["Today and Home"]["hidden"] is True, groups
        assert groups["More"]["hidden"] is False and groups["More"]["links"] == ["Mail"], groups["More"]
        page.locator("#pal-input").press("Enter")
        page.wait_for_url("**/mail")
        assert page.url.endswith("/mail")
    finally:
        page.close()
