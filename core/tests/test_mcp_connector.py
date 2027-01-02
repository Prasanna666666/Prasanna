"""PRD-4-22: MCP servers are optional connectors, named and separately approved; Atlas still enforces the tool allowlist, destinations, scopes and approvals."""

from __future__ import annotations

import dataclasses
import json

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.errors import CoreError
from atlas_core.mcp_connector import McpAdapter, McpServerConfig, McpServers, registration_digest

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


CREDENTIALS = {"address": ADDRESS, "token": "synthetic-token"}


def servers():
    s = McpServers()
    s.declare(CONFIG, by_owner=True)
    return s


def approve_verified(s, name=CONFIG.name, transport=None):
    """The owner's path: the server's tools are checked first, then the owner approves that exact checked form."""
    assert s.verify(name, CREDENTIALS, transport or FakeMcp())["verdict"] == "ok"
    assert s.approve(name, by_owner=True)


def hub_with(_transport):
    gateway = ActionGateway()
    hub = ConnectorHub(gateway, MemorySecrets())
    return gateway, hub


def test_a_server_is_named_and_off_until_the_owner_approves_it_by_name():
    s = servers()
    listed = [{k: v for k, v in row.items() if k not in ("verified", "digest")} for row in s.listing()]
    assert listed == [{"name": "tasks-mcp", "connector": "work", "approved": False, "tools": ["list_tasks", "send_message"]}]
    _, hub = hub_with(FakeMcp())
    with pytest.raises(CoreError) as caught:
        s.install(hub, "tasks-mcp", FakeMcp())
    assert caught.value.code == "forbidden"
    assert not s.approve("tasks-mcp", by_owner=False)
    assert not s.approve("tasks-mcp", by_owner=True)  # never approved before it has been verified
    assert s.verify("tasks-mcp", CREDENTIALS, FakeMcp())["verdict"] == "ok"
    assert s.approve("tasks-mcp", by_owner=True) and s.listing()[0]["approved"] is True


def test_approving_one_server_approves_no_other():
    s = servers()
    s.declare(McpServerConfig("other-mcp", "work", frozenset({"127.0.0.1"}), read_tools={"projects": "list_projects"}), by_owner=True)
    approve_verified(s)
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
        McpServers().declare(config, by_owner=True)


def test_reads_go_through_the_hub_and_only_to_the_allowlisted_tool():
    fake = FakeMcp()
    s = servers()
    approve_verified(s)
    _, hub = hub_with(fake)
    s.install(hub, "tasks-mcp", fake, by_owner=True)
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
    adapter = McpAdapter(CONFIG, fake, lambda: True)
    with pytest.raises(OSError, match="tool_not_allowed"):
        adapter.read("projects", {"address": ADDRESS, "token": "t"})
    with pytest.raises(OSError, match="tool_not_allowed"):
        adapter.act("update_task", {}, {"address": ADDRESS, "token": "t"})
    assert fake.calls == []


def test_an_address_off_the_destination_list_gets_no_request():
    fake = FakeMcp()
    adapter = McpAdapter(CONFIG, fake, lambda: True)
    assert adapter.check({"address": "https://elsewhere.example/mcp", "token": "t"}) == "unreachable"
    with pytest.raises(OSError, match="destination_not_allowed"):
        adapter.read("tasks", {"address": "https://elsewhere.example/mcp", "token": "t"})
    assert fake.calls == []


def test_a_refused_token_is_unauthorised():
    assert McpAdapter(CONFIG, FakeMcp(status=401), lambda: True).check({"address": ADDRESS, "token": "t"}) == "unauthorised"


def test_a_send_through_an_mcp_server_still_needs_the_owners_approval():
    fake = FakeMcp()
    s = servers()
    approve_verified(s)
    gateway, hub = hub_with(fake)
    s.install(hub, "tasks-mcp", fake, by_owner=True)
    hub.link("work", {"address": ADDRESS, "token": "synthetic-token"})
    out = gateway.propose("work.post_message", {"text": "hello"}, origin="owner_request", idempotency_key="m1")
    assert out.status == "needs_approval" and out.category == 1
    assert [p.get("name") for m, p in fake.calls if m == "tools/call"] == []


def test_revoking_a_server_disconnects_its_connector():
    fake = FakeMcp()
    s = servers()
    approve_verified(s)
    _, hub = hub_with(fake)
    s.install(hub, "tasks-mcp", fake, by_owner=True)
    hub.link("work", {"address": ADDRESS, "token": "synthetic-token"})
    s.revoke("tasks-mcp", hub)
    assert s.listing()[0]["approved"] is False
    with pytest.raises(CoreError):
        hub.read("work", "tasks")
    with pytest.raises(CoreError):
        s.install(hub, "tasks-mcp", fake, by_owner=True)


def test_a_tool_error_is_never_reported_as_done():
    def failing(method, url, headers, body):
        request = json.loads(body)
        return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {"isError": True, "content": []}}).encode()

    with pytest.raises(OSError, match="tool_failed"):
        McpAdapter(CONFIG, failing, lambda: True).act("post_message", {"text": "x"}, {"address": ADDRESS, "token": "t"})


def test_an_adapter_with_no_explicit_approval_sends_nothing():
    fake = FakeMcp()
    adapter = McpAdapter(CONFIG, fake)  # no approval passed: the default must deny, so the bearer and arguments never leave
    with pytest.raises(OSError, match="server_not_approved"):
        adapter._rpc("tools/list", {}, {"address": ADDRESS, "token": "t"})
    assert adapter.check({"address": ADDRESS, "token": "t"}) == "unreachable"
    assert fake.calls == []


def test_a_revoked_server_is_not_called_even_while_its_adapter_stays_installed() -> None:
    fake = FakeMcp()
    servers = McpServers()
    servers.declare(CONFIG, by_owner=True)
    assert servers.verify(CONFIG.name, CREDENTIALS, fake)["verdict"] == "ok"
    assert servers.approve(CONFIG.name, by_owner=True)

    class InstalledOnly:
        def install(self, connector_id: str, adapter: object) -> None:
            return None

    adapter = servers.install(InstalledOnly(), CONFIG.name, fake, by_owner=True)  # type: ignore[arg-type]
    credentials = {"address": ADDRESS, "token": "synthetic-token"}
    assert adapter.check(credentials) == "ok"
    calls_before_revoke = len(fake.calls)
    servers.revoke(CONFIG.name)  # no hub given: the adapter is still installed
    assert adapter.check(credentials) == "unreachable"
    with pytest.raises(OSError, match="server_not_approved"):
        adapter.read("tasks", credentials)
    assert len(fake.calls) == calls_before_revoke  # nothing reached the server after the revocation


# ---- CON-01: owner-only declaration, verification before approval, approval bound to the checked form, owner-requested installation ----


def test_a_model_or_any_other_caller_cannot_declare_a_connector():
    s = McpServers()
    with pytest.raises(CoreError) as caught:
        s.declare(CONFIG)  # the default is not the owner
    assert caught.value.code == "forbidden"
    assert s.listing() == []


def test_approval_needs_a_verified_registration_and_a_refused_check_leaves_it_unapproved():
    s = servers()
    assert not s.approve(CONFIG.name, by_owner=True)
    assert s.verify(CONFIG.name, CREDENTIALS, FakeMcp(status=401))["verdict"] == "unauthorised"
    assert not s.approve(CONFIG.name, by_owner=True)
    assert s.verify(CONFIG.name, CREDENTIALS, FakeMcp(status=500))["verdict"] == "unreachable"
    assert not s.approve(CONFIG.name, by_owner=True)
    assert s.listing()[0]["verified"] is False and s.listing()[0]["approved"] is False


def test_a_server_that_does_not_advertise_a_mapped_tool_is_not_verified():
    s = McpServers()
    gap = McpServerConfig("gap-mcp", "work", frozenset({"127.0.0.1"}), read_tools={"tasks": "tasks_v2"})
    s.declare(gap, by_owner=True)
    result = s.verify("gap-mcp", CREDENTIALS, FakeMcp())
    assert result["verdict"] == "tool_missing" and result["missing_tools"] == ["tasks_v2"]
    assert not s.approve("gap-mcp", by_owner=True)


def test_verification_sends_one_listing_request_and_installs_nothing():
    fake = FakeMcp()
    s = servers()
    _, hub = hub_with(fake)
    assert s.verify(CONFIG.name, CREDENTIALS, fake)["verdict"] == "ok"
    assert [m for m, _ in fake.calls] == ["tools/list"]  # no tool is called while checking
    with pytest.raises(CoreError):
        hub.read("work", "tasks")  # nothing was installed or linked by the check


def test_a_check_is_never_sent_to_an_address_off_the_destination_list():
    fake = FakeMcp()
    far = McpServerConfig("far-mcp", "work", frozenset({"other.example"}), read_tools={"tasks": "list_tasks"})
    s = McpServers()
    s.declare(far, by_owner=True)
    assert s.verify("far-mcp", CREDENTIALS, fake)["verdict"] == "unreachable"
    assert fake.calls == []


def test_the_approval_is_bound_to_the_exact_form_that_was_checked():
    s = servers()
    checked = s.verify(CONFIG.name, CREDENTIALS, FakeMcp())
    assert checked["digest"] == registration_digest(CONFIG)
    assert not s.approve(CONFIG.name, by_owner=True, digest="0" * 64)
    assert s.approve(CONFIG.name, by_owner=True, digest=checked["digest"])
    listed = s.listing()[0]
    assert listed["approved"] is True and listed["verified"] is True and listed["digest"] == checked["digest"]


def test_revoking_a_server_also_clears_its_verification_so_a_new_approval_needs_a_new_check():
    s = servers()
    approve_verified(s)
    s.revoke(CONFIG.name)
    assert not s.approve(CONFIG.name, by_owner=True)
    approve_verified(s)
    assert s.listing()[0]["approved"] is True


def test_installation_needs_the_owners_request_and_an_approved_verified_registration():
    fake = FakeMcp()
    s = servers()
    _, hub = hub_with(fake)
    approve_verified(s, transport=fake)
    with pytest.raises(CoreError) as refused:
        s.install(hub, CONFIG.name, fake)  # not requested by the owner
    assert refused.value.code == "forbidden"
    assert s.install(hub, CONFIG.name, fake, by_owner=True) is not None


def test_a_bearer_token_is_never_sent_over_plain_http_off_this_computer():
    sent = []

    def transport(method, url, headers, body):
        sent.append(url)
        return 200, b"{}"

    off_host = dict(CREDENTIALS, address="http://192.168.0.41:8765/mcp")
    adapter = McpAdapter(
        dataclasses.replace(CONFIG, destinations=frozenset({"127.0.0.1", "192.168.0.41"})), transport, lambda: True
    )  # the private address IS on the destination list, so only the plain-http bearer rule stops it
    with pytest.raises(OSError):
        adapter._rpc("tools/list", {}, off_host)  # refused by the destination list before any send, and never over plain http
    assert sent == []
    assert adapter._rpc("tools/list", {}, CREDENTIALS)[0] == 200  # loopback http is allowed
    assert sent == [ADDRESS]
