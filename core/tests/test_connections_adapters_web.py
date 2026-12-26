"""CON-01 (PRD-4-22): the Connections page's owner steps for MCP adapters. The page shows only what the Core reports; declare, verify, approve and
install are sent to the Core as the owner's signed steps, and a receipt says only what the Core answered. Synthetic data; no network."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_connections_web as web
import atlas_core_link
from atlas_client import ClientError

DIGEST = "ab" * 32
TOKEN = "synthetic-token-never-shown"


class FakeLink:
    def __init__(self, adapters=None, verdict="ok", approve_ok=True, install_ok=True):
        self.adapters = adapters if adapters is not None else []
        self.verdict, self.approve_ok, self.install_ok = verdict, approve_ok, install_ok
        self.sent: list[tuple] = []

    def fetch(self, path):
        if path == "/v1/connectors/adapters":
            return {"adapters": self.adapters}
        if path == "/v1/connectors":
            return {"connectors": []}
        if path == "/v1/devices":
            return {"devices": []}
        return None

    def declare_adapter(self, body):
        self.sent.append(("declare", body))
        return {"name": body["name"], "approved": False, "verified": False}

    def verify_adapter(self, name, address, token):
        self.sent.append(("verify", name, address, token))
        out = {"name": name, "verdict": self.verdict, "missing_tools": ["send_message"] if self.verdict == "tool_missing" else [], "digest": DIGEST}
        return out

    def approve_adapter(self, name, digest):
        self.sent.append(("approve", name, digest))
        return {"name": name, "approved": True, "verified": True, "connector": "work"} if self.approve_ok else None

    def install_adapter(self, name):
        self.sent.append(("install", name))
        return {"name": name, "approved": True, "verified": True, "connector": "work"} if self.install_ok else None


def row(**over):
    base = {"name": "tasks-server", "connector": "work", "approved": False, "verified": False, "digest": DIGEST, "tools": ["list_tasks", "send_message"]}
    return {**base, **over}


def form(**fields):
    return {key: [value] for key, value in fields.items()}


def test_the_four_adapter_steps_are_posted_routes_of_the_connections_page():
    assert {
        "/connections/adapter-declare",
        "/connections/adapter-verify",
        "/connections/adapter-approve",
        "/connections/adapter-install",
    } <= web.POST_PATHS


def test_the_page_shows_each_adapter_state_and_only_the_steps_it_allows():
    page = web.page(
        FakeLink([row(), row(name="mail-server", verified=True, digest="cd" * 32), row(name="ok-server", approved=True, verified=True)]), web.Gmail()
    )
    text = page.decode()
    assert "Adapters you declared" in text
    assert "Declared, not verified" in text and "Verified, not approved" in text and "Approved" in text
    assert "/connections/adapter-verify" in text
    assert text.count("/connections/adapter-approve") == 1  # only the verified, unapproved one
    assert text.count("/connections/adapter-install") == 1  # only the approved one
    assert "Declare an adapter" in text


def test_the_page_never_shows_a_token_and_says_so_when_the_core_gives_no_list():
    link = FakeLink([row()])
    assert TOKEN.encode() not in web.page(link, web.Gmail())

    class Silent(FakeLink):
        def fetch(self, path):
            return None if path == "/v1/connectors/adapters" else super().fetch(path)

    assert b"The Core did not return the adapters" in web.page(Silent(), web.Gmail())


def test_declare_sends_the_parsed_form_and_nothing_else():
    link = FakeLink()
    receipt = web.handle(
        web.ADAPTER_DECLARE,
        form(name="tasks-server", connector="work", destinations="127.0.0.1, localhost", reads="tasks=list_tasks", writes="post_message=send_message"),
        link,
    )
    assert link.sent == [
        (
            "declare",
            {
                "name": "tasks-server",
                "connector": "work",
                "destinations": ["127.0.0.1", "localhost"],
                "read_tools": [{"scope": "tasks", "tool": "list_tasks"}],
                "write_tools": [{"action": "post_message", "tool": "send_message"}],
            },
        )
    ]
    assert "declared" in receipt and "not verified, approved or installed" in receipt


@pytest.mark.parametrize("reads", ["tasks", "=list_tasks", "tasks=", ",,x"])
def test_a_malformed_pair_is_refused_before_anything_is_sent(reads):
    link = FakeLink()
    receipt = web.handle(web.ADAPTER_DECLARE, form(name="tasks-server", connector="work", destinations="127.0.0.1", reads=reads), link)
    assert link.sent == []
    assert "Nothing was sent" in receipt


def test_verify_passes_the_address_and_token_once_and_reports_the_verdict_without_the_token():
    link = FakeLink(verdict="ok")
    receipt = web.handle(web.ADAPTER_VERIFY, form(adapter="tasks-server", address="http://127.0.0.1:8765/mcp", token=TOKEN), link)
    assert link.sent == [("verify", "tasks-server", "http://127.0.0.1:8765/mcp", TOKEN)]
    assert "verified" in receipt and TOKEN not in receipt
    assert "refused the token" in web.handle(web.ADAPTER_VERIFY, form(adapter="x", address="http://127.0.0.1/", token=TOKEN), FakeLink(verdict="unauthorised"))
    missing = web.handle(web.ADAPTER_VERIFY, form(adapter="x", address="http://127.0.0.1/", token=TOKEN), FakeLink(verdict="tool_missing"))
    assert "does not offer send_message" in missing and "Nothing is approved" in missing


def test_approve_sends_the_checked_digest_and_a_refusal_says_nothing_changed():
    link = FakeLink()
    assert "approved" in web.handle(web.ADAPTER_APPROVE, form(adapter="tasks-server", digest=DIGEST), link)
    assert link.sent == [("approve", "tasks-server", DIGEST)]
    refused = web.handle(web.ADAPTER_APPROVE, form(adapter="tasks-server", digest=DIGEST), FakeLink(approve_ok=False))
    assert "not approved" in refused


def test_install_reports_that_the_earlier_connection_was_removed():
    link = FakeLink()
    receipt = web.handle(web.ADAPTER_INSTALL, form(adapter="tasks-server"), link)
    assert link.sent == [("install", "tasks-server")]
    assert "installed" in receipt and "connect work again" in receipt
    assert "Nothing changed" in web.handle(web.ADAPTER_INSTALL, form(adapter="tasks-server"), FakeLink(install_ok=False))


def test_no_core_means_no_adapter_step_is_sent():
    assert "Nothing was changed" in web.handle(web.ADAPTER_APPROVE, form(adapter="x", digest=DIGEST), None)


class _ClientStub:
    def __init__(self, reply=None):
        self.reply, self.posts = reply, []

    def post_json(self, target, body):
        self.posts.append((target, body))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _link(reply=None):
    client = _ClientStub(reply)
    return atlas_core_link.CoreLink(client), client


def test_the_website_link_refuses_a_bad_name_or_digest_without_calling_the_core():
    link, client = _link({"name": "x"})
    assert link.verify_adapter("Bad Name", "http://127.0.0.1/", TOKEN) is None
    assert link.approve_adapter("tasks-server", "not-a-digest") is None
    assert link.install_adapter("../escape") is None
    assert client.posts == []


def test_the_website_link_posts_each_step_to_its_owner_route_and_returns_the_core_answer():
    link, client = _link({"name": "tasks-server", "verdict": "ok"})
    assert link.verify_adapter("tasks-server", "http://127.0.0.1/", TOKEN) == {"name": "tasks-server", "verdict": "ok"}
    assert client.posts[-1] == ("/v1/connectors/adapters/tasks-server/verify", {"address": "http://127.0.0.1/", "token": TOKEN})
    assert link.approve_adapter("tasks-server", DIGEST) is not None
    assert client.posts[-1] == ("/v1/connectors/adapters/tasks-server/approve", {"digest": DIGEST})
    assert link.install_adapter("tasks-server") is not None
    assert client.posts[-1] == ("/v1/connectors/adapters/tasks-server/install", {})
    assert link.declare_adapter({"name": "tasks-server"}) is not None
    assert client.posts[-1] == ("/v1/connectors/adapters", {"name": "tasks-server"})


def test_the_website_link_answers_none_when_the_core_refuses():
    link, _client = _link(ClientError("forbidden", "refused"))
    assert link.install_adapter("tasks-server") is None
    assert "/v1/connectors/adapters" in atlas_core_link.FETCH_PATHS
