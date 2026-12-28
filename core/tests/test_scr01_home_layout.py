"""SCR-01: the Home workspace layout, checked in a real headless browser at the owner's acceptance sizes.

Rendered checks (SYNTHETIC documents only): every workspace page fits its width with no horizontal scrolling at 1280x800 desktop,
1024x768, 768x1024 iPad portrait, 600x800 split width, 430x932 and 390x844 phones; on a phone the bottom bar's controls are at least
44 CSS px; the sidebar holds only the domain workspaces, Activity and Settings; Quick find reaches every destination; and there is no
standalone Plans page. Today's material-decision and coming-up composition is tested in test_today_web.py. Owner visual approval is separate."""

from __future__ import annotations

import http.server
import sys
import threading
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_web  # noqa: E402
from test_site_sessions import CHROMIUM  # noqa: E402

playwright = pytest.importorskip("playwright.sync_api")

PAGES = ["/home", "/today", "/photos", "/documents", "/health", "/travel", "/finance", "/house", "/actions", "/settings", "/radar", "/practice"]
VIEWPORTS = [(1280, 800), (1024, 768), (768, 1024), (600, 800), (430, 932), (390, 844)]
WORKSPACES = ["Chat", "Today", "Photos", "Documents", "Health", "Travel", "Finance", "Home & Energy", "Activity", "Settings"]

FIT = """
() => {
  const small = Array.from(document.querySelectorAll('.tabbar a, .tabbar button'))
    .filter(el => el.offsetParent && getComputedStyle(el).display !== 'none')
    .map(el => { const r = el.getBoundingClientRect(); return [el.getAttribute('aria-label') || el.textContent.trim(), Math.round(r.width), Math.round(r.height)]; })
    .filter(([, w, h]) => w < 44 || h < 44);
  return {scroll: document.documentElement.scrollWidth, width: window.innerWidth, small};
}
"""


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    docs = tmp_path_factory.mktemp("scr01") / "docs"
    docs.mkdir()
    (docs / "boiler-service.txt").write_text("The synthetic boiler service is booked for March.", encoding="utf-8")
    site = atlas_web.Site(docs, save_topics=False)
    site.mail_connect = None
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.add_cookies([{"name": "atlas_token", "value": site.token, "domain": "127.0.0.1", "path": "/"}])
        yield context, f"http://127.0.0.1:{server.server_address[1]}"
        browser.close()
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("width,height", VIEWPORTS)
def test_every_workspace_fits_the_width_and_phone_targets_are_44_px(served, width, height):
    context, base = served
    page = context.new_page()
    try:
        page.set_viewport_size({"width": width, "height": height})
        for path in PAGES:
            response = page.goto(base + path)
            assert response is not None and response.status == 200, path
            result = page.evaluate(FIT)
            assert result["scroll"] <= result["width"] + 1, (width, path, result)
            if width <= 500:
                assert result["small"] == [], (width, path, result["small"])
    finally:
        page.close()


def test_the_sidebar_holds_the_workspaces_activity_and_settings_only(served):
    context, base = served
    page = context.new_page()
    try:
        page.set_viewport_size({"width": 1280, "height": 800})
        assert page.goto(base + "/home").status == 200
        labels = page.evaluate("() => Array.from(document.querySelectorAll('aside.side nav a')).map(a => a.textContent.trim())")
        assert labels == WORKSPACES, labels
        for name in ("Radar", "Practice", "Mail", "Dates", "Calendar", "Plans"):
            assert name not in labels, name
    finally:
        page.close()


def test_quick_find_reaches_every_destination_and_there_is_no_plans_page(served):
    context, base = served
    page = context.new_page()
    try:
        assert (
            page.goto(base + "/today?view=records").status == 200
        )  # Home has no Quick find (the shell's dialog is left out there); the same shell is on every other page
        hrefs = page.evaluate("() => Array.from(document.querySelectorAll('#palette a')).map(a => a.getAttribute('href'))")
        for path in (
            "/home",
            "/pages/today",
            "/pages/photos",
            "/pages/documents",
            "/pages/health",
            "/pages/travel",
            "/pages/money",
            "/pages/energy",
            "/actions",
            "/settings",
            "/radar",
            "/practice",
            "/mail",
            "/occasions",
            "/calendar",
        ):
            assert path in hrefs, path
        assert "/plans" not in hrefs
        assert page.goto(base + "/plans").status == 404
    finally:
        page.close()
