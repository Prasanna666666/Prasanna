"""SRC-07, UC-001 and SRC-08 as website workflows over a real Core with synthetic data: a reviewed lease compared with a paid-rent record on the
Home page, and the Home search's optional time, size and place filters over synthetic documents, mail and photos."""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link
import atlas_web
from test_domains import FINANCE
from test_memory import KEY, MemoryWorld

from atlas_core.mail import InMemoryMailbox
from atlas_core.records import InMemoryRecords

QUESTION = "Does the October 2026 rent payment match the October 2026 lease?"
LEASE = "The rent agreed in the October 2026 lease is EUR 425.00."
RECORD_QUOTE = "amount: 412.30\ncurrency: EUR"


class Website:
    """The real handler on a real socket, signed in to the given Core link."""

    def __init__(self, docs: Path, link: atlas_core_link.CoreLink) -> None:
        self.site = atlas_web.Site(docs)
        self.site.core_link, self.site.core_fetch, self.site.core_post = link, link.fetch, link.post
        handler = type("TestHandler", (atlas_web.Handler,), {"site": self.site})
        self.server = atlas_web.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def call(self, method: str, path: str, form: dict[str, str] | None = None) -> str:
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=60)
        headers = {"Cookie": f"{atlas_web.COOKIE}={self.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
        connection.request(method, path, None if form is None else urlencode(form), headers)
        reply = connection.getresponse()
        body = reply.read().decode()
        connection.close()
        assert reply.status == 200, (reply.status, body)
        return body

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.site.close()


def _indexed(core, name: str) -> None:
    index = core.indexes[name]
    if name == "photos":
        index.request_scan()
        index.run()
        return
    index.scan()
    while index.run(20)["pending"]:
        pass


def _finance_world(tmp_path):
    records = {"finance": (InMemoryRecords("finance", FINANCE[:1]), KEY + "fin")}
    world = MemoryWorld(tmp_path, records=records)
    (world.docs / "lease.txt").write_text(LEASE, encoding="utf-8")
    world.runtime.current = "lease"
    world.runtime.scripts["lease"] = {"mode": "honest_all", "lang": "en", "answer": "The records differ.", "quotes": ["EUR 425.00", RECORD_QUOTE]}
    return world


@pytest.mark.skip(reason="Home no longer shows the compare control (owner UI rule, Dec 2026); the compare route keeps its tests")
def test_home_compares_a_reviewed_lease_with_the_paid_rent_record_and_opens_both_sources(tmp_path):
    world = _finance_world(tmp_path)
    core = world.build()
    core.start()
    web = None
    try:
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        home = web.call("GET", "/home")
        assert "Compare a document with your Finance records" in home and "<option>lease.txt</option>" in home
        review_form = {"file": "lease.txt", "question": QUESTION}
        refused = web.call("POST", "/compare/review", review_form)
        assert "Nothing was read" in refused and "425.00" not in refused
        assert link.fetch("/v1/consent")["grants"] == []  # the workflow turns nothing on
        world.os.set("finance", "granted")
        world.os.set("documents", "granted")
        for source in ("finance", "documents"):
            assert link.enable(source, f"nonce-compare-{source}") is not None
        _indexed(core, "finance")

        # Enabling a source starts its scan on a worker thread, and a page read during that scan rightly says "not complete".
        # Wait (bounded) for the finance source to settle before judging the comparison page.
        deadline = time.monotonic() + 20
        while True:
            review = web.call("POST", "/compare/review", review_form)
            assert "Check the text of lease.txt" in review and LEASE in review
            digest = re.search(r"name='digest' value='([0-9a-f]{64})'", review).group(1)
            page = web.call("POST", "/compare/run", review_form | {"digest": digest})
            if "Finance records: 1 of 1 searched, complete." in page or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        assert "<strong>EUR 412.30</strong>" in page and "<strong>EUR 425.00</strong>" in page
        assert "<strong>Conflict:</strong> the sources disagree by EUR 12.70." in page
        assert "Not established." in page and "record is authoritative" not in page
        assert "Finance records: 1 of 1 searched, complete." in page and "Your reviewed document: 1 of 1 searched, complete." in page
        links = [link_.replace("&amp;", "&") for link_ in re.findall(r"href='(/source\?compare=[^']+)'", page)]
        assert len(links) == 2
        record = web.call("GET", links[0])
        assert re.search(r"Finance record id:</strong> m[0-9a-f]{24}<", record) and "amount: 412.30" in record and "Version:" in record
        document = web.call("GET", links[1])
        assert "lease.txt" in document and LEASE in document and str(world.docs) not in document
        assert not core.tasks.ids_in(("queued", "running", "completed", "failed"))  # the reviewed-domain route starts no task

        (world.docs / "lease.txt").write_text("The rent is EUR 500.00.", encoding="utf-8")
        assert "cannot be shown" in web.call("GET", links[1])
        assert "changed after you checked it" in web.call("POST", "/compare/run", review_form | {"digest": digest})
        grant = next(g["grant_id"] for g in link.fetch("/v1/consent")["grants"] if g["source_type"] == "finance")
        core.designation.withdraw("finance", "fixture-withdrawal")
        gone = web.call("GET", links[0])
        assert "cannot be shown" in gone and "412.30" not in gone and grant not in gone
    finally:
        if web is not None:
            web.close()
        world.close()


@pytest.mark.parametrize(
    ("quotes", "context", "expected"),
    [
        (["412.30"], [], ("412.30", "")),
        (["EUR 425.00"], [], ("425.00", "EUR")),
        (["425.00"], ["Rent is EUR 425.00."], ("425.00", "EUR")),
        (["EUR 425.00 and EUR 430.00"], [], ("", "EUR")),
        (["EUR 3,000.00"], [], ("", "EUR")),
        (["on 12.10.2026"], [], ("", "")),
    ],
)
def test_amounts_are_read_exactly_or_not_at_all(quotes, context, expected):
    assert atlas_chat_web._figure(quotes, context)[1:] == expected


def test_a_document_outside_the_folder_or_too_long_is_never_read(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (tmp_path / "outside.txt").write_text("private", encoding="utf-8")
    (docs / "link.txt").symlink_to(tmp_path / "outside.txt")
    (docs / "long.txt").write_text("x" * (atlas_chat_web.COMPARE_BYTES + 1), encoding="utf-8")
    for name in ("../outside.txt", "link.txt", "long.txt"):
        with pytest.raises(ValueError):
            atlas_chat_web.document_text(docs, name)


def _photo(folder: Path, name: str, stamp: int, lat: float | None = None, lon: float | None = None) -> None:
    from PIL import Image

    exif = Image.Exif()
    exif[0x010F] = "Synthetic Harbour Camera"
    if lat is not None:
        gps = exif.get_ifd(0x8825)
        gps.update({1: "N", 2: (lat, 0.0, 0.0), 3: "E", 4: (lon, 0.0, 0.0)})
        exif[0x8825] = gps
    Image.new("RGB", (4, 3), "white").save(folder / name, format="JPEG", exif=exif)
    os.utime(folder / name, (stamp, stamp))


@pytest.mark.skip(reason="Home no longer shows the search filters (owner UI rule, Dec 2026); the filter logic keeps its tests in the Core")
def test_home_search_filters_apply_exactly_or_say_why_a_source_was_skipped(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    _photo(photos, "paris.jpg", 1_700_000_000, 48.8566, 2.3522)  # 14 November 2023
    _photo(photos, "beach.jpg", 1_700_100_000)  # 16 November 2023, no place
    mail = InMemoryMailbox(
        [
            {
                "message_id": "<harbour@example.invalid>",
                "sender": "a@example.invalid",
                "date": "2023-11-15T10:00:00+00:00",
                "subject": "Harbour",
                "body": "The synthetic harbour booking.",
            }
        ]
    )
    world = MemoryWorld(tmp_path, photos=("photos", photos), photos_key=KEY + "pho", mailbox=("mail", mail))
    (world.docs / "harbour.txt").write_text("The synthetic harbour fee is EUR 10.00.", encoding="utf-8")
    core = world.build()
    core.start()
    web = None
    try:
        link = atlas_core_link.CoreLink(world.client())
        for source in ("documents", "photos"):
            world.enable(core, source)
        world.wait_indexed(core)
        _indexed(core, "photos")
        web = Website(world.docs, link)
        assert "Filters: time, size, place" in web.call("GET", "/home")

        def search(**filters: str) -> str:
            return web.call("POST", "/chat", {"q": "harbour", **filters})

        def settled(expected: str, **filters: str) -> str:
            """The page once it shows `expected`. Allowing a source also starts the Core's own scan, and a page read during it rightly says "index not complete"."""
            deadline = time.monotonic() + 20
            while expected not in (shown := search(**filters)) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert expected in shown
            return shown

        page = settled("Photos: searched, 1 matched; index complete, 2 items.", since="2023-11-14", until="2023-11-14")
        assert "paris.jpg" in page and "beach.jpg" not in page and "harbour fee" not in page
        assert "<span class='pill'>Photos</span>" in page
        assert "Photos: searched, 1 matched; index complete, 2 items." in page
        assert "Documents: skipped, it cannot apply the time filter; index complete, 16 items." in page
        assert "Mail: not searched, you have not allowed this source." in page
        assert "Finance records and Health records: not part of this search." in page
        assert "value='2023-11-14'" in page

        near = search(lat="48.85", lon="2.35", radius_km="10")
        assert "paris.jpg" in near and "beach.jpg" not in near and "cannot apply the place filter" in near
        big = search(min_kb="1000")
        assert "No matches in the searched sources." in big and "cannot apply the size filter" in big
        small = search(max_kb="1000")
        assert "paris.jpg" in small and "beach.jpg" in small

        plain = settled("Photos: searched, 2 matched; index complete, 2 items.", search_only="1")  # no filter: every source with its counts
        assert "Search results" in plain and "Filters: none" in plain and "harbour fee" in plain
        assert "Photos: searched, 2 matched; index complete, 2 items." in plain  # both photos record a camera named with the word
        assert "Documents: searched, 1 matched; index complete, 16 items." in plain
        assert "Mail: not searched, you have not allowed this source." in plain

        world.enable(core, "mail")
        _indexed(core, "mail")
        settled("Mail: skipped, it cannot apply the time filter; index complete, 1 items.", since="2023-11-01")

        for bad in ({"since": "yesterday"}, {"lat": "48"}, {"min_kb": "2", "max_kb": "1"}):
            refused = search(**bad)
            assert "Nothing was searched" in refused and "Sources searched" not in refused

        assert not core.tasks.ids_in(("queued", "running", "completed", "failed"))  # a filtered search starts no task
    finally:
        if web is not None:
            web.close()
        world.close()
