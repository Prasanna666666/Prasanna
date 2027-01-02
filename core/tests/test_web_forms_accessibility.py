"""PRD-Q06: the populated Memory, Goal, Letters, Occasions, Calendar, Actions, Settings, consent and Sources forms, in headless Chromium.

The real website handler serves a real Core with synthetic data. The forms are filled and sent with the keyboard. Each resulting page is
audited at desktop width and at two narrow widths: names for every control, Tab reaches every control with a visible focus mark, and
nothing is pushed off the side of the screen. No screen reader is driven, and no native application is involved."""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
from test_memory import MemoryWorld
from test_site_sessions import CHROMIUM
from test_web_compare_and_filters import Website, _indexed
from test_web_say import SHOW_OWN_FORMS

playwright = pytest.importorskip("playwright.sync_api")

WIDTHS = (1280, 390, 320)
CITED = "The synthetic boiler service costs EUR 80"
LONG = "Synthetic-unbroken-reference-" + "x" * 60
LETTER = f"Synthetic Energy Ltd\nReference: {LONG}\nPlease pay EUR 42.50 by 2027-03-01.\nThis is a synthetic letter."

AUDIT = """
() => {
  const problems = [];
  const visible = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden' && !el.closest('details:not([open]) > :not(summary)');
  const nameOf = (el) => {
    const aria = (el.getAttribute('aria-label') || '').trim();
    if (aria) return aria;
    if (el.labels && el.labels.length) return Array.from(el.labels).map(l => l.textContent).join(' ').trim();
    if (el.tagName === 'INPUT' && ['submit', 'button', 'reset'].includes(el.type)) return (el.value || '').trim();
    return ((el.textContent || '').trim() || (el.getAttribute('title') || '').trim());
  };
  if (!(document.documentElement.getAttribute('lang') || '').trim()) problems.push('no lang');
  if (!document.title.trim()) problems.push('no title');
  if (!document.querySelector('h1')) problems.push('no h1');
  const ids = Array.from(document.querySelectorAll('[id]')).map(e => e.id);
  if (new Set(ids).size !== ids.length) problems.push('duplicate id');
  for (const el of document.querySelectorAll('[tabindex]')) if (parseInt(el.getAttribute('tabindex'), 10) > 0) problems.push('positive tabindex');
  const width = document.documentElement.clientWidth;
  const scrolls = (el) => { for (let p = el.parentElement; p && p !== document.body; p = p.parentElement)
      if (['auto', 'scroll'].includes(getComputedStyle(p).overflowX)) return true; return false; };
  let wanted = 0;
  const groups = new Set();
  for (const el of document.querySelectorAll('input:not([type=hidden]), select, textarea, button, summary, a[href]')) {
    if (!visible(el) || el.disabled) continue;
    const label = el.tagName.toLowerCase() + (el.name ? ' ' + el.name : ' ' + (el.textContent || '').trim().slice(0, 30));
    if (!nameOf(el)) problems.push('unnamed ' + label);
    const box = el.getBoundingClientRect();
    if (!scrolls(el) && (box.right > width + 1 || box.left < -1)) problems.push('off screen ' + label + ' ' + Math.round(box.right) + '/' + width);
    if (el.type === 'radio') { if (groups.has(el.name)) continue; groups.add(el.name); }
    el.dataset.audit = String(wanted++);
  }
  for (const el of document.querySelectorAll('main h1, main h2, main h3, main p, main li, main dd, main pre, main blockquote, main q, body > p, body li')) {
    if (visible(el) && !scrolls(el) && el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0 && getComputedStyle(el).overflowX === 'visible')
      problems.push('text spills ' + el.tagName.toLowerCase() + ' ' + (el.textContent || '').trim().slice(0, 40));
  }
  if (document.documentElement.scrollWidth > width + 1) problems.push('page scrolls sideways ' + document.documentElement.scrollWidth + '/' + width);
  return {problems: Array.from(new Set(problems)), wanted};
}
"""
FOCUSED = """() => { const el = document.activeElement; if (!el || el === document.body) return null;
  return [el.dataset.audit ?? null, getComputedStyle(el).outlineStyle !== 'none', el.tagName + ' ' + (el.name || el.textContent || '').slice(0, 30)]; }"""


def audit(page, where: str) -> list[str]:
    """Every problem on the page as it is now, at each width; empty when there is none."""
    found: list[str] = []
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 800})
        result = page.evaluate(AUDIT)
        found += [f"{where} @{width}: {problem}" for problem in result["problems"]]
        page.evaluate("() => { document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0); }")
        reached: set[str] = set()
        for _ in range(result["wanted"] * 4 + 20):  # date fields have several stops inside one control
            page.keyboard.press("Tab")
            focused = page.evaluate(FOCUSED)
            if focused and focused[0] is not None:
                reached.add(focused[0])
                if not focused[1]:
                    found.append(f"{where} @{width}: no visible focus on {focused[2]}")
            if len(reached) == result["wanted"]:
                break
        if len(reached) != result["wanted"]:
            found.append(f"{where} @{width}: Tab reached {len(reached)} of {result['wanted']} controls")
    page.set_viewport_size({"width": 1280, "height": 800})
    return sorted(set(found))


def _submit_button(page, form, form_action: str):
    """The form's own submit button, or the accessible Ask control that the redesign links to it with the form attribute."""
    form_id = form.get_attribute("id")
    if form_id:
        ask = page.locator(f"button[form='{form_id}'].send")
        if ask.count():
            return ask.first
    return form.locator("button[type=submit], button:not([type])").first


def send(page, form_action: str, values: dict[str, str]) -> None:
    """Fill one form's fields and send it from the keyboard: focus its submit button and press Enter."""
    page.evaluate("document.querySelectorAll('main details').forEach(d => d.open = true)")  # what can be filled in waits behind its own name
    form = page.locator(f"form[action='{form_action}']").first
    for name, value in values.items():
        field = form.locator(f"[name='{name}']")
        if field.evaluate("e => e.tagName") == "SELECT":
            field.select_option(value)
        else:
            field.fill(value)
    button = _submit_button(page, form, form_action)
    button.focus()
    page.evaluate("document.querySelector('#main').firstElementChild.setAttribute('data-before', '')")
    page.keyboard.press("Enter")
    if form_action != "/chat":  # a chat grows in place
        page.locator("[data-before]").wait_for(state="detached")  # the page changes in place, without a reload


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    world = MemoryWorld(tmp_path_factory.mktemp("forms"), drafts_key=bytes(range(32)))  # drafts as the installed host configures them
    (world.docs / "boiler-service-synthetic-document-with-a-long-file-name-for-narrow-screens.txt").write_text(CITED + ".\n", encoding="utf-8")
    world.runtime.current = "boiler"
    world.runtime.scripts["boiler"] = {"mode": "honest", "answer": CITED + ".", "quote": CITED, "lang": "en"}
    core = world.build()
    core.start()
    world.enable(core, "documents")
    _indexed(core, "documents")
    web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
    web.site.mail_connect = None
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        context = browser.new_context()
        context.add_cookies([{"name": "atlas_token", "value": web.site.token, "domain": "127.0.0.1", "path": "/"}])
        yield context, f"http://127.0.0.1:{web.server.server_port}"
        browser.close()
    web.close()
    world.close()


@pytest.fixture
def page(site):
    context, base = site
    opened = context.new_page()
    opened.add_init_script(SHOW_OWN_FORMS)
    opened.set_default_timeout(20000)
    opened.base = base
    yield opened
    opened.close()


def go(page, path: str) -> None:
    response = page.goto(page.base + path)
    assert response is not None and response.status == 200, path


def test_the_memory_forms_with_a_saved_fact_and_a_deletion_to_approve(page):
    go(page, "/memory")
    send(page, "/memory/remember", {"topic": "synthetic garage", "text": f"The synthetic garage note is {LONG}"})
    assert "Saved." in page.content()
    found = audit(page, "memory")
    send(page, "/memory/delete", {})
    assert "Approve this deletion?" in page.content()
    found += audit(page, "memory delete")
    assert found == [], "\n".join(found)


def test_the_goal_forms_from_question_to_the_sources_and_steps(page):
    go(page, "/goal")
    send(page, "/goal/preview", {"goal": "sort"})
    assert "One question first" in page.content()
    found = audit(page, "goal question")
    send(page, "/goal/preview", {"outcome": "a deliverable for the project deadline"})
    assert "Two local steps" in page.content()
    found += audit(page, "goal preview")
    send(
        page,
        "/goal/review",
        {"title": LONG, "day": "2027-01-12", "start": "09:00", "end": "10:00", "note_title": "Synthetic note", "note_text": f"- {LONG}"},
    )
    assert "Review before running" in page.content()
    found += audit(page, "goal review")
    assert found == [], "\n".join(found)


def test_the_letter_forms_with_a_proposed_and_a_saved_record(page):
    go(page, "/letters")
    send(page, "/letters/read", {"issuer": "Synthetic Energy Ltd", "letter": LETTER})
    assert "Proposed record (not saved yet)" in page.content()
    found = audit(page, "letter proposal")
    send(page, "/letters/confirm", {})
    assert "Saved record" in page.content()
    found += audit(page, "letter saved")
    go(page, "/letters")
    found += audit(page, "letters list")
    assert found == [], "\n".join(found)


def test_the_occasions_forms_with_a_commitment_a_preference_and_a_draft(page):
    go(page, "/occasions")
    due = "2026-11-23"  # three days after the synthetic Core's clock
    send(page, "/v1/occasions/date", {"person": "Synthetic Sam", "kind": "birthday", "on": due})
    send(page, "/v1/occasions/preference", {"person": "Synthetic Sam", "preference": f"Likes short notes {LONG}"})
    send(page, "/v1/occasions/draft", {"to": "synthetic.recipient@example.invalid", "subject": LONG, "body": "Synthetic body"})
    go(page, "/occasions")
    assert "Synthetic Sam" in page.content() and LONG in page.content()
    found = audit(page, "occasions")
    send(page, "/v1/occasions/draft/open", {})
    assert "Draft (not sent)" in page.content()
    found += audit(page, "occasions draft")
    assert found == [], "\n".join(found)


def test_the_calendar_forms_with_an_event_and_the_receipts_on_actions(page):
    go(page, "/calendar")
    send(
        page,
        "/calendar/create",
        {"title": LONG, "day": (date.today() + timedelta(days=1)).isoformat(), "start": "09:00", "end": "10:00", "zone": "Europe/Amsterdam"},
    )
    assert LONG in page.content()
    found = audit(page, "calendar")
    go(page, "/actions")
    assert "Undo" in page.content()
    found += audit(page, "actions")
    assert found == [], "\n".join(found)


def test_the_settings_and_consent_forms_and_the_source_behind_an_answer(page):
    go(page, "/settings")
    assert "Internet" in page.content()
    found = audit(page, "settings")
    go(page, "/consent")
    assert "processed on this computer" in page.content()
    found += audit(page, "consent")
    go(page, "/home")
    send(page, "/chat", {"q": "synthetic boiler service cost?"})
    link = page.locator("a[href^='/source?task=']")
    for _ in range(100):
        if link.count():
            break
        page.wait_for_timeout(200)
        page.reload()
    page.locator("ol.citations summary").first.click()  # a source opens from its chip under the reply
    link.first.focus()
    page.evaluate("document.querySelector('#main').firstElementChild.setAttribute('data-before', '')")
    page.keyboard.press("Enter")
    page.locator("[data-before]").wait_for(state="detached")  # the page changes in place, without a reload
    assert "Why Atlas says this" in page.content() and "Exact passage" in page.content()
    found += audit(page, "source")
    assert found == [], "\n".join(found)


def test_the_audit_itself_reports_a_clipped_control_and_a_missing_focus_mark(page):
    page.set_content(
        "<html lang='en'><head><title>t</title><style>input:focus{outline:none}</style></head><body><h1>t</h1>"
        "<label style='display:block;width:900px'>a <input style='margin-left:700px'></label></body></html>"
    )
    found = audit(page, "planted")
    assert any("off screen" in item for item in found) and any("page scrolls sideways" in item for item in found)
    assert any("no visible focus" in item for item in found)
