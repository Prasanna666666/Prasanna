"""SCR-01: keyboard and accessibility modes of the workspace pages, checked in a real headless browser with SYNTHETIC documents only.

Checks: exactly one Quick find control on every rendered page and no second Library or other search input (the chat composer is
the only other text box that asks for input); Quick find opens from the keyboard, takes focus, and closes with Escape; at 200% text
size (root font size doubled in a 640 CSS px wide window, the width a 1280 px window has at 200% zoom) no page scrolls sideways;
with the reduced-motion preference no transition or animation runs; in light and dark colour schemes body text meets WCAG AA
contrast (4.5:1) on every page. VoiceOver, real device text-size settings and owner visual approval are outside these tests."""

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

PAGES = [  # Home has no Quick find by design (the chat only); every other page has one
    "/today",
    "/photos",
    "/documents",
    "/health",
    "/travel",
    "/finance",
    "/house",
    "/actions",
    "/settings",
    "/radar",
    "/practice",
    "/mail",
    "/mail/drafts",
    "/occasions",
    "/calendar",
    "/connections",
    "/apple",
]

# A search box other than Quick find: any search-type input, or a text input named q that is not the labelled chat composer.
DUPLICATE_SEARCH = """
() => Array.from(document.querySelectorAll('input, [role=search]'))
  .filter(el => el.id !== 'pal-input' && !el.closest('dialog#palette'))
  .filter(el => el.type === 'search' || el.getAttribute('role') === 'search' || (el.name === 'q' && el.getAttribute('aria-label') !== 'Ask a question' && !(el.labels && el.labels[0] && el.labels[0].textContent.trim() === 'Ask a question')))
  .map(el => el.outerHTML.slice(0, 120))
"""

LIBRARY_TEXT = """
() => Array.from(document.querySelectorAll('a, button, h1, h2, h3, label, [role=heading]'))
  .filter(el => /^\\s*library\\s*$/i.test(el.textContent)).map(el => el.outerHTML.slice(0, 120))
"""

FONT_200 = """
() => {
  document.documentElement.style.fontSize = '200%';
  return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => {
    const scroll = document.documentElement.scrollWidth;
    const width = window.innerWidth;
    const clipped = Array.from(document.querySelectorAll('button, a, input, select, textarea'))
      .filter(el => el.offsetParent)
      .map(el => ({el, r: el.getBoundingClientRect()}))
      .filter(({r}) => r.right > window.innerWidth + 1 || r.left < -1)
      .map(({el}) => el.outerHTML.slice(0, 100));
    resolve({scroll, width, clipped});
  })));
}
"""

MOTION = """
() => {
  const bad = [];
  for (const el of document.querySelectorAll('*')) {
    const s = getComputedStyle(el);
    const durs = [s.transitionDuration, s.animationDuration].join(',').split(',').map(v => parseFloat(v) || 0);
    if (durs.some(v => v > 0.001)) bad.push(el.tagName + '.' + el.className);
  }
  return bad.slice(0, 5);
}
"""

CONTRAST = """
() => {
  const parse = c => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null; const p = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number); return {r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1}; };
  const lum = ({r, g, b}) => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const body = document.querySelector('main p, main h1, main li, main td') || document.body;
  const fg = parse(getComputedStyle(body).color);
  let bgEl = body, bg = null;
  while (bgEl) { const c = parse(getComputedStyle(bgEl).backgroundColor); if (c && c.a > 0.99) { bg = c; break; } bgEl = bgEl.parentElement; }
  if (!bg) bg = {r: 255, g: 255, b: 255, a: 1};
  const hi = Math.max(lum(fg), lum(bg)), lo = Math.min(lum(fg), lum(bg));
  return {ratio: (hi + 0.05) / (lo + 0.05), fg: getComputedStyle(body).color, bg: `rgb(${bg.r},${bg.g},${bg.b})`, scheme: getComputedStyle(document.documentElement).colorScheme};
}
"""


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    docs = tmp_path_factory.mktemp("scr01access") / "docs"
    docs.mkdir()
    (docs / "boiler-service.txt").write_text("The synthetic boiler service is booked for March.", encoding="utf-8")
    site = atlas_web.Site(docs, save_topics=False)
    site.mail_connect = None
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()

        def new_context(**options):
            context = browser.new_context(**options)
            context.add_cookies([{"name": "atlas_token", "value": site.token, "domain": "127.0.0.1", "path": "/"}])
            return context

        yield new_context, base
        browser.close()
    server.shutdown()
    server.server_close()


def test_one_quick_find_and_no_duplicate_library_search_on_any_page(served):
    new_context, base = served
    context = new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    try:
        for path in PAGES:
            assert page.goto(base + path).status == 200, path
            assert page.locator("#palette-open").count() == 1, path
            assert page.evaluate(DUPLICATE_SEARCH) == [], path
            assert page.evaluate(LIBRARY_TEXT) == [], path
    finally:
        context.close()


def test_the_duplicate_search_check_flags_an_extra_search_box(served):
    new_context, base = served
    context = new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    try:
        assert page.goto(base + "/today").status == 200
        page.evaluate("() => document.querySelector('main').insertAdjacentHTML('afterbegin', \"<label>Library <input type='search'></label>\")")
        assert len(page.evaluate(DUPLICATE_SEARCH)) == 1
    finally:
        context.close()


def test_quick_find_opens_takes_focus_and_closes_from_the_keyboard(served):
    new_context, base = served
    context = new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    try:
        assert page.goto(base + "/today").status == 200
        page.locator("#palette-open").focus()
        page.keyboard.press("Enter")
        assert page.evaluate("() => document.getElementById('palette').open") is True
        assert page.evaluate("() => document.activeElement.id") == "pal-input"
        page.keyboard.press("Escape")
        assert page.evaluate("() => document.getElementById('palette').open") is False
        page.keyboard.press("Control+k")
        assert page.evaluate("() => document.getElementById('palette').open") is True
        page.keyboard.press("Escape")
        page.evaluate("() => document.activeElement.blur()")
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("/")
        assert page.evaluate("() => document.getElementById('palette').open") is True
    finally:
        context.close()


@pytest.mark.parametrize("path", PAGES)
def test_text_at_200_percent_does_not_scroll_sideways_or_clip_controls(served, path):
    new_context, base = served
    context = new_context(viewport={"width": 640, "height": 800})
    page = context.new_page()
    try:
        assert page.goto(base + path).status == 200
        result = page.evaluate(FONT_200)
        assert result["scroll"] <= result["width"] + 1, (path, result)
        assert result["clipped"] == [], (path, result["clipped"])
    finally:
        context.close()


@pytest.mark.parametrize("path", PAGES)
def test_reduced_motion_runs_no_transition_or_animation(served, path):
    new_context, base = served
    context = new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
    page = context.new_page()
    try:
        assert page.goto(base + path).status == 200
        assert page.evaluate(MOTION) == [], path
    finally:
        context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("path", PAGES)
def test_body_text_meets_wcag_aa_contrast_in_light_and_dark(served, path, scheme):
    new_context, base = served
    context = new_context(viewport={"width": 1280, "height": 800}, color_scheme=scheme)
    page = context.new_page()
    try:
        assert page.goto(base + path).status == 200
        result = page.evaluate(CONTRAST)
        assert result["ratio"] >= 4.5, (path, scheme, result)
    finally:
        context.close()
