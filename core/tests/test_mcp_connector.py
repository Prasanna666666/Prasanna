"""PRD-4-22: MCP servers are optional connectors, named and separately approved; Atlas still enforces the tool allowlist, destinations, scopes and approvals."""

from __future__ import annotations

import json

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.errors import CoreError
from atlas_core.mcp_connector import McpAdapter, McpServerConfig, McpServers

ADDRESS = "http://127.0.0.1:8765/mcp"
CONFIG = McpServerConfig(
    "tasks-mcp",
    "work",
    frozenset({"127.0.0.1"}),
    read_tools={"tasks": "list_tasks"},
    write_tools={"post_message": "send_message"},
)


class FakeMcp:
    def __init__(self, status=200):
        self.calls: list[tuple[str, dict]] = []
        self.status = status

    def __call__(self, method, url, headers, body):
        request = json.loads(body)
        self.calls.append((request["method"], request["params"]))
        if self.status != 200:
            return self.status, b"{}"
        if request["method"] == "tools/list":
            tools = [{"name": "list_tasks"}, {"name": "send_message"}, {"name": "delete_everything"}]
            return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {"tools": tools}}).encode()
        name = request["params"]["name"]
        if name == "list_tasks":
            result = {"isError": False, "structuredContent": {"tasks": [{"id": "t1", "title": "Synthetic task"}]}}
        else:
            result = {"isError": False, "content": [{"type": "text", "text": "sent"}]}
        return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()


def servers():
    s = McpServers()
    s.declare(CONFIG)
    return s


def hub_with(_transport):
    gateway = ActionGateway()
    hub = ConnectorHub(gateway, MemorySecrets())
    return gateway, hub


def test_a_server_is_named_and_off_until_the_owner_approves_it_by_name():
    s = servers()
    assert s.listing() == [{"name": "tasks-mcp", "connector": "work", "approved": False, "tools": ["list_tasks", "send_message"]}]
    _, hub = hub_with(FakeMcp())
    with pytest.raises(CoreError) as caught:
        s.install(hub, "tasks-mcp", FakeMcp())
    assert caught.value.code == "forbidden"
    assert not s.approve("tasks-mcp", by_owner=False)
    assert s.approve("tasks-mcp", by_owner=True) and s.listing()[0]["approved"] is True


def test_approving_one_server_approves_no_other():
    s = servers()
    s.declare(McpServerConfig("other-mcp", "work", frozenset({"127.0.0.1"}), read_tools={"projects": "list_projects"}))
    s.approve("tasks-mcp", by_owner=True)
    _, hub = hub_with(FakeMcp())
    with pytest.raises(CoreError):
        s.install(hub, "other-mcp", FakeMcp())


@pytest.mark.parametrize(
    "config",
    [
        McpServerConfig("x", "work", frozenset({"127.0.0.1"}), read_tools={"bank_accounts": "list"}),
        McpServerConfig("x", "work", frozenset({"127.0.0.1"}), write_tools={"wire_money": "pay"}),
        McpServerConfig("x", "no_such_entry", frozenset({"127.0.0.1"})),
        McpServerConfig("x", "work", frozenset()),
    ],
)
def test_a_server_cannot_add_a_scope_an_action_or_an_open_destination(config):
    with pytest.raises(CoreError):
        McpServers().declare(config)


def test_reads_go_through_the_hub_and_only_to_the_allowlisted_tool():
    fake = FakeMcp()
    s = servers()
    s.approve("tasks-mcp", by_owner=True)
    _, hub = hub_with(fake)
    s.install(hub, "tasks-mcp", fake)
    linked = hub.link("work", {"address": ADDRESS, "token": "synthetic-token"})
    assert linked["state"] == "connected"
    assert hub.read("work", "tasks") == {"tasks": [{"id": "t1", "title": "Synthetic task"}]}
    with pytest.raises(CoreError) as denied:
        hub.read("work", "bank_accounts")
    assert denied.value.code == "source_denied"
    called = [p.get("name") for m, p in fake.calls if m == "tools/call"]
    assert called == ["list_tasks"] and "delete_everything" not in called


def test_an_unmapped_scope_is_never_sent_to_the_server():
    fake = FakeMcp()
    adapter = McpAdapter(CONFIG, fake)
    with pytest.raises(OSError, match="tool_not_allowed"):
        adapter.read("projects", {"address": ADDRESS, "token": "t"})
    with pytest.raises(OSError, match="tool_not_allowed"):
        adapter.act("update_task", {}, {"address": ADDRESS, "token": "t"})
    assert fake.calls == []


def test_an_address_off_the_destination_list_gets_no_request():
    fake = FakeMcp()
    adapter = McpAdapter(CONFIG, fake)
    assert adapter.check({"address": "https://elsewhere.example/mcp", "token": "t"}) == "unreachable"
    with pytest.raises(OSError, match="destination_not_allowed"):
        adapter.read("tasks", {"address": "https://elsewhere.example/mcp", "token": "t"})
    assert fake.calls == []


def test_a_refused_token_is_unauthorised():
    assert McpAdapter(CONFIG, FakeMcp(status=401)).check({"address": ADDRESS, "token": "t"}) == "unauthorised"


def test_a_send_through_an_mcp_server_still_needs_the_owners_approval():
    fake = FakeMcp()
    s = servers()
    s.approve("tasks-mcp", by_owner=True)
    gateway, hub = hub_with(fake)
    s.install(hub, "tasks-mcp", fake)
    hub.link("work", {"address": ADDRESS, "token": "synthetic-token"})
    out = gateway.propose("work.post_message", {"text": "hello"}, origin="owner_request", idempotency_key="m1")
    assert out.status == "needs_approval" and out.category == 1
    assert [p.get("name") for m, p in fake.calls if m == "tools/call"] == []


def test_revoking_a_server_disconnects_its_connector():
    fake = FakeMcp()
    s = servers()
    s.approve("tasks-mcp", by_owner=True)
    _, hub = hub_with(fake)
    s.install(hub, "tasks-mcp", fake)
    hub.link("work", {"address": ADDRESS, "token": "synthetic-token"})
    s.revoke("tasks-mcp", hub)
    assert s.listing()[0]["approved"] is False
    with pytest.raises(CoreError):
        hub.read("work", "tasks")
    with pytest.raises(CoreError):
        s.install(hub, "tasks-mcp", fake)


def test_a_tool_error_is_never_reported_as_done():
    def failing(method, url, headers, body):
        request = json.loads(body)
        return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {"isError": True, "content": []}}).encode()

    with pytest.raises(OSError, match="tool_failed"):
        McpAdapter(CONFIG, failing).act("post_message", {"text": "x"}, {"address": ADDRESS, "token": "t"})


def test_a_revoked_server_is_not_called_even_while_its_adapter_stays_installed() -> None:
    fake = FakeMcp()
    servers = McpServers()
    servers.declare(CONFIG)
    servers.approve(CONFIG.name, by_owner=True)

    class InstalledOnly:
        def install(self, connector_id: str, adapter: object) -> None:
            return None

    adapter = servers.install(InstalledOnly(), CONFIG.name, fake)  # type: ignore[arg-type]
    credentials = {"address": ADDRESS, "token": "synthetic-token"}
    assert adapter.check(credentials) == "ok"
    servers.revoke(CONFIG.name)  # no hub given: the adapter is still installed
    assert adapter.check(credentials) == "unreachable"
    with pytest.raises(OSError, match="server_not_approved"):
        adapter.read("tasks", credentials)
    assert len(fake.calls) == 1
