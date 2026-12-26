"""UC-057: wider permitted sources (saved records and medication entries) and opening the stored original file behind an item.

SYNTHETIC data only. The record tests use a fake link; the file tests use the real website route, the real CoreLink and a real Core."""

from __future__ import annotations

import hashlib
import io
import json
import os
from datetime import UTC, date, datetime
from html import unescape
from urllib.parse import parse_qs, urlencode, urlsplit

import atlas_client
import atlas_core_link
import pytest
from atlas_life_rewind_sources import load, read
from conftest import KEY
from conftest import request as task_request
from PIL import Image
from test_life_rewind_signed import TEXT, _url
from test_operations_api import OpsWorld
from test_web_independent_workspaces import LocalSite
from test_web_invoice_monitor import SignedClient

from atlas_core.life_rewind import DOMAINS, Interval
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore, StoredRecords

A = Interval(date(2026, 1, 1), date(2026, 1, 31))
B = Interval(date(2026, 2, 1), date(2026, 2, 28))


def rec(identity, title, fields, when="2025-01-01", version=1):
    return {"id": identity, "title": title, "date": when, "version": version, "fields": fields}


class Records:
    def __init__(self, rows, meds=None):
        self.rows, self.meds = rows, meds

    def fetch(self, path):
        if path == "/v1/health/medication-log":
            return self.meds
        domain = path.removeprefix("/v1/records/")
        return {"records": self.rows[domain], "next_cursor": None} if domain in self.rows else None


def test_saved_records_give_one_dated_item_per_explicit_date_and_open_the_current_version():
    link = Records(
        {
            "calendar": [rec("c1", "Dentist", {"starts": "2026-01-12T09:00:00Z"})],
            "inventory": [
                rec("purchase-1", "Kettle", {"return_by": "2026-02-02", "warranty_until": "2028-01-10"}, "2026-01-10"),
                rec("lamp", "Lamp", {}, "2026-01-15"),  # not a purchase: its record date is not a bought date
            ],
            "admin": [rec("a1", "Tax form", {"due_on": "2026-02-20", "status": "open"})],
            "projects": [],
            "commitments": [rec("m1", "Call Sam", {"person": "Sam", "status": "open"})],
        }
    )
    snapshots = load(link, ("calendar", "inventory", "admin", "projects", "commitments"), A, B)
    assert [s.state for s in snapshots] == ["complete"] * 5
    found = {(s.domain, o.title, str(o.day)) for s in snapshots for o in s.observations}
    assert ("calendar", "Dentist · Starts", "2026-01-12") in found
    assert ("inventory", "Kettle · Bought", "2026-01-10") in found and ("inventory", "Kettle · Return by", "2026-02-02") in found
    assert ("inventory", "Lamp · Date unknown", "None") in found and ("commitments", "Call Sam · Date unknown", "None") in found
    assert not any("Warranty" in title for _, title, _ in found)  # dated outside both periods
    bought = next(o for s in snapshots for o in s.observations if o.title == "Kettle · Bought")
    original = read(link, bought.evidence)
    assert original is not None and "Current signed saved revision: 1" in original.excerpt and "return_by: 2026-02-02" in original.excerpt
    link.rows["inventory"][0]["version"] = 2
    assert read(link, bought.evidence) is None


def test_a_refused_record_source_shows_nothing_and_medication_entries_are_the_owners_only():
    link = Records({}, {"entries": [{"id": "e1", "name": "Ibuprofen", "recorded_at": "2026-01-05T08:00:00Z", "note": "one"}], "has_earlier": True})
    calendar, health = load(link, ("calendar", "health"), A, B)
    assert (calendar.state, calendar.observations) == ("unavailable", ())
    assert health.state == "partial" and health.observations[0].title == "Ibuprofen (medication entry)"
    assert "note: one" in read(link, health.observations[0].evidence).excerpt
    link.meds = {"state": "denied"}
    assert load(link, ("health",), A, B)[0].state == "unavailable"
    assert read(link, health.observations[0].evidence) is None


def test_health_is_off_until_ticked_and_every_domain_has_a_label():
    from atlas_life_rewind_web import page

    body = page({}, lambda *args: ()).decode()
    assert "name='health' value='1'>" in body and "name='calendar' value='1' checked>" in body
    assert set(DOMAINS) == {
        "finance",
        "travel",
        "documents",
        "photos",
        "calendar",
        "inventory",
        "admin",
        "projects",
        "commitments",
        "health",
        "notes",
        "contacts",
        "mail",
    }


def _photo(folder, name, when):
    out = io.BytesIO()
    Image.new("RGB", (4, 4), (200, 10, 10)).save(out, "JPEG")
    path = folder / name
    path.write_bytes(out.getvalue())
    stamp = datetime.fromisoformat(when).replace(tzinfo=UTC).timestamp()
    os.utime(path, (stamp, stamp))
    return path


def test_the_stored_photo_and_document_open_only_while_they_match_the_record(tmp_path):
    pictures = tmp_path / "pictures"
    pictures.mkdir()
    picture = _photo(pictures, "beach.jpg", "2026-01-09T10:00:00")
    _photo(pictures, "hill.jpg", "2026-02-09T10:00:00")
    world = OpsWorld(tmp_path, photos=("photos", pictures), photos_key=KEY + "pho")
    receipt = world.docs / "receipt.txt"
    receipt.write_text(TEXT)
    core = world.build()
    client = SignedClient(world, core)
    local = LocalSite(world.docs)
    link = atlas_core_link.CoreLink(client)
    local.site.core_link, local.site.core_fetch, local.site.core_post = link, link.fetch, link.post
    local.site.photos = pictures
    try:
        world.enable(core, "documents", "photos", index=False)
        for name in ("documents", "photos"):
            index = core.indexes[name]
            if name == "documents":
                index.scan()
                while index.run(20)["pending"]:
                    pass
            else:
                index.request_scan()
                index.run()
        world.runtime.current = "synthetic-rewind"
        world.runtime.scripts["synthetic-rewind"] = {
            "mode": "honest_all",
            "lang": "en",
            "answer": "Synthetic milestone Orchid",
            "quotes": ["Synthetic milestone Orchid"],
        }
        task = client.post_json("/v1/tasks", task_request(objective="Find synthetic milestone Orchid"))["task_id"]
        assert core.service.run(task)["state"] == "completed"
        start = _url(local.call("GET", f"/source?task={task}&n=0")[1].decode(), "/today/rewind?")
        form = {k: v[0] for k, v in parse_qs(urlsplit(start).query).items()}
        form |= {"compare": "1", "a_from": "2026-01-01", "a_to": "2026-01-31", "b_from": "2026-10-01", "b_to": "2026-10-31", "documents": "1", "photos": "1"}
        html = local.call("GET", "/today/rewind?" + urlencode(form))[1].decode()
        document = _url(html[html.index("Document · Event date") :], "/today/rewind/source?")
        opened = local.call("GET", document)[1].decode()
        file_link = _url(opened, "/today/rewind/file?")
        status, body, headers = local.call("GET", file_link)
        assert status == 200 and body == TEXT.encode() and headers["Content-Disposition"].startswith("attachment; filename=")
        photo_page = local.call(
            "GET",
            _url(html[html.index("Saved photo capture") if "Saved photo capture" in html else html.index("Saved photo (capture") :], "/today/rewind/source?"),
        )[1].decode()
        status, body, headers = local.call("GET", unescape(_url(photo_page, "/today/rewind/file?")))
        assert status == 200 and body == picture.read_bytes() and headers["Content-Type"] == "image/jpeg"
        # A changed original is not served as the cited one; a changed file time no longer matches the saved record.
        receipt.write_text(TEXT + "changed\n")
        status, body, _ = local.call("GET", file_link)
        assert b"not available" in body and b"Orchid" not in body
        os.utime(picture, (0, 0))
        status, body, _ = local.call("GET", unescape(_url(photo_page, "/today/rewind/file?")))
        assert b"not available" in body
    finally:
        local.close()
        world.close()


def test_an_attached_document_is_the_stored_original_of_a_transaction_and_a_trip(tmp_path):
    store = RecordStore(tmp_path / "money.db", KEY + "attached-money", frozenset({"finance"}))
    money = StoredRecords(store, "finance")
    entry = Record("manual-fin-1", "finance", "2026-01-12", "Kettle shop", {"amount": "25.00", "currency": "GBP", "kind": "expense", "merchant": "Kettle shop"})
    world = OpsWorld(tmp_path, records={"finance": (money, KEY + "money-index")})
    receipt = world.docs / "receipt.txt"
    receipt.write_text(TEXT)
    core = world.build()
    client = SignedClient(world, core)
    local = LocalSite(world.docs)
    link = atlas_core_link.CoreLink(client)
    local.site.core_link, local.site.core_fetch, local.site.core_post = link, link.fetch, link.post
    try:
        world.enable(core, "documents", "finance", index=False)
        assert money.add_owner_finance(entry, lambda commit: (commit(), True)[1]) == 1
        core.edits.create(Record("trip-1", "travel", "2026-01-15", "Lisbon", {"starts": "2026-01-15T09:00:00Z"}))
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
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
        start = _url(local.call("GET", f"/source?task={task}&n=0")[1].decode(), "/today/rewind?")
        form = {k: v[0] for k, v in parse_qs(urlsplit(start).query).items()}
        form |= {
            "compare": "1",
            "a_from": "2026-01-01",
            "a_to": "2026-01-31",
            "b_from": "2026-10-01",
            "b_to": "2026-10-31",
            "documents": "1",
            "finance": "1",
            "travel": "1",
        }
        for domain, record_id, marker in (("finance", "manual-fin-1", "Kettle shop"), ("travel", "trip-1", "Lisbon (recorded trip start)")):
            html = local.call("GET", "/today/rewind?" + urlencode(form))[1].decode()
            opened = local.call("GET", _url(html[html.index(marker) :], "/today/rewind/source?"))[1].decode()
            assert "Attach the cited document to this record" in opened
            file_link = unescape(_url(opened, "/today/rewind/file?"))
            assert b"not available" in local.call("GET", file_link)[1]  # nothing attached yet
            cited = {k: form[k] for k in ("task", "n", "version")}
            done = local.call("POST", "/today/rewind/document", {"action": "attach", "domain": domain, "record_id": record_id, **cited})[1]
            assert b"is attached" in done
            # The trip's record view has a new version after the change, so it is opened again from the comparison.
            html = local.call("GET", "/today/rewind?" + urlencode(form))[1].decode()
            opened = local.call("GET", _url(html[html.index(marker) :], "/today/rewind/source?"))[1].decode()
            file_link = unescape(_url(opened, "/today/rewind/file?"))
            status, body, headers = local.call("GET", file_link)
            assert status == 200 and body == TEXT.encode() and headers["Content-Disposition"].startswith("attachment; filename=")
        assert money.add_owner_finance(entry, lambda commit: (commit(), True)[1]) == 0  # the same source row is still a duplicate, not a conflict
        request = {"action": "open", "domain": "finance", "record_id": "manual-fin-1"}
        assert client.post_json("/v1/record-document", request)["state"] == "open"
        with pytest.raises(atlas_client.ClientError):
            world.device().post_json("/v1/record-document", request)  # a paired device may not open the owner's originals
        receipt.write_text(TEXT + "changed\n")
        assert b"not available" in local.call("GET", file_link)[1]
        receipt.write_text(TEXT)
        removed = local.call("POST", "/today/rewind/document", {"action": "remove", "domain": "finance", "record_id": "manual-fin-1"})[1]
        assert b"no attached document" in removed
        assert client.post_json("/v1/record-document", request) == {"state": "none"}
        assert money.records["manual-fin-1"] == entry
    finally:
        local.close()
        world.close()
        store.close()


def test_a_photo_replaced_by_other_content_with_the_same_details_is_not_the_stored_photo(tmp_path):
    from types import SimpleNamespace

    from atlas_independent_web import _photo_file

    from atlas_core.photo_folder import read_entries
    from atlas_core.photo_index import file_record
    from atlas_core.photo_timeline import timeline

    path = _photo(tmp_path, "beach.jpg", "2026-01-09T10:00:00")
    stamp = os.stat(path).st_mtime

    def chosen():
        [entry] = read_entries(tmp_path)
        [row] = timeline([file_record(entry, "photos")], "photos", datetime.now(UTC), {})["latest"]
        return SimpleNamespace(source_id=row["id"], version=hashlib.sha256(json.dumps(row, ensure_ascii=True, sort_keys=True).encode()).hexdigest()), row

    ref, row = chosen()
    assert row["content_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert _photo_file(tmp_path, ref) == (path, row["content_sha256"])
    Image.new("RGB", (4, 4), (10, 10, 200)).save(path, "JPEG")
    os.utime(path, (stamp, stamp))  # same name, date, kind and pixel size
    assert chosen()[1]["content_sha256"] != row["content_sha256"] and _photo_file(tmp_path, ref) is None


def test_notes_and_contacts_appear_on_their_record_date_and_a_cited_message_on_the_day_it_was_sent():
    from atlas_decision_evidence import SelectedCitation

    version = "a" * 64

    class Cited(Records):
        def citation(self, task_id, index):
            return {
                "citation_index": index,
                "evidence": {"source_type": "mail", "source_id": "m1", "version_sha256": version},
                "version": {"version_sha256": version, "dated_kind": "message_date", "dated": "2026-02-03T10:00:00+00:00"},
                "why": {"checked": True},
                "location": {"kind": "message_text"},
                "text": "Event date: 2026-01-01",
            }

    link = Cited({"notes": [rec("n1", "Moved in", {"text": "Keys."}, "2026-01-05")], "contacts": [rec("c1", "Sam", {"name": "Sam"}, "2026-02-07")]})
    selected = SelectedCitation("t" * 32, 0, version)
    notes, contacts, mail = load(link, ("notes", "contacts", "mail"), A, B, document=selected)
    assert [(o.title, str(o.day)) for o in notes.observations] == [("Moved in · Record date", "2026-01-05")]
    assert [(o.title, str(o.day)) for o in contacts.observations] == [("Sam · Record date", "2026-02-07")]
    assert mail.state == "partial" and [str(o.day) for o in mail.observations] == ["2026-02-03"]  # the sent date, not a date in the words
    assert read(link, mail.observations[0].evidence, document=selected).excerpt == "Event date: 2026-01-01"
    assert load(link, ("documents",), A, B, document=selected)[0].state == "unavailable"
    assert load(link, ("mail",), A, B)[0].state == "unavailable"
