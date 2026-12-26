"""UC-L07 Internet unavailable: with the network gone (name lookups fail, connections drop), ordinary local answering works exactly as before, public web research says honestly that the
Internet cannot be reached (`network_unavailable`, never a refusal, a private-address verdict or a slow answer), and once the network is back research works again in the SAME running
Core, with no restart. A fake network only: no test reaches the Internet."""

from __future__ import annotations

import json
import socket

import pytest
from conftest import KEY
from test_egress import PUBLIC, FakeTransport
from test_research import ResearchWorld

from atlas_core import contracts
from atlas_core.app import Core, CoreConfig
from atlas_core.egress import Denied, EgressGateway, TaintSet
from atlas_core.errors import user_error
from atlas_core.events import SafeLog

pytestmark = pytest.mark.criterion(11)


class Network:
    """A switchable fake network: while it is down every name lookup fails as it does offline, and every connection attempt drops."""

    def __init__(self) -> None:
        self.up, self.lookups = True, 0
        self.transport = FakeTransport()

    def resolve(self, host: str) -> list[str]:
        self.lookups += 1
        if not self.up:
            raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
        return [PUBLIC]

    def drop(self, connections_only: bool = False) -> None:
        self.transport.fail = True
        self.up = connections_only


class OfflineWorld(ResearchWorld):
    def __init__(self, tmp, network: Network, log: SafeLog) -> None:
        super().__init__(tmp, network.transport, True, log)
        self.network = network

    def build(self) -> Core:
        gateway = EgressGateway(self.network.transport, resolve=self.network.resolve, search_url="https://search.example.invalid/?q={query}")
        core = Core(
            CoreConfig(
                data_dir=self.tmp / "core", socket_path=self.sock, task_key=KEY + "t", designation_key=KEY + "d", documents_key=KEY + "o", mail_key=KEY + "m", anchor=self.anchor,
                os_permissions=self.os, clients=self.clients, manifest=self.manifest, model_record_key=b"k" * 32, runtime=self.runtime, documents=("documents", self.docs),
                open_bootstrap=True, clock=self.clock, egress=gateway, live_network=True, log=self.log,
            )
        )  # fmt: skip
        self.cores.append(core)
        return core


@pytest.fixture
def offline(tmp_path):
    events: list[dict] = []
    network = Network()
    world = OfflineWorld(tmp_path, network, SafeLog(lambda line: events.append(json.loads(line))))
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    yield world, core, network, events
    world.close()


def _answer(world, core):
    client = world.client()
    task_id = client.ask(*world.question("en-total"))
    client.result(task_id)
    envelope = core.service.answer_v11(task_id)  # the 1.1 answer: it names the local model that wrote it
    return task_id, {k: envelope[k] for k in ("answer", "citations", "verification", "limitations", "model")}


@pytest.mark.parametrize("connections_only", [False, True], ids=["no-name-lookup", "connections-drop"])
def test_offline_local_answers_are_unaffected_research_says_offline_and_it_recovers_without_a_restart(offline, connections_only):
    world, core, network, events = offline
    _first, online_answer = _answer(world, core)
    network.drop(connections_only)
    _offline_task, offline_answer = _answer(world, core)
    assert (
        offline_answer == online_answer and offline_answer["verification"]["status"] == "verified"
    )  # the same local answer, the same checks, the same local model
    client = world.client()
    with pytest.raises(Exception) as e:
        client.public_only_search("museum opening hours Amsterdam")
    assert getattr(e.value, "code", "") == "network_unavailable"
    assert "cannot reach the Internet" in str(e.value) and "own files" in str(e.value)  # in plain words: offline, and local answers still work
    contracts.validate("ErrorCode", "network_unavailable", "1.1")
    assert network.transport.calls == ([] if not connections_only else ["https://search.example.invalid/?q=museum%20opening%20hours%20Amsterdam"])
    denials = [x for x in events if x["event"] == "egress.decision" and x["decision"] == "deny"]
    assert [x["reason_code"] for x in denials] == ["failed"] and "museum" not in json.dumps(events)  # content-free audit
    # the network comes back: the same running Core researches again, nothing restarted, nothing re-enabled
    network.up, network.transport.fail = True, False
    result = client.public_only_search("museum opening hours Amsterdam")
    assert "museum opens at nine" in result["text"] and (result["trust"], result["authority"]) == ("untrusted", "none")
    assert len(world.cores) == 1 and _answer(world, core)[1] == online_answer


def test_offline_is_reported_as_unavailable_by_the_gateway_not_as_a_private_address():
    network = Network()
    network.up = False
    audit: list = []
    with pytest.raises(Denied) as e:
        EgressGateway(network.transport, resolve=network.resolve, audit=audit.append, search_url="https://search.example.invalid/?q={query}").search(
            "museum opening hours", TaintSet()
        )
    assert e.value.code == "unavailable" and network.transport.calls == []  # before this fix a failed lookup read as `destination_not_public`
    assert [r.status for r in audit] == ["denied:unavailable"]


def test_the_offline_error_is_a_1_1_code_with_a_retryable_user_safe_message():
    error = user_error("network_unavailable", "task0001")
    assert error["retryable"] is True and "Internet" in error["message"]
    assert not any(c in error["message"] for c in "/\\{}<>")


def test_signed_public_research_outage_and_explicit_recovery_do_not_change_personal_answer(tmp_path):
    from conftest import request
    from test_first_use_workflow import _api

    network = Network()
    world = OfflineWorld(tmp_path, network, SafeLog(lambda _: None))
    try:
        core = world.build()
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        question, scope = world.question("en-total")
        call = _api(world, core)
        task = call("POST", "/v1/tasks", request(scope=scope, objective=question), status=201)
        task_id = task["task_id"]
        core.service.run(task_id)
        route = f"/v1/tasks/{task_id}"
        local_answer = call("GET", f"{route}/answer")
        assert local_answer["citations"]
        public_query = {"query": "museum opening hours Amsterdam"}
        network.drop()
        assert call("POST", "/v1/web/search", public_query, status=503)["code"] == "network_unavailable"
        assert not network.transport.calls and local_answer == call("GET", f"{route}/answer")
        network.up, network.transport.fail = True, False
        page = call("POST", "/v1/web/search", public_query)
        assert page["domain"] == "search.example.invalid" and page["retrieved_at"]
        assert "museum opens at nine" in page["text"] and "museum" not in local_answer["answer"]
        assert page["trust"] == "untrusted" and local_answer == call("GET", f"{route}/answer")
    finally:
        world.close()
