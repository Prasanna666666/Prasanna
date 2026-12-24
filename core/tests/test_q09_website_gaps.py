"""PRD-Q09 on the website over a real Core with synthetic data: an Ask that hit the passage limit is not complete, a long voice transcript is
refused and shown rather than cut, and Search only says what it never reads."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_web
from test_memory import MemoryWorld
from test_planner import _run, _world
from test_skill_loop import _script
from test_web_limits import ask, start
from test_web_search_and_records import _search, _start

from atlas_core.coverage import build_coverage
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


def test_an_ask_that_hit_the_passage_limit_is_partial_on_the_answer_and_the_page(world):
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
    assert retriever.result_limit("documents") == 8 and retriever.result_limit("not_configured") is None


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
        status, location, _ = correct("β" * MAX_TEXT_CHARS)
        assert status == 303 and parse_qs(urlsplit(location).query)["draft"] == ["β" * MAX_TEXT_CHARS]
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
