"""UC-063: Today in a real headless browser at 390 px: the timeline filters, Not now, Restore and the layout. Real Core and website, synthetic data only."""

from __future__ import annotations

import http.server
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_web
from test_operations_api import OpsWorld
from test_site_sessions import CHROMIUM
from test_today_web import make

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def phone(tmp_path):
    (tmp_path / "core").mkdir()
    world = OpsWorld(tmp_path / "core")
    now = datetime.now().astimezone()
    world.clock.now = now
    core = world.build()
    core.start()
    due = (now.date() + timedelta(days=2)).isoformat()
    for ident, title in (("seen", "Synthetic seen form"), ("kept", "Synthetic kept form")):
        make(world, "admin", ident, title, status="open", due_on=due)
    client = world.client()
    first = client.get("/v1/changes")
    client.post_json("/v1/changes/seen", {"through_seq": first["through_seq"], "sources_digest": first["sources_digest"]})
    make(world, "admin", "new", "Synthetic added form", status="open", due_on=due)
    row = next(r for r in client.get("/v1/records/admin")["records"] if r["id"] == "seen")
    assert client.act("admin.edit", {"id": "seen", "expected_version": row["version"], "title": "Synthetic edited form"})["status"] == "done"
    docs = tmp_path / "docs"
    docs.mkdir()
    site = atlas_web.Site(docs, save_topics=False)
    site.mail_connect = None
    link = atlas_core_link.CoreLink(world.client())
    site.core_link, site.core_fetch, site.core_post = link, link.fetch, link.post
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        context = browser.new_context(viewport={"width": 390, "height": 844})
        context.add_cookies([{"name": "atlas_token", "value": site.token, "domain": "127.0.0.1", "path": "/"}])
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        show_all(page, f"http://127.0.0.1:{server.server_address[1]}/today?view=records")
        yield page
        assert errors == []
        browser.close()
    server.shutdown()
    server.server_close()
    site.close()
    world.close()


def show_all(page, url: str) -> None:
    """The records view shows only what can be changed; this file checks the rest too, so every part is opened."""
    page.goto(url)
    page.evaluate(
        "document.querySelectorAll('main details:not(.lead-item details)').forEach(d => d.open = true);"
        "document.querySelectorAll('#main [hidden]:not(.showing)').forEach(e => e.hidden = false)"
    )


def visible_changes(page) -> list[str]:
    return page.locator("#timeline li:visible a").all_inner_texts()


def fits(page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_the_change_filters_narrow_the_timeline_with_the_keyboard_at_390_px(phone):
    assert sorted(visible_changes(phone)) == ["Synthetic added form", "Synthetic edited form"]
    for name, expected in (("added", ["Synthetic added form"]), ("edited", ["Synthetic edited form"])):
        button = phone.locator(f"[data-change-filter={name}]")
        button.focus()
        phone.keyboard.press("Enter")
        assert visible_changes(phone) == expected and button.get_attribute("aria-pressed") == "true"
        assert button.bounding_box()["height"] >= 44 and fits(phone)
    phone.locator("[data-change-filter=all]").click()
    assert len(visible_changes(phone)) == 2
    assert phone.locator("[data-change-filter=removed]").is_disabled()


def test_not_now_and_restore_work_in_the_browser_at_390_px(phone):
    lead = phone.locator(".lead-item .value")
    first = lead.inner_text()
    summary = phone.locator(".lead-item summary")
    assert summary.bounding_box()["height"] >= 44
    summary.focus()
    phone.keyboard.press("Enter")
    phone.locator(".lead-item button[value=dismiss]").click()
    phone.locator(".lead-item .value", has_text=first).wait_for(state="detached")
    phone.wait_for_url("**/pages/today")  # the choice lands on the Today page; what was put away is in the records view
    show_all(phone, phone.url.replace("/pages/today", "/today?view=records"))
    assert fits(phone) and lead.inner_text() != first
    assert fits(phone)
    phone.locator(".hidden-items button[value=restore]").click()
    phone.wait_for_url("**/pages/today")
    show_all(phone, phone.url.replace("/pages/today", "/today?view=records"))
    assert lead.inner_text() == first and phone.locator(".hidden-items").count() == 0
