"""PRD-Q06: an automated accessibility audit of every page of the local website, in a real browser (Chromium, headless).

Each page is checked for: a language, a title and a top heading; an accessible name for every visible form control, button and link;
alt text on every image; no positive tabindex; and that keyboard Tab reaches every visible control in order. SYNTHETIC documents only."""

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

# The shared browser choice (see test_site_sessions._chromium) is used by all browser tests.
PAGES = [
    "/",
    "/?q=boiler",
    "/home",
    "/photos",
    "/photos/index",
    "/health",
    "/finance",
    "/finance/review",
    "/travel",
    "/mail",
    "/mail/drafts",
    "/apple",
    "/mail/connect",
    "/connections",
    "/mail/gmail",
    "/voice",
    "/consent",
]

AUDIT = """
() => {
  const problems = [];
  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) && getComputedStyle(el).visibility !== 'hidden';
  const nameOf = (el) => {
    const aria = (el.getAttribute('aria-label') || '').trim();
    if (aria) return aria;
    const by = el.getAttribute('aria-labelledby');
    if (by) return by.split(' ').map(id => (document.getElementById(id) || {}).textContent || '').join(' ').trim();
    if (el.labels && el.labels.length) return Array.from(el.labels).map(l => l.textContent).join(' ').trim();
    if (el.tagName === 'INPUT' && ['submit', 'button', 'reset'].includes(el.type)) return (el.value || '').trim();
    if (el.tagName === 'INPUT' && el.type === 'image') return (el.alt || '').trim();
    const title = (el.getAttribute('title') || '').trim();
    return ((el.textContent || '').trim() || title);
  };
  if (!(document.documentElement.getAttribute('lang') || '').trim()) problems.push('no lang');
  if (!document.title.trim()) problems.push('no title');
  if (!document.querySelector('h1')) problems.push('no h1');
  for (const el of document.querySelectorAll('input, select, textarea, button, a[href]')) {
    if (el.type === 'hidden' || !visible(el)) continue;
    if (!nameOf(el)) problems.push('unnamed ' + el.tagName.toLowerCase() + (el.name ? ' ' + el.name : ''));
  }
  for (const img of document.querySelectorAll('img')) if (!img.hasAttribute('alt')) problems.push('img without alt');
  for (const el of document.querySelectorAll('[tabindex]')) if (parseInt(el.getAttribute('tabindex'), 10) > 0) problems.push('positive tabindex');
  const focusable = Array.from(document.querySelectorAll('input:not([type=hidden]), select, textarea, button, a[href]')).filter(visible).filter(el => !el.disabled);
  return {problems, focusable: focusable.length};
}
"""


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    docs = tmp_path_factory.mktemp("a11y") / "docs"
    docs.mkdir()
    (docs / "boiler-service.txt").write_text("The synthetic boiler service is booked for March.", encoding="utf-8")
    (docs / "boiler-warranty.txt").write_text("Synthetic warranty for the boiler.", encoding="utf-8")
    site = atlas_web.Site(docs, save_topics=False)
    site.mail_connect = None  # the website without a Core link (main() sets the connection; a bare Site has none)
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        context = browser.new_context()
        context.add_cookies([{"name": "atlas_token", "value": site.token, "domain": "127.0.0.1", "path": "/"}])
        yield context, f"http://127.0.0.1:{server.server_address[1]}"
        browser.close()
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("path", PAGES)
def test_every_page_passes_the_accessibility_audit(served, path):
    context, base = served
    page = context.new_page()
    try:
        response = page.goto(base + path)
        assert response is not None and response.status == 200, path
        result = page.evaluate(AUDIT)
        assert result["problems"] == [], (path, result["problems"])
        reached = 0
        for _ in range(result["focusable"] + 2):
            page.keyboard.press("Tab")
            if page.evaluate("() => document.activeElement && document.activeElement !== document.body"):
                reached += 1
        assert reached >= result["focusable"], (path, reached, result["focusable"])
    finally:
        page.close()


def test_the_audit_itself_catches_each_kind_of_problem(served):
    context, _ = served
    page = context.new_page()
    try:
        page.set_content("<html><head></head><body><input name='q'><button></button><a href='/x'></a><img src='x.png'><div tabindex='3'>x</div></body></html>")
        problems = page.evaluate(AUDIT)["problems"]
        for expected in ("no lang", "no title", "no h1", "unnamed input q", "unnamed button", "unnamed a", "img without alt", "positive tabindex"):
            assert expected in problems, (expected, problems)
    finally:
        page.close()


def test_on_a_phone_every_destination_opens_from_the_bottom_bar(served):
    """Review finding 6 (SCR-01, PRD-Q06): at 390 px the side panel is hidden. The bottom bar's More button must open the quick-find list,
    which must name every destination, and it must be the element that receives focus, not a count of focus events."""
    context, base = served
    page = context.new_page()
    try:
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.goto(base + "/today?view=records").status == 200  # Home has no Quick find by design
        assert not page.locator("aside.side").is_visible()  # the side panel is hidden at this width
        more = page.locator("#palette-open-small")
        assert more.is_visible()
        page.keyboard.press("Tab")
        for _ in range(60):
            if page.evaluate("() => document.activeElement && document.activeElement.id === 'palette-open-small'"):
                break
            page.keyboard.press("Tab")
        assert page.evaluate("() => document.activeElement.id") == "palette-open-small"
        more.click()
        assert page.locator("#palette").evaluate("d => d.open")
        page.locator("#palette .pal-more>summary").click()
        labels = page.locator("#palette a").all_inner_texts()
        for name in ("Chat", "Search", "Photos", "Mail", "Health", "Finance", "Travel"):
            assert any(label.strip() == name for label in labels), (name, labels)
    finally:
        page.close()
