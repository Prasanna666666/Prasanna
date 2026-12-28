"""PRD-O01 and PRD-4-03 as one website workflow over a real Core with synthetic data: one Get Started group, a read with no further
prompt, then an opted-in watcher that surfaces one material change once, with its reason and cited source, and takes no action."""

from __future__ import annotations

import re
import sys
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_web
from test_domains import FINANCE
from test_memory import KEY, MemoryWorld
from test_web_compare_and_filters import Website

from atlas_core.records import InMemoryRecords
from atlas_core.rules import load_rules
from atlas_core.service import WATCH_REVIEW_QUESTION


def _until(check):
    for _ in range(600):
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("the Core did not get there in time")


def _submit(web, path, form):
    """A form that answers with a redirect back to a page."""
    connection = HTTPConnection("127.0.0.1", web.server.server_port, timeout=60)
    headers = {"Cookie": f"{atlas_web.COOKIE}={web.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
    connection.request("POST", path, urlencode(form), headers)
    reply = connection.getresponse()
    reply.read()
    connection.close()
    assert reply.status == 303
    return reply.getheader("Location")


def test_get_started_then_an_opted_in_watcher_surfaces_one_change_with_its_reason_and_source(tmp_path):
    records = {"finance": (InMemoryRecords("finance", FINANCE[:1]), KEY + "fin")}
    world = MemoryWorld(tmp_path, records=records)
    world.runtime.scripts["rent"] = {"mode": "honest", "answer": "Rent payment: 412.30 EUR.", "quote": "412.30", "lang": "en"}
    for file in world.docs.iterdir():
        file.unlink()
    (world.docs / "note.txt").write_text("The synthetic garden shed is painted green.", encoding="utf-8")
    world.runtime.current = "rent"
    core = world.build()
    core.start()
    web = None
    try:
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        kind = load_rules().document_index_source
        for source in (kind, "finance"):
            world.os.set(source, "granted")  # the system's own permission, synthetic here
        consent = web.call("GET", "/consent")
        assert "Turn on everything" in consent and f"name='get_{kind}'" in consent and "Allow your documents" in consent  # single controls stay
        assert "checked" not in consent[consent.index("<main") :] and link.fetch(atlas_core_link.CONSENT_PATH)["grants"] == []

        assert _submit(web, "/consent/enable", {f"get_{kind}": "yes", "get_finance": "yes"}) == "/consent?notice=ok"
        on = web.call("GET", "/consent")
        assert "your documents: on" in on and "your finance records: on" in on and "your health records: on" not in on
        grants = link.fetch(atlas_core_link.CONSENT_PATH)["grants"]

        def watcher():
            return next(row for row in link.fetch("/v1/watchers")["watchers"] if row["watcher_id"] == kind)

        def indexed(count):
            rows = link.fetch("/v1/index/status")["sources"]
            return next((row["indexed"] for row in rows if row["source_type"] == kind), 0) == count

        def look_after_reading(count):
            """The watcher compares only a complete index, so it looks again once the files are read (here: Index now, else its cadence)."""
            _submit(web, "/index/run", {"go": "1"})
            _until(lambda: indexed(count))
            seen = watcher()["polls_today"]
            _submit(web, "/index/run", {"go": "1"})
            _until(lambda: watcher()["polls_today"] > seen)

        look_after_reading(1)  # the baseline
        # PRD-O01: a normal permitted read right away, with no consent step or confirmation in between
        read = _submit(web, "/chat", {"q": "What was the October 2026 rent payment?"})
        task = re.search(r"task=([0-9a-f]+)", read)
        assert task, read
        assert "412.30" in _until(lambda: (page := web.call("GET", f"/home?task={task.group(1)}")) and "412.30" in page and page)

        def quiet():
            """Nothing waits for approval and nothing was done."""
            return link.fetch("/v1/actions/pending")["items"] == [] and link.fetch("/v1/actions/receipts")["receipts"] == []

        assert quiet() and link.fetch(atlas_core_link.CONSENT_PATH)["grants"] == grants
        assert "Turn on review drafts" in web.call("GET", "/watchers") and watcher()["prepare_review"] is False
        web.call("POST", "/watchers/settings", {"watcher_id": kind, "prepare_review": "yes"})
        assert watcher()["prepare_review"] is True

        (world.docs / "rent.txt").write_text("The October rent is 412.30 EUR.", encoding="utf-8")
        look_after_reading(2)

        def review():
            reply = link.post("/v1/conversations/search", {"query": "changed local records", "view": "all"})
            return next((i for i in reply["items"] if i["state"] in ("completed", "partially_completed")), None)

        item = _until(review)
        assert item["question"] == WATCH_REVIEW_QUESTION  # the reason shown is the fixed watch-review question
        history = web.call("GET", "/history")
        assert history.count(f"/home?task={item['task_id']}") == 1
        answer = web.call("GET", f"/home?task={item['task_id']}")
        assert "412.30" in answer and f"/source?task={item['task_id']}&amp;n=0" in answer and "&amp;n=1" not in answer
        source = web.call("GET", f"/source?task={item['task_id']}&n=0")
        assert "rent.txt" in source and "note.txt" not in source and "412.30" in source  # the evidence is the changed file only
        assert re.search(r"Changes seen: 1\.", web.call("GET", "/watchers"))

        look_after_reading(2)  # another look at unchanged files
        notices = [n for n in link.fetch("/v1/notifications")["notifications"] if n["kind"] == "source_changed" and n["record_id"] == kind]
        assert len(notices) == 1 and "href='/watchers'" in web.call("GET", "/notifications")
        assert quiet()  # the watcher and its review took no action
        assert link.fetch(atlas_core_link.CONSENT_PATH)["grants"] == grants  # no further consent or prompt
    finally:
        if web is not None:
            web.close()
        world.close()
