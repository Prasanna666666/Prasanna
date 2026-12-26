"""UC-034: the website stays usable with large text, enough contrast, reduced motion and the keyboard alone.

In a real browser (Chromium, headless) every page is checked for: text contrast of at least 4.5:1 against its background
(WCAG AA); no page-wide horizontal scroll when the text is doubled in a narrow window; no animation or transition when
the owner asks for reduced motion; and a visible focus indicator on the element the keyboard reaches. SYNTHETIC documents only."""

from __future__ import annotations

import pytest
from test_atlas_web_accessibility import PAGES, served  # noqa: F401  (the shared served-site fixture)

CONTRAST = """
() => {
  const parse = (c) => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(',').map(Number); return {r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1}; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const background = (el) => { for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor);
    if (c && c.a > 0) return c; } return {r: 255, g: 255, b: 255, a: 1}; };
  const low = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement; if (!n.textContent.trim() || !el || !el.getClientRects().length) continue;
    const fg = parse(getComputedStyle(el).color), bg = background(el);
    const a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    if (ratio < 4.5) low.push(el.tagName + ' ' + ratio.toFixed(2) + ' ' + n.textContent.trim().slice(0, 30));
  }
  return low;
}
"""

MOTION = """
() => Array.from(document.querySelectorAll('*')).filter(el => { const s = getComputedStyle(el);
  const long = (v) => v.split(',').some(t => parseFloat(t) > 0);
  return (s.animationName !== 'none' && long(s.animationDuration)) || long(s.transitionDuration); }).map(el => el.tagName)
"""


@pytest.mark.parametrize("path", PAGES)
def test_text_has_enough_contrast(served, path):  # noqa: F811
    context, base = served
    page = context.new_page()
    try:
        page.goto(base + path)
        assert page.evaluate(CONTRAST) == [], path
    finally:
        page.close()


@pytest.mark.parametrize("path", PAGES)
def test_doubled_text_in_a_narrow_window_needs_no_sideways_scroll(served, path):  # noqa: F811
    context, base = served
    page = context.new_page()
    try:
        page.set_viewport_size({"width": 640, "height": 900})
        page.goto(base + path)
        page.add_style_tag(content="html{font-size:200% !important}")
        width = page.evaluate("() => [document.documentElement.scrollWidth, window.innerWidth]")
        assert width[0] <= width[1] + 1, (path, width)
    finally:
        page.close()


@pytest.mark.parametrize("path", PAGES)
def test_reduced_motion_leaves_nothing_moving(served, path):  # noqa: F811
    context, base = served
    page = context.new_page()
    try:
        page.emulate_media(reduced_motion="reduce")
        page.goto(base + path)
        assert page.evaluate(MOTION) == [], path
    finally:
        page.close()


@pytest.mark.parametrize("path", PAGES)
def test_the_keyboard_focus_is_visible(served, path):  # noqa: F811
    context, base = served
    page = context.new_page()
    try:
        page.goto(base + path)
        page.keyboard.press("Tab")
        style = page.evaluate(
            "() => { const s = getComputedStyle(document.activeElement); return [document.activeElement.tagName, s.outlineStyle, s.outlineWidth, s.boxShadow]; }"
        )
        assert style[0] != "BODY", path
        assert (style[1] != "none" and style[2] != "0px") or style[3] != "none", (path, style)
    finally:
        page.close()


def test_the_checks_catch_low_contrast_and_motion(served):  # noqa: F811
    context, _ = served
    page = context.new_page()
    try:
        page.set_content("<html><body><p style='color:#bbb'>faint</p><div style='transition:opacity 2s'>x</div></body></html>")
        assert page.evaluate(CONTRAST)
        assert page.evaluate(MOTION) == ["DIV"]
    finally:
        page.close()
