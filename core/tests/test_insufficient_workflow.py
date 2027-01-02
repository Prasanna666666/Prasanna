"""One real signed Ask when files are unreadable and Mail is not connected."""

import json

from atlas_client import render
from conftest import request
from test_app import World
from test_first_use_workflow import CLIENT, _api

from atlas_core.answer import NO_EVIDENCE_TEXT
from atlas_core.contracts import validate
from atlas_core.gate import ModelAnswer


def test_unreadable_documents_and_ungranted_mail_do_not_produce_an_answer(tmp_path):
    world = World(tmp_path, mail=True)
    try:
        for path in world.docs.iterdir():
            path.unlink()
        (world.docs / "unsupported-fact.atlas-example").write_bytes(b"Unsupported-content-sentinel")
        world.clients.register(CLIENT, world.key.public_key(), owner=True)
        core = world.build()
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        call = _api(world, core)
        calls = []

        def planner(model_id, context, max_context, should_stop=lambda: False):
            calls.append((context.purpose, context.sources, context.passages))
            return ModelAnswer(text='{"lookups": [{"source": "mail", "query": "Unsupported-content-sentinel"}]}')  # a source that was never granted

        world.runtime.complete = planner
        query = "What does this document say about Unsupported-content-sentinel?"
        task = call("POST", "/v1/tasks", request(scope=["documents", "mail"], objective=query), status=201)
        task_id = task["task_id"]
        assert core.service.run(task_id)["state"] == "partially_completed"
        result = call("GET", f"/v1/tasks/{task_id}/answer")
        validate("AnswerEnvelope", result, "1.1")
        assert result["answer"] == NO_EVIDENCE_TEXT and result.get("model") is None
        assert render(result)["model_line"] == "No model was recorded for this result."
        assert result["verification"]["status"] == "unverified" and not result["citations"]
        assert "partial_work" in result["limitations"]
        assert result["coverage"]["state"] != "complete"
        assert {item["source_type"] for item in result["not_searched"]} == {"mail", "mail_attachment"}
        assert "Unsupported-content-sentinel" not in json.dumps(result)
        assert calls == [
            ("plan", ("documents",), ()),
            ("reply", (), ()),
        ]  # the model plans, then replies seeing no content; a reply that is not one is not shown
        plan = core.service._d.store.checkpoint(task_id)[1]["chat_plan"]
        assert plan["reason"] == "source_not_permitted" and plan["proposed"] is False and plan["queries"] == {}  # the plan cannot widen the grant
    finally:
        world.close()
