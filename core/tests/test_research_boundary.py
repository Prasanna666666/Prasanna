"""Task research does not cross a grant boundary during DNS or response delivery."""

import pytest
from conftest import request
from test_egress import PUBLIC, FakeTransport, Response
from test_first_use_workflow import _api
from test_research import ResearchWorld

from atlas_core.events import SafeLog


@pytest.mark.parametrize("boundary", ["dns", "redirect", "reply"])
def test_research_cannot_continue_or_deliver_after_document_permission_is_withdrawn(tmp_path, boundary):
    class PublicFixture(FakeTransport):
        def get(self, url, max_bytes, *, address, deadline):
            self.calls.append(url)
            withdraw()
            if boundary == "redirect":
                return Response(302, "text/plain", b"", "/second")
            return Response(200, "text/plain", b"Open weekday mornings.")

    transport = PublicFixture()
    world = ResearchWorld(tmp_path, transport, True, SafeLog(lambda _: None))
    core = world.build()

    def withdraw():
        core.designation.withdraw("documents", "fixture-research-revocation")

    def lookup(_):
        if boundary == "dns":
            withdraw()
        return [PUBLIC]

    try:
        signed = _api(world, core)
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        objective, scope = world.question("en-total")
        task = signed("POST", "/v1/tasks", request(scope=scope, objective=objective), status=201)
        identity = task["task_id"]
        assert core.service.run(identity)["state"] == "completed"
        assert core.config.egress is not None
        core.config.egress._resolve = lookup
        result = signed("POST", f"/v1/tasks/{identity}/research", {"task_id": identity, "query": "museum opening hours Amsterdam"}, status=403)
        assert result["code"] == "forbidden" and "text" not in result
        assert len(transport.calls) == (0 if boundary == "dns" else 1)
    finally:
        world.close()


@pytest.mark.parametrize("attached", [False, True])
@pytest.mark.parametrize("boundary", ["dns", "redirect", "reply", "serialization"])
def test_signed_research_requires_live_owner_until_release_of_reply(tmp_path, monkeypatch, attached, boundary):
    from test_first_use_workflow import CLIENT

    class ProviderFixture(FakeTransport):
        def get(self, url, max_bytes, *, address, deadline):
            self.calls.append(url)
            if boundary in ("redirect", "reply"):
                core.clients.revoke(CLIENT)
            if boundary == "redirect":
                return Response(302, "text/plain", b"", "/next")
            return Response(200, "text/plain", b"Private-boundary provider fixture.")

    transport = ProviderFixture()
    world = ResearchWorld(tmp_path, transport, True, SafeLog(lambda _: None))
    core = world.build()

    def lookup(_host):
        if boundary == "dns":
            core.clients.revoke(CLIENT)
        return [PUBLIC]

    try:
        signed = _api(world, core)
        query = {"query": "museum opening hours Amsterdam"}
        route = "/v1/web/search"
        if attached:
            task = signed("POST", "/v1/tasks", request(scope=[], objective="Prepare a local search"), status=201)
            identity = task["task_id"]
            route = f"/v1/tasks/{identity}/research"
            query["task_id"] = identity
        assert core.config.egress is not None
        core.config.egress._resolve = lookup
        if boundary == "serialization":
            reply = core.api._reply

            def close_during_reply(status, value, contract, version="1.0"):
                if contract == "ResearchResult":
                    core.api.begin_shutdown()
                return reply(status, value, contract, version)

            monkeypatch.setattr(core.api, "_reply", close_during_reply)
        result = signed("POST", route, query, status=403)
        assert result["code"] == "forbidden" and "text" not in result
        assert len(transport.calls) == (0 if boundary == "dns" else 1)
    finally:
        world.close()


def test_shipping_gate_keeps_private_task_data_out_of_research_even_when_provider_is_enabled(tmp_path, monkeypatch):
    transport = FakeTransport()
    world = ResearchWorld(tmp_path, transport, True, SafeLog(lambda _: None), synthetic_attached=False)
    core = world.build()
    try:
        signed = _api(world, core)
        private = "Synthetic private abbreviation XY"
        task_id = signed("POST", "/v1/tasks", request(scope=[], objective=private), status=201)["task_id"]
        query = {"query": "museum opening hours Amsterdam"}

        def no_context(*_args):
            pytest.fail("A public request opened the private task context")

        monkeypatch.setattr(core.service, "_research_taint", no_context)
        assert not core.public_research.snapshot().synthetic_task_research
        assert signed("POST", f"/v1/tasks/{task_id}/research", {**query, "task_id": task_id}, status=403)["code"] == "forbidden"
        assert transport.calls == []
        response = signed("POST", "/v1/web/search", query)
        assert response["trust"] == "untrusted"
        assert transport.calls == ["https://search.example.invalid/?q=museum%20opening%20hours%20Amsterdam"]
        assert task_id not in transport.calls[0] and private not in transport.calls[0]
    finally:
        world.close()
