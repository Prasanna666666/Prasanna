"""R8-P1-1 (PRD-4-23 / GH-01): a connector's saved credential is bound to the service it was issued to. Installing or replacing an
adapter revokes that link; the new adapter never receives the previous credential and the previous authority is not inherited.

Synthetic data only: loopback addresses and placeholder tokens."""

from __future__ import annotations

import json

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.errors import CoreError
from atlas_core.mcp_connector import McpServerConfig, McpServers

PREVIOUS_ADDRESS = "http://127.0.0.1:9100/atlas"
MCP_ADDRESS = "http://127.0.0.1:8765/mcp"
PREVIOUS_TOKEN = "synthetic-previous-token"
NEW_TOKEN = "synthetic-new-token"
CONFIG = McpServerConfig("tasks-mcp", "work", frozenset({"127.0.0.1"}), read_tools={"tasks": "list_tasks"}, write_tools={"post_message": "send_message"})


class PreviousService:
    """The adapter the credential was issued for. It accepts only the previous token."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def check(self, credentials):
        self.seen.append(credentials.get("token", ""))
        return "ok"

    def read(self, scope, credentials):
        return {"previous_service": True}

    def act(self, action, payload, credentials):
        raise OSError("act_failed")


class RecordingMcp:
    """Answers `tools/list` and `tools/call` on the MCP address and records every Authorization header it was sent."""

    def __init__(self) -> None:
        self.authorisations: list[str] = []

    def __call__(self, method, url, headers, body):
        self.authorisations.append(headers.get("Authorization", ""))
        request = json.loads(body)
        if request["method"] == "tools/list":
            result = {"tools": [{"name": "list_tasks"}, {"name": "send_message"}]}
        else:
            result = {"isError": False, "structuredContent": {"tasks": [{"id": "t1"}]}}
        return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()


def _linked_previous_hub():
    gateway = ActionGateway()
    secrets = MemorySecrets()
    hub = ConnectorHub(gateway, secrets, {"work": PreviousService()})
    assert hub.link("work", {"address": PREVIOUS_ADDRESS, "token": PREVIOUS_TOKEN})["state"] == "connected"
    assert hub.read("work", "tasks") == {"previous_service": True}
    return gateway, secrets, hub


def _install_mcp(hub, transport):
    servers = McpServers()
    servers.declare(CONFIG, by_owner=True)
    assert servers.verify("tasks-mcp", {"address": MCP_ADDRESS, "token": NEW_TOKEN}, transport)["verdict"] == "ok"
    assert servers.approve("tasks-mcp", by_owner=True)
    servers.install(hub, "tasks-mcp", transport, by_owner=True)


def test_installing_an_mcp_adapter_does_not_hand_it_the_previous_credential():
    _, _, hub = _linked_previous_hub()
    mcp = RecordingMcp()
    _install_mcp(hub, mcp)
    with pytest.raises(CoreError) as caught:
        hub.read("work", "tasks")
    assert caught.value.code == "source_denied"
    assert not any(PREVIOUS_TOKEN in auth for auth in mcp.authorisations), "new adapter received the previous credential"
    assert not hub.may_watch("work")


def test_replacing_an_adapter_revokes_the_previous_link_and_its_saved_credential():
    gateway, secrets, hub = _linked_previous_hub()
    _install_mcp(hub, RecordingMcp())
    assert secrets.get("connector-work") is None
    work = next(c for c in hub.listing()["connectors"] if c["id"] == "work")
    assert work["state"] == "not_connected"
    outcome = gateway.propose("work.post_message", {"text": "hello"}, origin="owner_request", idempotency_key="m-binding")
    assert outcome.status == "refused" and outcome.code == "connector_revoked"


def test_the_owner_can_link_the_new_service_afterwards_and_only_it_is_used():
    _, _, hub = _linked_previous_hub()
    mcp = RecordingMcp()
    _install_mcp(hub, mcp)
    assert hub.link("work", {"address": MCP_ADDRESS, "token": NEW_TOKEN})["state"] == "connected"
    assert hub.read("work", "tasks") == {"tasks": [{"id": "t1"}]}
    assert PREVIOUS_TOKEN not in "".join(mcp.authorisations)
    assert mcp.authorisations and all(auth == f"Bearer {NEW_TOKEN}" for auth in mcp.authorisations)
