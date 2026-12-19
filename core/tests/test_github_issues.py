"""Portable checks of the explicit read-only GitHub connector, never calls GitHub."""

from __future__ import annotations

import json

import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core import contracts
from atlas_core.api import Request
from atlas_core.connectors import MemorySecrets
from atlas_core.github_issues import HOST, GitHubIssuesAdapter
from atlas_core.identity import sign_request

TOKEN = "github_pat_synthetic_0123456789"
REPO = "https://github.com/TestOrg/fictional-app"
PATH = "/v1/work/github-issues"


class Provider:
    def __init__(self) -> None:
        self.called = []
        self.after_read = None
        self.repository = "testorg/fictional-app"
        self.problem = False

    def request(self, method, url, headers, payload):
        assert method == "POST" and url == HOST  # GraphQL sends its fixed read query as an HTTP POST.
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        sent = json.loads(payload)
        assert sent["variables"] == (
            {"owner": "TestOrg", "repo": "fictional-app", "limit": 30} if "limit" in sent["variables"] else {"owner": "TestOrg", "repo": "fictional-app"}
        )
        assert sent["query"].startswith("query ") and "mutation " not in sent["query"]
        assert all(field not in sent["query"] for field in ("body", "comments", "viewer", "pullRequests"))
        self.called.append(sent)
        repo = {"nameWithOwner": self.repository, "issues": {"pageInfo": {"hasNextPage": True}}}
        if "limit" in sent["variables"]:
            if self.after_read is not None:
                self.after_read()
            repo["issues"]["nodes"] = [
                {
                    "number": 8,
                    "title": "Synthetic\nissue",
                    "state": "OPEN",
                    "updatedAt": "2026-12-17T17:00:00Z",
                    "body": "outside the projection, should never be delivered",
                },
                {"number": 9, "title": "x" * 170, "state": "CLOSED", "updatedAt": "2026-12-16T17:00:00Z"},
            ]
        result = {"data": {"repository": repo}}
        if self.problem:
            result["errors"] = [{"message": "untrusted provider text"}]
        return 200, json.dumps(result).encode()


def test_github_link_and_issue_read_are_current_owner_only_and_cannot_write_or_return_private_token(tmp_path):
    provider = Provider()
    adapter = GitHubIssuesAdapter(provider.request)
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"github_work": adapter})
    try:
        call = _api(world, world.build())
        assert call("GET", PATH, signed=False, status=401)["code"] == "unauthenticated"
        assert call("GET", PATH) == {"state": "not_connected", "repository": None, "issues": [], "more": False}
        assert not provider.called
        disconnected = call(
            "POST", "/v1/connectors/github_work/connect", {"fields": {"address": "https://github.com.evil.example/TestOrg/fictional-app", "token": TOKEN}}
        )
        assert disconnected["state"] == "not_connected" and not provider.called
        link = call("POST", "/v1/connectors/github_work/connect", {"fields": {"address": REPO, "token": TOKEN}})
        assert link["state"] == "connected" and not link["writes"] and TOKEN not in repr(link)
        signed_phone = sign_request(world.device_key, "phone-device-0001", "GET", PATH, b"", world.clock(), version="1.1")
        prior_calls = len(provider.called)
        assert world.cores[0].api.handle(Request("GET", PATH, signed_phone)).status == 403
        assert len(provider.called) == prior_calls
        result = call("GET", PATH)
        contracts.validate("GitHubIssueReport", result, "1.1")
        assert result["repository"] == "TestOrg/fictional-app" and result["more"]
        assert result["issues"][0] == {"number": 8, "title": "Synthetic issue", "title_shortened": False, "state": "open", "updated_at": "2026-12-17T17:00:00Z"}
        assert len(result["issues"][1]["title"]) == 160 and result["issues"][1]["title_shortened"]
        assert "outside the projection" not in repr(result) and TOKEN not in repr(result)
        with pytest.raises(OSError, match="read_only"):
            adapter.act("create_issue", {"title": "do not send"}, {"address": REPO, "token": TOKEN})
        provider.problem = True
        assert call("GET", PATH) == {"state": "unavailable", "repository": None, "issues": [], "more": False}
        provider.problem = False
        provider.after_read = lambda: call("POST", "/v1/connectors/github_work/disconnect", {})
        assert call("GET", PATH) == {"state": "unavailable", "repository": None, "issues": [], "more": False}
        previous = len(provider.called)
        assert call("GET", PATH)["state"] == "not_connected" and len(provider.called) == previous
    finally:
        world.close()


def test_another_repo_an_insecure_url_or_a_wrong_scope_never_reports_available():
    provider = Provider()
    adapter = GitHubIssuesAdapter(provider.request)
    actual = {"address": REPO, "token": TOKEN}
    assert adapter.check(actual) == "ok"
    provider.repository = "other-org/other-repo"
    assert adapter.check(actual) == "unauthorised"
    with pytest.raises(OSError, match="unavailable"):
        adapter.read("issues", actual)
    previous = len(provider.called)
    for address in ("http://github.com/TestOrg/fictional-app", "https://github.com/TestOrg/fictional-app/issues", REPO + "?token=123"):
        assert adapter.check({"address": address, "token": TOKEN}) == "unauthorised"
    assert len(provider.called) == previous
