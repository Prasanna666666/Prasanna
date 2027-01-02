"""One owner-selected repository's issue metadata. No bodies, comments, writes or URL delegation."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from .connector_transport import request

HOST = "https://api.github.com/graphql"
REPO = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,100})/?\Z")
TOKEN = re.compile(r"github_pat_[A-Za-z0-9_]{20,300}\Z")
PAGE = 30
TITLE_LIMIT = 160
HTTP_OK = 200
UTC_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
_VERIFY = """query CheckAtlasIssueRead($owner: String!, $repo: String!) {
  repository(owner: $owner, name: $repo) { nameWithOwner issues(first: 1) { pageInfo { hasNextPage } } }
}"""
_ISSUES = """query ReadAtlasIssueMetadata($owner: String!, $repo: String!, $limit: Int!) {
  repository(owner: $owner, name: $repo) {
    nameWithOwner
    issues(first: $limit, orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes { number title state updatedAt }
      pageInfo { hasNextPage }
    }
  }
}"""

Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def _graphql_connection(response: bytes | str, name: str) -> tuple[str, dict[str, Any] | None]:  # noqa: PLR0911 - early refusals at every provider boundary
    """The repository's issues connection from a GraphQL response: (verdict, connection), connection None when refused.

    Provider error contents are never exposed or consumed, and partial GraphQL data is never trusted.
    """
    try:
        raw = json.loads(response)
    except (ValueError, RecursionError):
        return "unreachable", None
    if not isinstance(raw, dict):
        return "unreachable", None
    if raw.get("errors"):
        return "unreachable", None
    data = raw.get("data")
    found = data.get("repository") if isinstance(data, dict) else None
    if not isinstance(found, dict) or not isinstance(found.get("nameWithOwner"), str) or found["nameWithOwner"].casefold() != name.casefold():
        return "unauthorised", None
    connection = found.get("issues")
    if not isinstance(connection, dict):
        return "unreachable", None
    paging = connection.get("pageInfo")
    if not isinstance(paging, dict) or type(paging.get("hasNextPage")) is not bool:
        return "unreachable", None
    return "ok", connection


class GitHubIssuesAdapter:
    """Adapter that reads open issues from a GitHub repository in read-only mode."""

    def __init__(self, transport: Transport = request) -> None:
        self._transport = transport

    def _checked_query(self, credentials: Mapping[str, str], *, verify: bool) -> tuple[str, dict[str, Any]]:
        match = REPO.fullmatch(credentials.get("address", ""))
        token = credentials.get("token", "")
        if match is None or match[2] in {".", ".."} or not TOKEN.fullmatch(token):
            return "unauthorised", {}
        owner, repo = match.groups()
        variables: dict[str, str | int] = {"owner": owner, "repo": repo}
        if not verify:
            variables["limit"] = PAGE
        payload = json.dumps({"query": _VERIFY if verify else _ISSUES, "variables": variables}).encode("utf-8")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json", "User-Agent": "Atlas-Local-Work"}
        status, response = self._transport("POST", HOST, headers, payload)  # GraphQL query only; no provider can supply a mutation
        if status in {401, 403, 404}:
            return "unauthorised", {}
        if status != HTTP_OK:
            return "unreachable", {}
        name = f"{owner}/{repo}"
        outcome, connection = _graphql_connection(response, name)
        if connection is None:
            return outcome, {}
        if verify:
            return "ok", {}
        return "ok", {"repository": name, "nodes": connection.get("nodes"), "more": connection["pageInfo"]["hasNextPage"]}

    def check(self, credentials: Mapping[str, str]) -> str:
        """Check the GitHub credentials and return the verdict of the check."""
        try:
            verdict, _ = self._checked_query(credentials, verify=True)
            return verdict
        except OSError:
            return "unreachable"

    def read(self, scope: str, credentials: Mapping[str, str]) -> dict[str, Any]:
        """Read the open issues for the issues scope with the given credentials."""
        if scope != "issues":
            raise OSError("read_scope_unavailable")
        verdict, raw = self._checked_query(credentials, verify=False)
        if verdict != "ok":
            raise OSError("github_issues_unavailable")
        nodes = raw.get("nodes")
        if not isinstance(nodes, list) or len(nodes) > PAGE:
            raise OSError("github_issues_invalid")
        rows = [_issue(node) for node in nodes]
        if len({row["number"] for row in rows}) != len(rows):
            raise OSError("github_issues_invalid")
        return {"state": "available", "repository": raw["repository"], "issues": rows, "more": raw["more"]}

    def act(self, _action: str, _payload: dict[str, Any], _credentials: Mapping[str, str]) -> dict[str, Any]:
        """Refuse any action, since the GitHub issues adapter is read-only."""
        raise OSError("github_issues_read_only")


def _issue(node: Any) -> dict[str, Any]:
    if not isinstance(node, dict):
        raise OSError("github_issues_invalid")
    number, title, state, stamp = (node.get(key) for key in ("number", "title", "state", "updatedAt"))
    if type(number) is not int or not 1 <= number <= 2**31 - 1 or not isinstance(title, str) or state not in ("OPEN", "CLOSED"):
        raise OSError("github_issues_invalid")
    if not isinstance(stamp, str) or not UTC_DATE.fullmatch(stamp):
        raise OSError("github_issues_invalid")
    try:
        datetime.fromisoformat(stamp)
    except ValueError:
        raise OSError("github_issues_invalid") from None
    inert = " ".join("".join(" " if unicodedata.category(char).startswith("C") else char for char in title).split())
    if not inert:
        raise OSError("github_issues_invalid")
    return {"number": number, "title": inert[:TITLE_LIMIT], "title_shortened": len(inert) > TITLE_LIMIT, "state": state.lower(), "updated_at": stamp}
