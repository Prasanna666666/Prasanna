"""Ordinary local Today route with real signed Core and synthetic file/records.

Fixture indexing supplies one pre-existing answered document; Life Rewind neither
starts indexing nor invokes the model. Photo records stand in for saved metadata.
"""

import re
from html import unescape
from urllib.parse import parse_qs, urlencode, urlsplit

import atlas_core_link
from conftest import KEY
from conftest import request as task_request
from test_domains import FINANCE
from test_operations_api import OpsWorld
from test_photo_timeline import Photos, record
from test_web_independent_workspaces import LocalSite
from test_web_invoice_monitor import SignedClient

from atlas_core.finance_calc import summary_records
from atlas_core.records import InMemoryRecords

TEXT = "Synthetic milestone Orchid.\nEvent date: 2026-10-19\n"


def _url(body, prefix):
    found = re.search(r"href='(" + re.escape(prefix) + r"[^']*)'", body)
    assert found, body
    return unescape(found[1])


def test_signed_owner_four_source_rewind_and_original_current_version(tmp_path, monkeypatch):
    photos = Photos(
        "photos",
        [
            record("exif-photo", "2026-11-06T09:00:00Z", date_source="exif"),
            record("modified-video", "2026-11-07T09:00:00Z", kind="video", date_source="file_modified"),
        ],
    )
    finances = InMemoryRecords("finance", FINANCE + summary_records(FINANCE))
    world = OpsWorld(tmp_path, records={"finance": (finances, KEY + "fin"), "photos": (photos, KEY + "pho")})
    (world.docs / "milestone.txt").write_text(TEXT)
    core = world.build()
    client = SignedClient(world, core)
    local = LocalSite(world.docs)
    link = atlas_core_link.CoreLink(client)
    local.site.core_link, local.site.core_fetch, local.site.core_post = link, link.fetch, link.post
    try:
        world.enable(core, "documents", "finance", "photos", index=False)
        idx = core.indexes["documents"]
        idx.scan()
        while idx.run(20)["pending"]:
            pass
        world.runtime.current = "synthetic-rewind"
        world.runtime.scripts["synthetic-rewind"] = {
            "mode": "honest_all",
            "lang": "en",
            "answer": "Synthetic milestone Orchid",
            "quotes": ["Synthetic milestone Orchid"],
        }
        task = client.post_json("/v1/tasks", task_request(objective="Find synthetic milestone Orchid"))["task_id"]
        assert core.service.run(task)["state"] == "completed"
        detail = client.get(f"/v1/tasks/{task}/citations/0")
        assert "Event date: 2026-10-19" in detail["text"] and detail["why"]["checked"]
        outcome = client.post_json(
            "/v1/actions",
            {
                "action": "travel.create",
                "payload": {"id": "trip-synthetic", "date": "2026-10-01", "title": "Synthetic Lisbon trip", "fields": {"starts": "2026-11-03T10:00:00Z"}},
                "idempotency_key": "synthetic-trip-create",
            },
        )
        assert outcome["status"] == "done"

        # Prove the comparison only reads existing data.
        def no_scan(*args, **kwargs):
            raise AssertionError("Life Rewind must not scan or run a model")

        monkeypatch.setattr(idx, "scan", no_scan)
        monkeypatch.setattr(world.runtime, "complete", no_scan)
        status, content, _ = local.call("GET", f"/source?task={task}&n=0")
        assert status == 200 and b"Use this checked document in Life Rewind" in content
        start = _url(content.decode(), "/today/rewind?")
        before = photos.calls
        status, content, _ = local.call("GET", start)
        assert status == 200 and b"No sources have been read" in content and photos.calls == before
        form = {k: v[0] for k, v in parse_qs(urlsplit(start).query).items()}
        form.update(
            compare="1",
            a_from="2026-10-01",
            a_to="2026-10-31",
            b_from="2026-11-01",
            b_to="2026-11-19",
            **dict.fromkeys(("finance", "travel", "documents", "photos"), "1"),
        )
        status, content, _ = local.call("GET", "/today/rewind?" + urlencode(form))
        assert status == 200
        html = content.decode()
        for item in (
            "Landlord",
            "Synthetic Lisbon trip",
            "Document · Event date",
            "Saved photo capture",
            "Saved video (capture date unknown)",
            "Open original evidence",
        ):
            assert item in html, item
        assert "PRIVATE TITLE" not in html and "exif-photo" not in html
        # Open the exact selected original citation, not a reconstruction.
        section = html[html.index("Document · Event date") :]
        original = _url(section, "/today/rewind/source?")
        status, opened, _ = local.call("GET", original)
        assert status == 200 and b"Synthetic milestone Orchid" in opened and b"Event date: 2026-10-19" in opened
        photo = _url(html[html.index("Saved photo capture") :], "/today/rewind/source?")
        status, opened, _ = local.call("GET", photo)
        assert status == 200 and b"original image/video bytes were not opened" in opened and b"date_source: exif" in opened
        # Correct the saved trip, not a second life change; prior projection expires.
        trip = _url(html[html.index("Synthetic Lisbon trip") :], "/today/rewind/source?")
        corrected = client.post_json(
            "/v1/actions",
            {
                "action": "travel.edit",
                "payload": {"id": "trip-synthetic", "expected_version": 1, "fields": {"starts": "2026-10-25T10:00:00Z"}},
                "idempotency_key": "synthetic-trip-correct",
            },
        )
        assert corrected["status"] == "done"
        status, content, _ = local.call("GET", trip)
        assert status == 200 and b"unavailable, changed" in content
        status, content, _ = local.call("GET", "/today/rewind?" + urlencode(form))
        assert status == 200 and content.count(b"<h3>Synthetic Lisbon trip (recorded trip start)</h3>") == 1 and b"2026-10-25" in content
        assert b"earlier date or content was not observed" in content and b"2026-11-03" not in content
        first_period, second_period = content.split(b"<h2>Second period</h2>", 1)
        assert b"Synthetic Lisbon trip (recorded trip start)" in first_period and b"Synthetic Lisbon trip" not in second_period
        current_trip = _url(content.decode()[content.decode().index("Synthetic Lisbon trip") :], "/today/rewind/source?")
        status, opened, _ = local.call("GET", current_trip)
        assert status == 200 and b"Current signed saved revision: 2" in opened and b"Earlier date/content unavailable" in opened and b"2026-10-25" in opened
        # Scrub and deselect preserve counts but withhold omitted source reads.
        narrower = dict(form, through="2026-10-20")
        narrower.pop("photos")
        before = photos.calls
        status, content, _ = local.call("GET", "/today/rewind?" + urlencode(narrower))
        assert status == 200 and b"Synthetic Lisbon trip" not in content and b"Document" in content and photos.calls == before
        # A wide owner-selected range is expressly unavailable for Finance,
        # rather than silently presenting a zero transaction count.
        original_get, original_post = link.fetch, link.post
        calls = []
        monkeypatch.setattr(link, "fetch", lambda route: calls.append(route) or original_get(route))
        monkeypatch.setattr(link, "post", lambda route, body: calls.append(route) or original_post(route, body))
        wide = {"compare": "1", "a_from": "2024-01-01", "a_to": "2025-12-31", "b_from": "2026-10-01", "b_to": "2026-10-31", "finance": "1"}
        status, content, _ = local.call("GET", "/today/rewind?" + urlencode(wide))
        assert status == 200 and b"No finance data read" in content and b"12 months in total" in content and not calls
        # A current permission loss removes photo metadata and a changed file
        # cannot substitute a new passage under the old evidence version.
        core.designation.withdraw("photos", "withdraw-rewind-photos")
        status, content, _ = local.call("GET", photo)
        assert status == 200 and b"unavailable, changed" in content and b"date_source: exif" not in content
        (world.docs / "milestone.txt").write_text(TEXT.replace("2026-10-19", "2026-10-20"))
        status, content, _ = local.call("GET", original)
        assert status == 200 and b"unavailable, changed" in content and b"Synthetic milestone Orchid" not in content
        core.designation.withdraw("documents", "withdraw-synthetic-rewind")
        status, content, _ = local.call("GET", original)
        assert status == 200 and b"unavailable, changed" in content and b"Synthetic milestone Orchid" not in content
    finally:
        local.close()
        world.close()
