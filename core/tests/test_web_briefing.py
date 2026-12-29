"""UC-014, UC-029, EXP-01, UC-L25, UC-038: the website's briefing panel, notifications and watched sources over a real Core, synthetic data only."""

from __future__ import annotations

import http.client
import http.server
import re
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web as web
import atlas_core_link
import atlas_page_web
import atlas_web
from conftest import KEY
from test_operations_api import OpsWorld

from atlas_core.mail import InMemoryMailbox
from atlas_core.records import InMemoryRecords, Record

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)  # a Monday
TOMORROW = "2026-12-15"
AREAS = ("attention", "deadlines", "priority_mail", "planned_bills", "travel", "unusual_expenses", "changes", "connected_weather")


def wait_for(check, rounds=500):
    for _ in range(rounds):
        value = check()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("did not happen")


def spend(record_id, day, amount):
    fields = {"amount": amount, "currency": "EUR", "kind": "expense", "category": "groceries", "merchant": "Market"}
    return Record(record_id, "finance", day, f"groceries {record_id}", fields)


def world_at(tmp_path, now=NOW, **extra):
    world = OpsWorld(tmp_path, timezone=UTC, **extra)
    world.clock.now = now
    return world


def start(world):
    core = world.build()
    core.start()
    return core, atlas_core_link.CoreLink(world.client())


def send(link, path, **form):
    return web.handle(path, form, link, "mail").decode()


def home_panel(link):
    return web.panel(link.fetch(web.BRIEFING))


def test_domain_dashboards_refresh_live_evidence_every_five_minutes_only_while_visible():
    script = atlas_page_web.LIVE_REFRESH_SCRIPT
    assert "delay=300000" in script
    assert "document.visibilityState==='visible'" in script
    assert "visibilitychange" in script and "pagehide" in script


def test_today_dashboard_shows_exact_last_updated_and_refreshes_every_five_minutes():
    page = web.today_page(None, NOW.date()).decode()
    assert re.search(r"Last updated \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", page)
    assert "Date.now()-started<300000" in page
    assert "window.location.reload()" in page


def schedule_form(cadence="daily", moment="12:30", areas=AREAS):
    return {"cadence": cadence, "time": moment, "weekday": "0", **{f"area_{area}": "1" for area in areas}}


def create(world, domain, record_id, title, fields):
    reply = world.client().act(f"{domain}.create", {"id": record_id, "date": NOW.isoformat(), "title": title, "fields": fields})
    assert reply["status"] == "done", reply


def test_the_owner_schedules_a_briefing_and_home_shows_linked_priorities_changes_and_gaps(tmp_path):
    finance = InMemoryRecords(
        "finance",
        [spend("g1", "2026-12-01", "40.00"), spend("g2", "2026-12-02", "38.00"), spend("g3", "2026-12-03", "42.00"), spend("g9", "2026-12-12", "250.00")],
    )
    world = world_at(tmp_path, records={"finance": (finance, KEY + "fin")})
    try:
        core, link = start(world)
        world.enable(core, "finance")
        create(world, "calendar", "ev-dentist", "Dentist", {"starts": "2026-12-14T14:00:00+00:00"})
        create(world, "admin", "a-tax", "File the tax return", {"status": "open", "due_on": TOMORROW})
        seen = core.changes.summary()
        core.changes.seen(seen["through_seq"], seen["sources_digest"])
        create(world, "projects", "p-permit", "Send the permit form", {"status": "open", "due_on": TOMORROW})
        create(world, "travel", "t-train", "Train to Utrecht", {"starts": f"{TOMORROW}T08:00:00+00:00"})
        edit = {"id": "a-tax", "expected_version": 1, "fields": {"status": "open", "due_on": TOMORROW, "reference": "Synthetic"}}
        assert world.client().act("admin.edit", edit)["status"] == "done"

        assert "No briefing is scheduled." in home_panel(link)
        saved = send(link, "/briefing/schedule", **schedule_form())
        assert "Briefing saved." in saved and "Daily at 12:30 (UTC)" in saved and "value='12:30'" in saved
        assert "No briefing has been made yet." in saved
        world.clock.advance(1800)
        wait_for(lambda: link.fetch(web.BRIEFING)["latest"])
        page = home_panel(link)
        for shown in (
            "Event: Dentist, today 14:00",
            f"Deadline: Administrative deadline {TOMORROW}: File the tax return, tomorrow",
            f"Deadline: Project deadline {TOMORROW}: Send the permit form, tomorrow",
            "Trip: Train to Utrecht, tomorrow 08:00",
            "Unusual expense: 250.00 EUR in groceries (typical 40.00), 2 days ago",
            "2 added, 1 edited, 0 removed",
            "Weather (optional, connected service): unavailable, no source is set up.",
        ):
            assert shown in page, shown
        rows = re.findall(r"<li>(.*?)</li>", page)
        priorities = {name: next(row for row in rows if name in row) for name in ("Dentist", "tax return", "permit", "Utrecht", "250.00")}
        assert all("Urgent." in priorities[name] for name in ("Dentist", "tax return", "permit", "Utrecht"))
        assert "Urgent." not in priorities["250.00"] and rows.index(priorities["Dentist"]) < rows.index(priorities["250.00"])
        assert all("(New)" in row and "/briefing/source?id=i" in row for row in priorities.values())
        assert "Live travel updates" not in page and "Priority mail:" not in page  # unselected and empty areas are not listed

        item = re.search(r"/briefing/source\?id=(i[0-9a-f]{31})", priorities["Dentist"]).group(1)
        source = web.get("/briefing/source", {"id": [item]}, link).decode()
        assert "Record: ev-dentist." in source and "href='/calendar'" in source

        first = link.fetch(web.BRIEFING)["latest"]["id"]
        send(link, "/briefing/schedule", **schedule_form())  # saved again: the day is not briefed twice
        core.briefing.tick()
        core.briefing.tick()
        assert link.fetch(web.BRIEFING)["latest"]["id"] == first
        assert home_panel(link).count("Event: Dentist") == 1
        kept = [n for n in link.fetch(web.NOTIFICATIONS)["notifications"] if n["kind"] == "briefing_ready"]
        assert len(kept) == 1

        world.clock.advance(86_400)
        wait_for(lambda: link.fetch(web.BRIEFING)["latest"]["id"] != first)
        next_day = home_panel(link)
        tax = next(row for row in re.findall(r"<li>(.*?)</li>", next_day) if "tax return" in row)
        assert "(Listed before)" in tax and "250.00" not in next_day  # a prior item is not new; an expense is reported once
        assert "Briefing turned off." in send(link, "/briefing/schedule", cadence="off")
        assert "Not saved" in send(link, "/briefing/schedule", cadence="daily", time="12:30")  # no area chosen
    finally:
        world.close()


def test_a_message_is_found_marked_shown_in_the_briefing_and_removed(tmp_path):
    message = {"message_id": "m-1", "sender": "a@example.invalid", "subject": "Synthetic lease <change>", "date": NOW.isoformat(), "body": "Synthetic body."}
    world = world_at(tmp_path, mailbox=("mail", InMemoryMailbox([message])))
    try:
        core, link = start(world)
        refused = send(link, "/briefing/find-mail", query="lease")  # Mail is not allowed yet: nothing is shown
        assert "lease &lt;change" not in refused and "Include in briefing" not in refused
        world.enable(core, "mail")
        wait_for(lambda: link.post(web.LIBRARY_SEARCH, {"query": "lease", "scope": ["mail"]})["results"])
        found = send(link, "/briefing/find-mail", query="lease")
        assert "Synthetic lease &lt;change&gt;" in found and "<change>" not in found
        source_id = re.search(r"name='source_id' value='([^']+)'", found).group(1)
        assert "will be in the next briefing" in send(link, "/briefing/priority-mail", source_id=source_id, include="yes")
        send(link, "/briefing/schedule", **schedule_form(areas=("priority_mail",)))
        world.clock.advance(1800)
        wait_for(lambda: link.fetch(web.BRIEFING)["latest"])
        page = home_panel(link)
        assert "Priority mail: Synthetic lease &lt;change&gt;" in page and "Synthetic body" not in page
        assert "removed from the briefing" in send(link, "/briefing/priority-mail", source_id=source_id, include="no")
        assert "Synthetic lease" not in home_panel(link)
    finally:
        world.close()


def test_a_conflict_is_held_in_quiet_hours_released_once_and_the_owners_choices_persist(tmp_path):
    world = world_at(tmp_path, now=datetime(2026, 12, 14, 23, 0, tzinfo=UTC))
    try:
        core, link = start(world)
        for record_id, title in (("ev-a", "Standup"), ("ev-b", "Dentist")):
            create(world, "calendar", record_id, title, {"starts": "2026-12-15T10:00:00+00:00", "ends": "2026-12-15T11:00:00+00:00"})
        core.watch()
        core.watch()
        assert "No notifications." in web.notifications_page(link).decode()  # quiet hours hold it
        world.clock.advance(8 * 3600 + 60)
        core.watch()
        core.watch()
        page = web.get("/notifications", {}, link).decode()
        assert page.count("<strong>Calendar conflict</strong>") == 1 and "href='/calendar'>Open review</a>" in page
        assert "Standup" not in page  # content-free
        receipts = len(link.receipts_page()["receipts"])
        key = re.search(r"name='notification_id' value='(n[0-9a-f]{31})'", page).group(1)
        assert "Saved." in (read := send(link, "/notifications/read", notification_id=key)) and "Read." in read
        assert len(link.receipts_page()["receipts"]) == receipts  # opening and reading run no action
        assert "Saved." in send(link, "/notifications/preferences", category="briefing_ready", on="no")
        core.close()
        core = world.build()
        core.start()
        after = web.notifications_page(link).decode()
        assert "Read." in after and "Briefing ready: off" in after and after.count("<strong>Calendar conflict</strong>") == 1
        assert "<strong>Calendar conflict</strong>" not in send(link, "/notifications/dismiss", notification_id=key)
        core.watch()
        core.close()
        core = world.build()
        core.start()
        core.watch()
        assert "No notifications." in web.notifications_page(link).decode()
        assert "Not saved" in send(link, "/notifications/read", notification_id="../x")
    finally:
        world.close()


def follow(link, docs, href):
    """Open one local link on the real website, signed in as the owner, the way a click does."""
    site = atlas_web.Site(docs, save_topics=False)
    site.core_link, site.core_fetch, site.core_post = link, link.fetch, link.post
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
        connection.request("GET", href, headers={"Cookie": f"atlas_token={site.token}"})
        response = connection.getresponse()
        status, page = response.status, response.read().decode()
        connection.close()
        return status, page
    finally:
        server.shutdown()
        server.server_close()
        site.close()


def review_links(page, category):
    rows = [row for row in re.findall(r"<li>(.*?)</li>", page) if row.startswith(f"<strong>{category}</strong>")]
    return [re.search(r"<a href='([^']+)'>Open review</a>", row).group(1) for row in rows]


def test_storage_and_duplicate_notices_each_link_to_a_review_that_shows_the_problem_and_changes_nothing(tmp_path):
    low_disk = lambda path: (1000 << 30, 950 << 30, 50 << 30)  # noqa: E731  (synthetic: low on space, not critical)
    world = world_at(tmp_path, disk_usage=low_disk)
    try:
        core, link = start(world)
        for record_id, title in (("ev-one", "Dentist"), ("ev-two", "DENTIST")):
            create(world, "calendar", record_id, title, {"starts": f"{TOMORROW}T10:00:00+00:00"})
        for record_id, title in (("c-one", "Synthetic Alex"), ("c-two", "A. Example")):
            create(world, "contacts", record_id, title, {"name": title, "email": "alex@example.invalid"})
        core.watch()

        def state():
            return (
                link.fetch(web.NOTIFICATIONS)["notifications"],
                link.receipts_page()["receipts"],
                [(s.record.record_id, s.version) for domain in ("calendar", "contacts") for s in core.edits.in_domain(domain)],
            )

        page = web.notifications_page(link).decode()
        assert page.count("Open review</a>") == 3
        kept = {n["kind"]: n for n in link.fetch(web.NOTIFICATIONS)["notifications"]}
        assert kept["storage_pressure"]["priority"] == "normal"  # an ordinary (low, not critical) storage notice
        before = state()

        (storage,) = review_links(page, "Storage space")
        status, opened = follow(link, world.docs, storage)
        assert status == 200
        card = opened.split("<summary>Details</summary>", 1)[1].split("</details>", 1)[0]
        assert "The disk is low on space" in card and "50.0 GiB free of 1000.0 GiB" in card and "Your own records:" in card
        assert "<button" not in card and "<form" not in card

        shown = []
        for href in review_links(page, "Possible duplicate"):
            status, opened = follow(link, world.docs, href)
            assert status == 200 and "<h1>Possible duplicate</h1>" in opened and "method='post'" not in opened.split("<h1>", 1)[1]
            shown.append(opened)
        (events,) = [p for p in shown if "Calendar events that may be" in p]
        assert all(text in events for text in ("<h2>Dentist</h2>", "<h2>DENTIST</h2>", "Record ev-one.", "Record ev-two.", "href='/calendar'"))
        (people,) = [p for p in shown if "Contacts that may be" in p]
        assert all(text in people for text in ("<h2>Synthetic Alex</h2>", "<h2>A. Example</h2>", "Record c-one.", "Record c-two."))
        assert state() == before  # opening a review runs no action and keeps every record

        gone = follow(link, world.docs, "/notifications/duplicate?id=n" + "0" * 31)[1]
        assert "not on the current attention list" in gone
    finally:
        world.close()


def watched(link, source="documents"):
    return next(row for row in link.fetch(web.WATCHERS)["watchers"] if row["watcher_id"] == source)


def card(link, name="Documents"):
    return web.get("/watchers", {}, link).decode().split(f"<h2>{name}</h2>", 1)[1].split("<h2>", 1)[0]


def test_a_watched_source_shows_its_budget_reports_a_change_once_pauses_and_disconnects(tmp_path):
    world = world_at(tmp_path)
    try:
        core, link = start(world)
        (world.docs / "one.txt").write_text("Synthetic first note.", encoding="utf-8")
        world.enable(core, "documents")
        world.wait_indexed(core)

        def next_read():
            before = watched(link)["last_poll_at"]
            world.clock.advance(300)
            wait_for(lambda: watched(link)["last_poll_at"] != before)

        next_read()  # a read after indexing has finished: the baseline is set
        shown = card(link)
        assert "State: active" in shown and "every 5 minutes" in shown and "of 288 reads used today" in shown and "Changes seen: 0." in shown
        assert "Next read: 2026-12-14T" in shown

        (world.docs / "two.txt").write_text("Synthetic second note.", encoding="utf-8")

        def changed():
            next_read()
            return watched(link)["changes_seen"]

        assert wait_for(changed, rounds=10) == 1
        next_read()
        next_read()
        assert watched(link)["changes_seen"] == 1 and "Changes seen: 1." in card(link)
        notices = [n for n in link.fetch(web.NOTIFICATIONS)["notifications"] if n["kind"] == "source_changed"]
        assert len(notices) == 1

        assert "Saved." in send(link, "/watchers/settings", watcher_id="documents", paused="yes")
        assert "State: paused" in card(link) and "Next read: none planned" in card(link)
        reads = watched(link)["polls_today"]
        world.clock.advance(3600)
        time.sleep(0.3)
        assert watched(link)["polls_today"] == reads
        assert "Saved." in send(link, "/watchers/settings", watcher_id="documents", cadence_minutes="15", daily_budget="20")
        assert "Not saved" in send(link, "/watchers/settings", watcher_id="documents", cadence_minutes="0", daily_budget="20")
        assert "Saved." in send(link, "/watchers/settings", watcher_id="documents", paused="no")
        assert "every 15 minutes" in card(link) and "of 20 reads used today" in card(link)

        assert "confirm first" in send(link, "/watchers/disconnect", watcher_id="documents")
        assert "Disconnected." in send(link, "/watchers/disconnect", watcher_id="documents", confirm="yes")
        row = watched(link)
        assert (row["state"], row["stop_reason"], row["next_poll_at"]) == ("stopped", "source_revoked", None)
        assert "stopped, disconnected" in card(link)
        world.clock.advance(3600)
        time.sleep(0.3)
        assert watched(link)["last_poll_at"] is None and watched(link)["changes_seen"] == 1
        assert "Not disconnected" in send(link, "/watchers/disconnect", watcher_id="documents", confirm="yes")
    finally:
        world.close()


def test_without_a_core_every_part_says_it_is_unavailable():
    assert "The briefing is unavailable." in web.panel(None)
    assert "Notifications are unavailable." in web.notifications_page(None).decode()
    assert "Watched sources are unavailable." in web.watchers_page(None).decode()
    assert "nothing was changed" in web.handle("/watchers/settings", {}, None, "mail").decode()
