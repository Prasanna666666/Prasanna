"""PRD-Q09 on the website over a real Core with synthetic data: an Ask that hit the passage limit is not complete, a long voice transcript is
refused and shown rather than cut, and Search only says what it never reads."""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode

import pytest

from atlas_core import documents

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_web
from conftest import KEY
from test_domains import fin
from test_memory import MemoryWorld
from test_planner import _run, _world
from test_reviewed_domain_ask import Fixture
from test_skill_loop import _script
from test_web_compare_and_filters import LEASE, QUESTION, Website, _indexed
from test_web_limits import ask, start
from test_web_search_and_records import _search, _start

from atlas_core.contracts import validate
from atlas_core.coverage import build_coverage
from atlas_core.records import InMemoryRecords
from atlas_core.speech import MAX_TEXT_CHARS, SpeechInput

LIMIT_SENTENCE = "only part of it was used, because a search or listing limit was reached"


@pytest.fixture
def world(tmp_path):
    w = MemoryWorld(tmp_path)
    yield w
    w.close()


def _start_with_only(world, files):
    for fixture in world.docs.iterdir():
        fixture.unlink()
    return start(world, files)


def _asked(world, files):
    core, link = _start_with_only(world, files)
    world.runtime.current = "warranty"
    world.runtime.scripts["warranty"] = {"mode": "honest", "answer": "Warranty number 0.", "quote": "Warranty number 0", "lang": "en"}
    task_id, page = ask(core, link, "warranty number?")
    return core.service.answer_v11(task_id), page


def test_an_ask_that_hit_the_passage_limit_is_partial_on_the_answer_and_the_page(world, monkeypatch):
    monkeypatch.setattr(documents, "RESULT_LIMIT", 8)  # the limit is 100 passages (DECISIONS 60); a small one keeps the case to a few files
    monkeypatch.setattr(documents.DocumentIndex, "result_limit", 8)
    answer, page = _asked(world, {f"note{n}.txt": f"Warranty number {n} is synthetic." for n in range(12)})
    assert answer["coverage"]["state"] == "partial" and answer["coverage"]["total"] is None
    assert answer["coverage"]["sources"] == [{"source_type": "documents", "state": "partial", "searched": 12, "total": None}]
    assert "partial_work" in answer["limitations"]
    assert f"documents: {LIMIT_SENTENCE}" in page


def test_an_ask_under_the_passage_limit_still_reads_complete(world):
    answer, page = _asked(world, {f"note{n}.txt": f"Warranty number {n} is synthetic." for n in range(3)})
    assert answer["coverage"]["state"] == "complete" and answer["coverage"]["total"] == 3
    assert "partial_work" not in answer["limitations"]
    assert LIMIT_SENTENCE not in page and "documents: fully checked (3 of 3 checked)" in page


def test_every_index_reports_its_own_limit_to_the_gate(world):
    core, _link = start(world, {"boiler.txt": "Synthetic."})
    retriever = core.service._d.retriever
    assert {name: retriever.result_limit(name) for name in core.indexes} == {name: index.result_limit for name, index in core.indexes.items()}
    assert retriever.result_limit("documents") == documents.RESULT_LIMIT == 100 and retriever.result_limit("not_configured") is None


def test_the_models_own_search_does_not_drop_the_limit_the_first_search_hit(tmp_path):
    world_, core, _, _searched = _world(tmp_path, "not json")
    try:
        retriever = core.service._d.retriever
        real = retriever.search

        capped = {"documents"}  # the first search hits the documents limit, the model's own search hits the notes limit

        def search(source_type, query):
            if query == "passport":
                capped.clear()
                capped.add("notes")
            return real(source_type, query)

        retriever.search = search
        retriever.result_limit = lambda source_type: 1 if source_type in capped else None
        _script(world_, core, [{"skill": "search-sources", "args": {"query": "passport"}}, {"answer": "Landlord notes.", "cite_text": "Landlord notes"}])
        record = _run(world_, core)
        states = {row["source_type"]: row["state"] for row in core.service.answer_v11(record["task_id"])["coverage"]["sources"]}
        assert states == {"documents": "partial", "notes": "partial"}
    finally:
        world_.close()


def test_a_result_limit_never_hides_an_unfinished_scan():
    report = {"searched": 1, "total": 2, "pending": 0, "failed": 0, "scan_complete": False, "paused": None, "result_limited": True}
    coverage = build_coverage(("documents",), {"documents": lambda: report}, datetime(2026, 12, 20, tzinfo=UTC))
    assert coverage["state"] == "indexing" and coverage["total"] is None


class _Heard:
    on_device = True

    def __init__(self, text):
        self.text = text

    def transcribe(self, audio):
        return [{"text": self.text, "confidence": 0.95}]


def _post(web, path, body, content_type):
    connection = HTTPConnection("127.0.0.1", web.server.server_port, timeout=60)
    connection.request("POST", path, body, {"Cookie": f"{atlas_web.COOKIE}={web.site.token}", "Content-Type": content_type})
    reply = connection.getresponse()
    out = reply.status, reply.headers.get("Location"), reply.read().decode()
    connection.close()
    return out


def test_a_voice_transcript_over_the_limit_is_refused_and_shown_whole_never_cut(tmp_path):
    world_, _core, _link, web = _start(tmp_path)
    try:
        long = " ".join(["synthetic"] * 250) + " lastword"
        assert len(long) > MAX_TEXT_CHARS
        web.site.speech = SpeechInput(_Heard(long))
        status, _, body = _post(web, "/voice/listen", b"RIFF synthetic", "audio/wav")
        answer = json.loads(body)
        assert status == 200 and answer["status"] == "type_instead" and answer["code"] == "transcript_too_long"
        assert answer["text"] == long and "draft_id" not in answer and web.site.speech.pending() == 0
        assert f"{len(long)} characters" in answer["message"] and "Nothing was used" in answer["message"]
        assert "q.textContent=j.text" in web.call("GET", "/voice")
    finally:
        web.close()
        world_.close()


def test_a_voice_correction_is_used_whole_or_refused_never_cut(tmp_path):
    world_, _core, _link, web = _start(tmp_path)
    try:
        web.site.speech = SpeechInput(_Heard("pay the bill"))
        draft = json.loads(_post(web, "/voice/listen", b"RIFF synthetic", "audio/wav")[2])["draft_id"]

        def correct(text):
            return _post(web, "/voice/review", urlencode({"draft_id": draft, "text": text}), "application/x-www-form-urlencoded")

        status, _, body = correct("α" * (MAX_TEXT_CHARS + 1))  # percent-encoded this is far over the ordinary form limit
        assert status == 409 and "longer than 2000 characters" in json.loads(body)["message"] and web.site.speech.pending() == 1
        status, location, rendered = correct("β" * MAX_TEXT_CHARS)
        assert status == 200 and not location and ("β" * MAX_TEXT_CHARS) in rendered
    finally:
        web.close()
        world_.close()


def test_search_only_says_hidden_folders_and_links_are_not_read(tmp_path):
    world_, _core, _link, web = _start(tmp_path)
    try:
        (world_.docs / ".private").mkdir()
        (world_.docs / ".private" / "hidden.txt").write_text("A synthetic quokka.\n", encoding="utf-8")
        outside = tmp_path / "outside.txt"
        outside.write_text("Another synthetic quokka.\n", encoding="utf-8")
        (world_.docs / "linked.txt").symlink_to(outside)
        page = _search(web, "quokka")
        assert "No matching line in the files read." in page
        assert "Hidden files and folders (names starting with a dot) and links (symlinks) are not read." in page
    finally:
        web.close()
        world_.close()


def _rent_records(count):
    return [fin(f"r{n}", f"2026-10-{n + 1:02d}", "412.30") for n in range(count)]


def _compare(tmp_path, count):
    """Home's compare workflow over a real Core with `count` synthetic Finance records. Returns the reply and the page."""
    records = {"finance": (InMemoryRecords("finance", _rent_records(count)), KEY + "fin")}
    world_ = MemoryWorld(tmp_path, records=records)
    (world_.docs / "lease.txt").write_text(LEASE, encoding="utf-8")
    world_.runtime.current = "lease"
    world_.runtime.scripts["lease"] = {"mode": "honest_all", "lang": "en", "answer": "The records differ.", "quotes": ["EUR 425.00", "412.30"]}
    core = world_.build()
    core.start()
    web = None
    try:
        link = atlas_core_link.CoreLink(world_.client())
        web = Website(world_.docs, link)
        for source in ("finance", "documents"):
            world_.os.set(source, "granted")
            assert link.enable(source, f"nonce-q09-{source}") is not None
        _indexed(core, "finance")
        form = {"file": "lease.txt", "question": QUESTION}
        digest = re.search(r"name='digest' value='([0-9a-f]{64})'", web.call("POST", "/compare/review", form)).group(1)
        page = web.call("POST", "/compare/run", form | {"digest": digest})
        kept = list(web.site.comparisons.values())
        assert len(kept) == 1, page
        return kept[0]["report"], page
    finally:
        if web is not None:
            web.close()
        world_.close()


@pytest.mark.parametrize("count", [8, 12])
def test_a_comparison_whose_record_search_hit_the_limit_says_so_and_is_not_complete(tmp_path, count):
    report, page = _compare(tmp_path, count)
    assert report["search_limit_reached"] is True and report["left_out"] >= 6
    assert report["coverage"][0] == {"source_type": "finance", "total": count, "searched": count, "complete": False}
    assert "The Finance search reached its limit: other matching records may exist and were not read." in page
    assert f"Finance records: {count} of {count} searched, not complete." in page


def test_a_comparison_under_the_record_limit_is_still_complete(tmp_path):
    report, page = _compare(tmp_path, 1)
    assert "search_limit_reached" not in report and report["coverage"][0]["complete"] is True
    assert "reached its limit" not in page and "Finance records: 1 of 1 searched, complete." in page


def test_the_provider_message_reply_with_left_out_records_and_a_limited_search_is_valid_for_the_contract():
    reply = {
        "status": "verified_quotes",
        "original_sha256": "a" * 64,
        "domain": "finance",
        "mail_quotes": ["synthetic"],
        "domain_citations": [
            {
                "evidence": {
                    "source_id": "m" + "0" * 24,
                    "source_type": "finance",
                    "version_sha256": "b" * 64,
                    "locator": {"kind": "span_only"},
                    "span": {"start": 0, "end": 9},
                },
                "quote": "synthetic",
            }
        ],
        "left_out": 6,
        "search_limit_reached": True,
    }
    validate("ProviderDomainEvidence", reply | {"document_sha256": "c" * 64, "document_quotes": ["synthetic"]}, "1.1")


@pytest.mark.parametrize(("returned", "expected"), [(7, False), (8, True)])
def test_a_reviewed_domain_search_returning_exactly_the_limit_counts_as_possibly_more(returned, expected):
    class Exact(Fixture):
        result_limit = 8

        def search(self, source_type, query):
            for _ in range(returned):
                yield from Fixture.search(self, source_type, query)

    exact = Exact()
    report, _ = exact.ask.answer(exact.request, lambda: True)
    assert report["status"] == "verified_quotes" and report.get("search_limit_reached", False) is expected
