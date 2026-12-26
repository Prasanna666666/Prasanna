"""CON-01 (PRD-4-22): the owner registers an MCP adapter through the signed owner route: declare, verify, approve, install. A paired device cannot
declare, verify, approve or install one, and an adapter that is not approved and verified is never installed. Synthetic server only, loopback."""

from __future__ import annotations

import json

import pytest
from conftest import World
from test_api import Harness

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.mcp_connector import McpAdapter, McpOwnerPort, McpServers, registration_digest

ADDRESS = "http://127.0.0.1:8765/mcp"
TOKEN = "synthetic-token-never-echoed"
DECLARATION = {
    "name": "tasks-server",
    "connector": "work",
    "destinations": ["127.0.0.1"],
    "read_tools": [{"scope": "tasks", "tool": "list_tasks"}],
    "write_tools": [{"action": "post_message", "tool": "send_message"}],
}


class FakeMcp:
    """A synthetic MCP server: advertises the tools it is given and answers tools/list only."""

    def __init__(self, tools=("list_tasks", "send_message")):
        self.tools = tools
        self.calls = 0

    def __call__(self, method, url, headers, body):
        self.calls += 1
        request = json.loads(body)
        assert request["method"] == "tools/list"
        advertised = [{"name": name} for name in self.tools]
        return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {"tools": advertised}}).encode()


def setup(tmp_path, transport=None):
    world = World(tmp_path, [])
    hub = ConnectorHub(ActionGateway(world.clock), MemorySecrets())
    port = McpOwnerPort(McpServers(), hub, transport or FakeMcp())
    owner, phone = Harness(world), Harness(world, owner=False)
    owner.api._adapters = phone.api._adapters = port
    return owner, phone, hub, port


def installed(hub, connector="work"):
    return isinstance(hub._adapters.get(connector), McpAdapter)


def test_a_paired_device_cannot_declare_verify_approve_or_install_an_adapter(tmp_path):
    owner, phone, hub, port = setup(tmp_path)
    assert phone.json("GET", "/v1/connectors/adapters", version="1.1")[0] == 403
    assert phone.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.1")[0] == 403
    assert owner.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.1")[0] == 200  # the owner's own declaration works
    digest = port.listing()["adapters"][0]["digest"]
    assert phone.json("POST", "/v1/connectors/adapters/tasks-server/verify", {"address": ADDRESS, "token": TOKEN}, version="1.1")[0] == 403
    assert phone.json("POST", "/v1/connectors/adapters/tasks-server/approve", {"digest": digest}, version="1.1")[0] == 403
    assert phone.json("POST", "/v1/connectors/adapters/tasks-server/install", {}, version="1.1")[0] == 403
    assert not installed(hub)
    assert port.listing()["adapters"][0]["approved"] is False


def test_an_unsigned_request_is_refused_and_declares_nothing(tmp_path):
    owner, _phone, _hub, port = setup(tmp_path)
    assert owner.json("POST", "/v1/connectors/adapters", DECLARATION, sign=False, version="1.1")[0] == 401
    assert port.listing() == {"adapters": []}


def test_the_owner_declares_verifies_approves_and_installs_in_that_order(tmp_path):
    transport = FakeMcp()
    owner, _phone, hub, port = setup(tmp_path, transport)
    status, declared = owner.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.1")
    assert status == 200
    assert declared["name"] == "tasks-server" and declared["approved"] is False and declared["verified"] is False
    assert declared["tools"] == ["list_tasks", "send_message"]
    digest = declared["digest"]
    assert digest == registration_digest(port._servers._configs["tasks-server"])

    # install before verification and approval is refused, and nothing is installed
    assert owner.json("POST", "/v1/connectors/adapters/tasks-server/install", {}, version="1.1")[0] == 403
    assert not installed(hub)

    # approval before verification is refused
    assert owner.json("POST", "/v1/connectors/adapters/tasks-server/approve", {"digest": digest}, version="1.1")[0] == 403

    status, verdict = owner.json("POST", "/v1/connectors/adapters/tasks-server/verify", {"address": ADDRESS, "token": TOKEN}, version="1.1")
    assert status == 200 and verdict == {"name": "tasks-server", "verdict": "ok", "missing_tools": [], "digest": digest}
    assert transport.calls == 1  # one tools/list request, nothing else
    assert TOKEN not in json.dumps(verdict)  # the token is never echoed

    assert owner.json("POST", "/v1/connectors/adapters/tasks-server/install", {}, version="1.1")[0] == 403  # verified is not approved
    assert not installed(hub)

    status, approved = owner.json("POST", "/v1/connectors/adapters/tasks-server/approve", {"digest": digest}, version="1.1")
    assert status == 200 and approved["approved"] is True and approved["verified"] is True
    assert not installed(hub)  # approval alone installs nothing

    status, state = owner.json("POST", "/v1/connectors/adapters/tasks-server/install", {}, version="1.1")
    assert status == 200 and state["approved"] is True and state["connector"] == "work"
    assert installed(hub)
    assert TOKEN not in json.dumps(state)


def test_approval_is_bound_to_the_checked_form(tmp_path):
    owner, _phone, hub, port = setup(tmp_path)
    digest = owner.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.1")[1]["digest"]
    owner.json("POST", "/v1/connectors/adapters/tasks-server/verify", {"address": ADDRESS, "token": TOKEN}, version="1.1")
    wrong = "0" * 64
    assert owner.json("POST", "/v1/connectors/adapters/tasks-server/approve", {"digest": wrong}, version="1.1")[0] == 403
    assert port.listing()["adapters"][0]["approved"] is False
    assert owner.json("POST", "/v1/connectors/adapters/tasks-server/install", {}, version="1.1")[0] == 403
    assert not installed(hub)
    assert owner.json("POST", "/v1/connectors/adapters/tasks-server/approve", {"digest": digest}, version="1.1")[0] == 200


def test_a_server_missing_a_mapped_tool_is_not_verified_and_cannot_be_approved(tmp_path):
    owner, _phone, hub, _port = setup(tmp_path, FakeMcp(tools=("list_tasks",)))
    digest = owner.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.1")[1]["digest"]
    status, verdict = owner.json("POST", "/v1/connectors/adapters/tasks-server/verify", {"address": ADDRESS, "token": TOKEN}, version="1.1")
    assert status == 200 and verdict["verdict"] == "tool_missing" and verdict["missing_tools"] == ["send_message"]
    assert owner.json("POST", "/v1/connectors/adapters/tasks-server/approve", {"digest": digest}, version="1.1")[0] == 403
    assert not installed(hub)


def test_an_address_outside_the_declared_destinations_is_never_contacted(tmp_path):
    transport = FakeMcp()
    owner, _phone, _hub, _port = setup(tmp_path, transport)
    owner.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.1")
    status, verdict = owner.json(
        "POST", "/v1/connectors/adapters/tasks-server/verify", {"address": "http://192.0.2.9/mcp", "token": TOKEN}, version="1.1"
    )
    assert status == 200 and verdict["verdict"] == "unreachable"
    assert transport.calls == 0


@pytest.mark.parametrize(
    "bad",
    [
        {**DECLARATION, "read_tools": [{"scope": "no_such_scope", "tool": "list_tasks"}]},  # a scope the catalogue entry does not have
        {**DECLARATION, "write_tools": [{"action": "purchase", "tool": "buy"}]},  # an action the catalogue entry does not have
        {**DECLARATION, "read_tools": [{"scope": "tasks", "tool": "a"}, {"scope": "tasks", "tool": "b"}]},  # two tools for one scope
        {**DECLARATION, "connector": "no_such_entry"},
        {**DECLARATION, "name": "Bad Name"},
        {**DECLARATION, "destinations": []},
        {**DECLARATION, "unexpected": True},  # a field the contract does not have
    ],
)
def test_a_malformed_or_out_of_catalogue_declaration_is_refused(tmp_path, bad):
    owner, _phone, _hub, port = setup(tmp_path)
    status, _body = owner.json("POST", "/v1/connectors/adapters", bad, version="1.1")
    assert status in (400, 403)
    assert port.listing() == {"adapters": []}


def test_an_unknown_adapter_cannot_be_installed_and_a_get_lists_the_declared_ones(tmp_path):
    owner, _phone, _hub, _port = setup(tmp_path)
    assert owner.json("POST", "/v1/connectors/adapters/nobody-here/install", {}, version="1.1")[0] == 403  # refused like any unapproved one
    owner.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.1")
    status, listing = owner.json("GET", "/v1/connectors/adapters", version="1.1")
    assert status == 200 and [row["name"] for row in listing["adapters"]] == ["tasks-server"]


def test_the_adapter_routes_are_absent_without_a_connector_hub(tmp_path):
    world = World(tmp_path, [])
    owner = Harness(world)
    assert owner.json("GET", "/v1/connectors/adapters", version="1.1")[0] == 404
    assert owner.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.1")[0] == 404


def test_the_adapter_routes_are_not_served_to_api_1_0(tmp_path):
    owner, _phone, _hub, port = setup(tmp_path)
    assert owner.json("POST", "/v1/connectors/adapters", DECLARATION, version="1.0")[0] == 404
    assert port.listing() == {"adapters": []}
