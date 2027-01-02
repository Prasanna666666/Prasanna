"""SCR-01 (phone My life): the phone menu holds the Life and Sources screens and nothing else, in the order of the side list, and fits the phone."""

from __future__ import annotations

import http.server
import re
import sys
import threading
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_shell  # noqa: E402
import atlas_web  # noqa: E402
from test_site_sessions import CHROMIUM  # noqa: E402

playwright = pytest.importorskip("playwright.sync_api")

MY_LIFE_ORDER = ["Health", "Travel", "Finance", "Home", "Photos", "Documents", "Mail"]  # Life, then Sources


def test_the_menu_holds_the_six_screens_and_nothing_else():
    dialog = atlas_shell.close_shell().split("<dialog")[1].split("</dialog>")[0]
    assert re.findall(r"<span>([^<]*)</span>", dialog) == [label.replace("&", "&amp;") for label in MY_LIFE_ORDER]
    assert dialog.count("<a ") == len(MY_LIFE_ORDER) and "<input" not in dialog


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
        assert page.goto(base + "/today?view=records").status == 200  # Quick find is on the other pages; Home has none
        page.locator("#palette-open-small").click()
        assert page.locator("#palette").evaluate("d => d.open")
        assert page.locator("#palette .life").all_inner_texts() == MY_LIFE_ORDER
        fit = page.evaluate(
            "() => { const r = document.getElementById('palette').getBoundingClientRect(); return {scroll: document.documentElement.scrollWidth, width: innerWidth, left: r.left, right: r.right}; }"
        )
        assert fit["scroll"] <= fit["width"] + 1, fit
        assert fit["left"] >= 0 and fit["right"] <= fit["width"] + 1, fit
    finally:
        page.close()
