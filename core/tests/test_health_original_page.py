"""UC-018 / SCR-03: the Health page and the dossier open an imported reading's original, through the real Handler, the real CoreLink and a real Core.

The ordinary signed path: import an Apple export, open the original of a reading, change the source file (the page must not show it as unchanged),
then withdraw the Health grant (the page must show that the permission is off and nothing from the file). Synthetic data only."""

from __future__ import annotations

import html
import json
import re
from datetime import UTC, datetime

import atlas_core_link
import pytest
from conftest import KEY
from test_health_history import point_links, view
from test_operations_api import OpsWorld
from test_web_compare_and_filters import Website

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.recordstore import RecordStore, StoredRecords

NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)
XML = """<?xml version="1.0" encoding="UTF-8"?>
<HealthData>
  <Record type="HKQuantityTypeIdentifierRestingHeartRate" value="70" unit="count/min" startDate="2026-10-12 11:30:00 +0200" />
  <Record type="HKQuantityTypeIdentifierBloodGlucose" value="5.25" unit="mmol/L" startDate="2026-10-12 23:30:00 -0200" />
  <Me />
</HealthData>"""


@pytest.fixture
def page(tmp_path):
    store = RecordStore(tmp_path / "health.sqlite", KEY + "h", frozenset({"health"}))
    source = StoredRecords(store, "health")
    world = OpsWorld(tmp_path, records={"health": (source, KEY + "hea")})
    world.clock.now = NOW
    core = world.build()
    core.start()
    web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
    export = tmp_path / "export.xml"
    export.write_text(XML, encoding="utf-8")
    world.enable(core, "health")
    try:
        yield world, core, web, source, export
    finally:
        web.close()
        world.close()
        store.close()


def _signed(world, core, path, body):
    data = json.dumps(body).encode()
    headers = sign_request(world.key, "client-mac-0001", "POST", path, data, world.clock(), version="1.1")
    reply = core.api.handle(Request("POST", path, headers, data))
    return reply.status, json.loads(reply.body)


def _glucose_link(web, body):
    return next(html.unescape(link) for link in point_links(body) if link and "reading=" in link)


def test_the_page_opens_the_original_and_names_a_changed_file_and_a_withdrawn_grant(page):
    world, core, web, _source, export = page
    status, result = _signed(world, core, "/v1/health/import/apple-export", {"path": str(export), "first": "2026-10-12", "last": "2026-10-12"})
    assert (status, result["imported"]) == (200, 2)

    body = web.call("GET", view("Blood glucose", "mmol/L"))
    link = _glucose_link(web, body)
    opened = web.call("GET", link)
    assert "<h4>Original record</h4>" in opened and "Record 2 in export.xml, unchanged since Atlas imported it" in opened
    assert "<dt>Value</dt><dd>5.25</dd>" in opened and "<dt>Unit</dt><dd>mmol/L</dd>" in opened
    assert str(export) not in opened  # no path is ever shown

    export.write_text(XML.replace("5.25", "5.26"), encoding="utf-8")
    changed = web.call("GET", link)
    assert "has changed since Atlas imported it" in changed and "Record 2 in export.xml, unchanged" not in changed
    assert "5.26" not in changed.split("id='evidence'")[1].split("</section>")[0]

    export.write_text(XML, encoding="utf-8")  # the file is back as imported, so the original opens again
    assert "Record 2 in export.xml, unchanged" in web.call("GET", link)

    core.designation.withdraw("health", "withdraw-for-the-original-page")
    withdrawn = web.call("GET", link)
    assert "Not allowed by your health grant" in withdrawn  # the page's own denied state: nothing read, no figures
    assert "Original record" not in withdrawn and "5.25" not in withdrawn and "export.xml" not in withdrawn


def test_the_dossier_links_each_reading_to_the_same_original_opening(page):
    world, core, web, _source, export = page
    assert _signed(world, core, "/v1/health/import/apple-export", {"path": str(export), "first": "2026-10-12", "last": "2026-10-12"})[0] == 200
    metric = json.dumps(["Blood glucose", "mmol/L"])
    body = web.call("GET", view("Blood glucose", "mmol/L"))
    link = _glucose_link(web, body)
    record_id = re.search(r"reading=([^&#']+)", link).group(1)
    review = web.call("POST", "/health/dossier", {"metric0": metric, "range": "all"})
    document = review.split("<article class='dossier'")[1].split("</article>")[0]
    opening = re.search(r"href='([^']*reading=" + re.escape(record_id) + r"[^']*#evidence)'>Open original", document)
    assert opening is not None
    assert html.unescape(opening.group(1)) == link


def test_the_page_says_when_the_same_reading_is_in_other_rows_of_the_export():
    """UC-018 (R101): a repeated reading names how many other rows carry it, and a single row says nothing extra."""
    import atlas_health_history_web as web

    repeated = web._original({"state": "ready", "file": "export.xml", "row": 2, "attributes": {"value": "5.25"}, "duplicates": 2})
    single = web._original({"state": "ready", "file": "export.xml", "row": 2, "attributes": {"value": "5.25"}, "duplicates": 0})
    once = web._original({"state": "ready", "file": "export.xml", "row": 2, "attributes": {"value": "5.25"}, "duplicates": 1})

    assert "The same reading also appears in 2 other rows of this export; the row shown is the first of them." in repeated
    assert "The same reading also appears in 1 other row of this export" in once
    assert "also appears" not in single


def test_the_page_does_not_claim_zero_for_a_locator_kept_before_repeats_were_counted():
    """UC-018 (R102): with no count on the response the page says the number is not known, never that there are none."""
    import atlas_health_history_web as web

    legacy = web._original({"state": "ready", "file": "export.xml", "row": 2, "attributes": {"value": "5.25"}})

    assert "imported before Atlas counted repeated rows" in legacy and "how many there are is not known" in legacy
    assert "appears in" not in legacy
