"""Demonstrate the normal signed Ask path across explicit synthetic sensitive scopes."""

from test_domains import DomainWorld, FakeTransport
from test_first_use_workflow import _api


def test_signed_health_finance_and_documents_answer_keeps_per_source_grants_and_citations(tmp_path):
    transport = FakeTransport()
    w = DomainWorld(tmp_path, transport=transport, live=True)
    question = "What are the recorded resting heart rate, October rent payment, and printer warranty months?"
    (w.docs / "printer-note.txt").write_text("The recorded printer warranty is 24 months.", encoding="utf-8")
    try:
        core = w.build()
        ask = _api(w, core)
        w.enable(core, "documents", "health", "finance")
        for source in ("documents", "health", "finance"):
            core.indexes[source].scan()
            core.indexes[source].run(100)
        template = {
            "objective": question,
            "source_scope": ["documents", "health", "finance"],
            "budget": {"max_seconds": 60, "max_retries": 0},
            "idempotency_key": "owner-sensitive-explicit-preview",
        }
        assert core._open_scope() == ["documents"]  # automatic review never selects either private source
        w.runtime.current = "mixed-private"
        w.runtime.scripts["mixed-private"] = {
            "mode": "honest_all",
            "lang": "en",
            "answer": "Resting heart rate was 61 bpm; rent payment was 412.30 EUR; printer warranty was 24 months.",
            "quotes": ["24 months", "412.30", "61"],
        }
        queued = ask("POST", "/v1/tasks", template, status=201)
        task_id = queued["task_id"]
        core.service.run(task_id)
        path = f"/v1/tasks/{task_id}"
        answer = ask("GET", f"{path}/answer")
        assert answer["verification"]["status"] == "verified", answer
        assert {c["evidence"]["source_type"] for c in answer["citations"]} == {"documents", "health", "finance"}
        health_position = next(i for i, c in enumerate(answer["citations"]) if c["evidence"]["source_type"] == "health")
        assert "61" in ask("GET", f"{path}/citations/{health_position}")["text"]
        ask("POST", f"{path}/research", {"task_id": task_id, "query": "general information"}, status=403)
        assert not transport.calls
        core.designation.withdraw("health", "withdraw-explicit-health")
        withdrawn = ask("GET", f"{path}/answer")
        assert "answer_withheld" in withdrawn["limitations"] and "61 bpm" not in withdrawn["answer"]
        assert withdrawn["citations"] == []
    finally:
        w.close()
