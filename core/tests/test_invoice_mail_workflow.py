"""Portable SRC-07 software acceptance, using real Core indexes and signed requests."""

from __future__ import annotations

import json

from conftest import request
from test_app import MAIL_MESSAGE, OLDER_MESSAGE, World

from atlas_core.api import Request
from atlas_core.contracts import validate
from atlas_core.identity import sign_request
from atlas_core.mail import InMemoryMailbox

CLIENT = "client-mac-0001"


def _indexed_core(w: World):
    w.mailbox = InMemoryMailbox([MAIL_MESSAGE, OLDER_MESSAGE])
    w.clients.register(CLIENT, w.key.public_key(), owner=True)
    (w.docs / "synthetic-invoice-v1.txt").write_text("Invoice ORCHID-2041 original total is 675.50 euro.", encoding="utf-8")
    (w.docs / "synthetic-invoice-v2.txt").write_text("Invoice ORCHID-2041 revised total is 710.25 euro.", encoding="utf-8")
    w.runtime.current = "invoice-versions"
    w.runtime.scripts[w.runtime.current] = {
        "mode": "honest_all",
        "lang": "en",
        "answer": "Invoice ORCHID-2041 original total was 675.50 euro; invoice ORCHID-2041 revised total was 710.25 euro. These amounts differ.",
        "quotes": ["675.50 euro", "710.25 euro"],
    }
    core = w.build()
    w.enable(core, "documents", "mail")
    for index in core.indexes.values():
        index.scan()
        while index.run(20)["pending"]:
            pass
    return core


def test_real_core_finds_older_mail_and_cites_both_invoice_versions_exactly(tmp_path):
    w = World(tmp_path, mail=True)
    try:
        core = _indexed_core(w)

        def call(method, route, body=None):
            data = b"" if body is None else json.dumps(body).encode()
            headers = sign_request(w.key, CLIENT, method, route, data, w.clock(), version="1.1")
            response = core.api.handle(Request(method, route, headers, data))
            assert response.status == (201 if route == "/v1/tasks" else 200)
            return json.loads(response.body)

        found = call("POST", "/v1/library/search", {"query": "boiler service", "scope": ["mail"]})
        validate("LibraryResult", found, "1.1")
        assert found["state"] == "results"
        assert found["results"][0]["title"] == "Boiler service visit"
        task = call("POST", "/v1/tasks", request(objective="Compare the original and revised totals for invoice ORCHID-2041."))
        task_id = task["task_id"]
        outcome = core.service.run(task_id)
        envelope = call("GET", f"/v1/tasks/{task_id}/answer")
        validate("AnswerEnvelope", envelope, "1.1")
        assert outcome["state"] == "completed", envelope
        assert "675.50" in envelope["answer"] and "710.25" in envelope["answer"] and "differ" in envelope["answer"]
        assert {"675.50 euro", "710.25 euro"} <= {c["quote"] for c in envelope["citations"]}
        quotes = [c["quote"] for c in envelope["citations"]]
        first, second = [call("GET", f"/v1/tasks/{task_id}/citations/{quotes.index(quote)}") for quote in ("675.50 euro", "710.25 euro")]
        for passage in (first, second):
            validate("PassageText", passage, "1.1")
        assert first["evidence"]["source_id"] != second["evidence"]["source_id"]
        assert "original total" in first["text"] and "675.50" in first["text"]
        assert "revised total" in second["text"] and "710.25" in second["text"]
    finally:
        w.close()
