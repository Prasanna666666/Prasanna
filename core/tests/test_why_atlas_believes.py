"""UC-007 Why Atlas believes it: every citation, whatever its source type (a PDF page, a Word paragraph, a text note, a message, a Finance or Calendar record), is served over the existing
citations route with one consistent source location, the version of the source (its content hash and its modification or own date) and a short deterministic account of why the
answer rests on it: which cited passages and which of the answer's figures and dates support it, and that code checked them. Real indexes over SYNTHETIC files and records only."""

from __future__ import annotations

import pytest
from conftest import CORPUS, DOC_PAGE1, KEY, World, grant, request
from synthetic_files import docx, pdf
from test_api import Harness
from test_app import MAIL_MESSAGE
from test_documents import build, make

from atlas_core import contracts, explain
from atlas_core.access import AllowAll
from atlas_core.answer import AnswerInput, build_envelope
from atlas_core.evidence import StoredSource, sha256_text
from atlas_core.mail import InMemoryMailbox, MailIndex
from atlas_core.records import InMemoryRecords, Record
from atlas_core.values import LanguageIn

MTIME = 1_763_640_000.0  # 2025-11-20T12:00:00Z
MTIME_ISO = "2025-11-20T12:00:00+00:00"


class Stores:
    """Several real indexes behind one store, as the Core's evidence store is."""

    def __init__(self, *indexes) -> None:
        self.indexes = indexes

    def get(self, source_id: str) -> StoredSource | None:
        for index in self.indexes:
            found = index.get(source_id)
            if found is not None:
                return found
        return None


def _mail_like(tmp_path, name, source):
    index = MailIndex(tmp_path / f"{name}.db", KEY, source, name, access=AllowAll())
    index.scan()
    while index.run(10)["pending"]:
        pass
    return index


def _envelope(answer: str, passages: list[dict], store) -> dict:
    citations = [{"evidence": p["evidence"]} for p in passages]
    item = AnswerInput(
        "task0001", answer, citations, ["documents"], [], [p["evidence"] for p in passages], language=LanguageIn(detected="en", requested="en", confidence=0.95)
    )
    return build_envelope(item, store)


# Two paragraphs of this length never fit one search window (DECISIONS 60), so the cited passage stays one block and keeps its paragraph or section number
PAD = " Unrelated filler sentence." * 36


@pytest.fixture
def sources(tmp_path):
    docs = make(
        tmp_path,
        {
            "report.pdf": pdf([["Cover page."], ["The total due is 1250.50 euro, payable by 2026-03-14."]]),
            "letter.docx": docx(["Dear owner." + PAD, "The deposit of 300.00 euro was returned." + PAD]),
            "note.txt": "Shopping list." + PAD + "\n\nThe gym costs 45.90 euro a month." + PAD,
        },
        times={"report.pdf": MTIME, "letter.docx": MTIME, "note.txt": MTIME},
    )
    build(docs)
    mail = _mail_like(tmp_path, "mail", InMemoryMailbox([MAIL_MESSAGE]))
    finance = _mail_like(
        tmp_path,
        "finance",
        InMemoryRecords("finance", [Record("f1", "finance", "2026-10-15", "Rent October", {"amount": "1412.30", "currency": "EUR", "kind": "expense"})]),
    )
    calendar = _mail_like(
        tmp_path,
        "calendar",
        InMemoryRecords(
            "calendar", [Record("c1", "calendar", "2026-10-20T09:00:00+00:00", "Dentist", {"starts": "2026-10-20T09:00:00+00:00", "location": "Clinic"})]
        ),
    )
    yield docs, mail, finance, calendar
    for index in (docs, mail, finance, calendar):
        index.close()


def _one(index, source_type, words, part=None):
    found = [p for p in index.search(source_type, words) if part is None or p["evidence"]["locator"].get("message_part") == part]
    assert found, words
    return found[0]


def test_every_source_type_answers_where_which_version_and_why_in_the_same_strict_shape(sources):
    docs, mail, finance, calendar = sources
    store = Stores(docs, mail, finance, calendar)
    page = _one(docs, "documents", "total due payable")
    paragraph = _one(docs, "documents", "deposit returned")
    section = _one(docs, "documents", "gym month")
    message = _one(mail, "mail", "quarterly service")
    rent = _one(finance, "finance", "rent october", "body")
    rent_title = _one(finance, "finance", "rent october", "headers")
    dentist = _one(calendar, "calendar", "dentist", "body")
    passages = [page, paragraph, section, message, rent, dentist]
    envelope = _envelope("The total due is 1250.50 euro by 2026-03-14; the deposit of 300.00 euro came back and rent was 1412.30 euro.", passages, store)
    out = [explain.inspect(envelope, i, p["evidence"], store) for i, p in enumerate(passages)]
    for i, value in enumerate(out):
        served = {"citation_index": i, "text": "x", "evidence": passages[i]["evidence"], **value}
        contracts.validate("PassageText", served, "1.1")  # one strict shape for every source type
        assert (
            value["version"]["version_sha256"] == passages[i]["evidence"]["version_sha256"] == sha256_text(store.get(passages[i]["evidence"]["source_id"]).text)
        )
        assert value["why"]["checked"] is True and value["why"]["cited_sources"] == 6
    assert [o["location"] for o in out] == [
        {"kind": "page", "page": 2},  # the PDF page
        {"kind": "paragraph", "paragraph": 2},  # the second paragraph of the Word document
        {"kind": "section", "section": 2},  # a block of a plain-text note
        {"kind": "message_text"},
        {"kind": "record_fields", "fields": ["title", "amount", "currency", "kind"]},  # field NAMES, never a value
        {"kind": "record_fields", "fields": ["title", "starts", "location"]},
    ]
    assert [o["version"]["dated_kind"] for o in out] == ["file_modified"] * 3 + ["message_date", "record_date", "record_date"]
    assert out[0]["version"]["dated"] == MTIME_ISO and out[3]["version"]["dated"] == "2026-03-14T09:30:00+00:00"
    figures = [s["figures"] for s in out[0]["why"]["supports"]]
    assert figures == [["1250.50"], ["300.00"], [], ["1250.50"], ["1412.30"], []]  # which figure of the answer each passage states, found by code
    assert out[0]["why"]["supports"][0]["dates"] == ["2026-03-14"]
    summary = out[0]["why"]["summary"]
    assert "page 2" in summary and "1250.50" in summary and "checked by code" in summary and MTIME_ISO in summary
    assert "the record's title, amount, currency and kind" in out[4]["why"]["summary"]
    assert explain.location(rent_title["evidence"], store.get(rent_title["evidence"]["source_id"])) == {
        "kind": "record_fields",
        "fields": ["title"],
    }  # the stored title line


def test_the_account_is_deterministic_and_a_passage_whose_source_changed_shows_as_not_checked(sources, tmp_path):
    docs, mail, *_ = sources
    store = Stores(docs, mail)
    page, message = _one(docs, "documents", "total due payable"), _one(mail, "mail", "quarterly service")
    envelope = _envelope("The total due is 1250.50 euro.", [page, message], store)
    first = explain.inspect(envelope, 1, message["evidence"], store)
    assert first == explain.inspect(envelope, 1, message["evidence"], store)  # same facts, same words
    assert first["why"]["verification"] == "verified" and "Every figure and date in the answer was found" in first["why"]["summary"]
    (tmp_path / "docs" / "report.pdf").write_bytes(pdf([["Cover page."], ["The total due is 9999.99 euro."]]))  # the PDF changed on disk
    after = explain.inspect(envelope, 1, message["evidence"], store)
    assert [s["checked"] for s in after["why"]["supports"]] == [False, True] and after["why"]["supports"][0]["figures"] == []
    assert "could not recheck every cited passage" in after["why"]["summary"]
    assert "Every figure and date" not in after["why"]["summary"]
    assert explain.inspect(envelope, 0, page["evidence"], store) is None  # the changed source itself is never explained from its old text


def test_figures_the_answer_does_not_get_from_any_passage_are_said_plainly(sources):
    docs, *_ = sources
    page = _one(docs, "documents", "total due payable")
    envelope = _envelope("The total due is 1250.50 euro and 777.77 was paid.", [page], docs)
    value = explain.inspect(envelope, 0, page["evidence"], docs)
    assert value["why"]["unproven_figures"] == [777.77] and value["why"]["verification"] == "partially_verified"
    assert value["why"]["supports"][0]["figures"] == ["1250.50"]
    assert "Some figures or dates in the answer were not found in any cited passage." in value["why"]["summary"]


def test_the_citations_route_serves_location_version_and_why_validated_against_the_1_1_contract(tmp_path):
    world = World(tmp_path, [grant("documents")])
    store = world.sources.sources
    doc = CORPUS[0]
    store[doc.source_id] = StoredSource(doc.source_id, doc.source_type, doc.text, page_starts=doc.page_starts, blocks=doc.blocks, dated=MTIME_ISO, form="pdf")
    record = world.run_new(request(["documents"]))
    assert record["state"] == "completed"
    status, body = Harness(world).json(
        "GET", f"/v1/tasks/{record['task_id']}/citations/0", version="1.1"
    )  # the Harness checks every response against its contract
    assert status == 200
    contracts.validate("PassageText", body, "1.1")
    assert body["text"] == DOC_PAGE1 and body["location"] == {"kind": "page", "page": 1}
    assert body["version"] == {"version_sha256": sha256_text(doc.text), "dated_kind": "file_modified", "dated": MTIME_ISO}
    assert body["why"]["checked"] is True and body["why"]["supports"] == [
        {"citation": 0, "source_type": "documents", "checked": True, "figures": ["1250.50"], "dates": []}
    ]
    assert body["why"]["summary"].startswith("This passage is from page 1 in your documents, as the file was on 2025-11-20T12:00:00+00:00.")
    assert not any("1250.50" in line or "page 1" in line for line in world.lines)  # nothing of it is logged


@pytest.mark.parametrize(
    ("bad", "where"),
    [({"kind": "page"}, "location"), ({"kind": "record_fields", "fields": ["Amount: 12"]}, "location"), ({"kind": "message_text", "page": 1}, "location")],
)
def test_the_contract_is_strict_about_the_location(bad, where):
    good = {
        "citation_index": 0, "text": "x", "evidence": {"source_id": "doc00001", "source_type": "documents", "version_sha256": "0" * 64, "locator": {"kind": "span_only"}, "span": {"start": 0, "end": 1}},
        "location": {"kind": "whole_source"}, "version": {"version_sha256": "0" * 64, "dated_kind": "unknown"},
        "why": {"verification": "verified", "checked": True, "supports": [], "cited_sources": 1, "unproven_figures": [], "unproven_dates": [], "summary": "s"},
    }  # fmt: skip
    contracts.validate("PassageText", good, "1.1")
    with pytest.raises(contracts.ContractError):
        contracts.validate("PassageText", {**good, where: bad}, "1.1")
    with pytest.raises(contracts.ContractError):
        contracts.validate(
            "PassageText", {**good, "version": {"version_sha256": "0" * 64, "dated_kind": "file_modified"}}, "1.1"
        )  # a date kind without its date


def test_support_uses_the_same_figure_classification_as_verification():
    from kit.audit import supported_figure_labels, unproven_figures

    answer = "In 2026, my fees were 5 EUR and my balance was −20 EUR across 3 records."
    assert unproven_figures(answer, ["Fee: 5.00 EUR. Balance: (20.00) EUR."]) == []
    assert supported_figure_labels(answer, "Fee: 5.00 EUR. Balance: (20.00) EUR. Year 2026. 3 records.") == ["5", "-20"]
    assert supported_figure_labels(answer, "Fee: 5.00 EUR. Balance: 20.00 EUR.") == ["5"]


def test_paired_phone_citation_can_explain_own_answer_but_not_after_source_withdrawal(tmp_path):
    import json

    from test_operations_api import OpsWorld

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    w = OpsWorld(tmp_path)
    core = w.build()
    try:
        w.enable(core, "documents")
        docs = next(iter(core.indexes.values()))
        docs.scan()
        while docs.run(20)["pending"]:
            pass
        question, scope = w.question("en-total")

        def call(method, path, body=None):
            raw = b"" if body is None else json.dumps(body).encode()
            headers = sign_request(w.device_key, "phone-device-0001", method, path, raw, w.clock(), version="1.1")
            return core.api.handle(Request(method, path, headers, raw))

        response = call("POST", "/v1/tasks", request(scope=scope, objective=question))
        assert response.status == 201
        task = json.loads(response.body)["task_id"]
        core.service.run(task)
        route = f"/v1/tasks/{task}/citations/0"
        citation = call("GET", route)
        assert citation.status == 200 and json.loads(citation.body)["why"]["checked"]
        contracts.validate("PassageText", json.loads(citation.body), "1.1")
        core.designation.withdraw("documents", "withdraw-before-phone-citation")
        assert call("GET", route).status == 404  # explicit withdrawal purged the former citation
    finally:
        w.close()
