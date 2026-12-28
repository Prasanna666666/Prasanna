"""MCP servers as optional connectors (PRD §4.9, PRD-4-22): named, separately approved, and held to Atlas's own rules.

An MCP server is never a new authority. It is an adapter (connectors.Adapter) installed under an existing catalogue entry, so the
entry's read scopes, its write actions and their approval categories stay Atlas's; the server only answers.

* **Named and off by default.** Each server is declared by name (`McpServerConfig`) and does nothing until the owner approves that
  server by name (`McpServers.approve`). Approving one server approves no other; revoking it removes its adapter from use.
* **Atlas's tool allowlist.** The config maps each catalogue scope or action to one MCP tool. A tool the server offers that is not on
  that map is never called, whatever the server says. A scope or action the catalogue entry does not have cannot be mapped.
* **Destinations.** The server's address must be on the config's destination hosts; otherwise no request is made.
* **Approvals.** Writes go through the connector hub and the Action Gateway like any connector action, so the PRD 4.4 approval list
  applies unchanged; a tool result counts as done only when the server did not report an error.

The wire form is MCP JSON-RPC 2.0 (`tools/list`, `tools/call`) over HTTP POST ("Streamable HTTP", `McpHttp`), through an
injected transport."""

from __future__ import annotations

import hashlib
import itertools
import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .connector_transport import loopback_host, request
from .connectors import ADDRESS, ConnectorHub, Entry, Transport, catalogue
from .errors import CoreError

HTTP_OK, HTTP_GONE, HTTP_REDIRECT = 200, 404, 300
PROTOCOL = "2025-06-18"
UNAUTHORISED = (401, 403)


def _answer(raw: bytes, wanted: Any) -> bytes:
    """The one JSON-RPC answer to request `wanted`, from a plain JSON reply or from an event stream. Whatever else the server sends is left out."""
    text = raw.decode("utf-8", "replace").replace("\r\n", "\n")
    events = ["\n".join(line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")) for block in text.split("\n\n")]
    for candidate in (text, *events):
        try:
            message = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("id") == wanted and ("result" in message or "error" in message):
            return candidate.encode()
    return b""


class McpHttp:
    """The transport of a real MCP server ("Streamable HTTP"): it greets the server once, keeps the session the server names, and reads either reply form.
    It offers the server nothing (no roots, no sampling), so a request the server makes of Atlas is never answered. A session is kept in memory only,
    under the address and a digest of the token."""

    def __init__(self, send: Callable[..., tuple[int, bytes]] = request) -> None:
        self._send = send
        self._sessions: dict[tuple[str, str], dict[str, str]] = {}
        self._lock = threading.Lock()

    def _greet(self, method: str, url: str, headers: dict[str, str]) -> tuple[int, dict[str, str]]:
        hello = {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "atlas", "version": "1"}}
        named = {"mcp-session-id": ""}
        status, raw = self._send(
            method, url, headers, json.dumps({"jsonrpc": "2.0", "id": "hello", "method": "initialize", "params": hello}).encode(), take=named
        )
        result = json.loads(_answer(raw, "hello") or b"{}").get("result")
        if status != HTTP_OK or not isinstance(result, dict):
            return (status if status != HTTP_OK else 0), {}
        session = {"MCP-Protocol-Version": str(result.get("protocolVersion", PROTOCOL))[:20]}
        if named["mcp-session-id"]:
            session["Mcp-Session-Id"] = named["mcp-session-id"]
        self._send(method, url, headers | session, json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode())
        return HTTP_OK, session

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
        """Send one request within a session and return its status and its one answer."""
        headers = headers | {"Accept": "application/json, text/event-stream"}
        key = (url, hashlib.sha256(headers.get("Authorization", "").encode()).hexdigest())
        wanted = json.loads(body or b"{}").get("id")
        for _attempt in range(2):  # a session the server has ended (404) is opened once more
            with self._lock:
                session = self._sessions.get(key)
            if session is None:
                status, session = self._greet(method, url, headers)
                if status != HTTP_OK:
                    return status, b""
                with self._lock:
                    self._sessions[key] = session
            status, raw = self._send(method, url, headers | session, body)
            if status != HTTP_GONE:
                break
            with self._lock:
                self._sessions.pop(key, None)
        return status, _answer(raw, wanted) if status < HTTP_REDIRECT else b""


mcp_transport = McpHttp()


@dataclass(frozen=True)
class McpServerConfig:
    """Configuration for one MCP server: its name, the catalogue connector it serves and its allowed hosts."""

    name: str
    connector_id: str  # the catalogue entry it serves
    destinations: frozenset[str]  # the hosts its address may name
    read_tools: Mapping[str, str] = field(default_factory=dict)  # catalogue read scope -> MCP tool
    write_tools: Mapping[str, str] = field(default_factory=dict)  # catalogue write action -> MCP tool


def _check_config(config: McpServerConfig, entries: Mapping[str, Entry]) -> None:
    entry = entries.get(config.connector_id)
    if entry is None or not config.name or not config.destinations:
        raise CoreError("invalid_request")
    writes = {w["name"] for w in entry.writes}
    if not set(config.read_tools) <= set(entry.read_scopes) or not set(config.write_tools) <= writes:
        raise CoreError("invalid_request")  # a server cannot add a scope or an action the catalogue does not have


class McpAdapter:
    """Store the server configuration, the transport and the approval check used by this adapter."""

    def __init__(self, config: McpServerConfig, transport: Transport = mcp_transport, approved: Callable[[], bool] = lambda: False) -> None:
        self.config = config
        self._approved = approved
        self._transport = transport
        self._ids = itertools.count(1)

    def _destination_ok(self, address: str) -> bool:
        return bool(ADDRESS.match(address)) and (urlsplit(address).hostname or "") in self.config.destinations

    def _rpc(self, method: str, params: dict[str, Any], credentials: Mapping[str, str]) -> tuple[int, dict[str, Any]]:
        if not self._approved():
            raise OSError("server_not_approved")  # a withdrawn approval holds even while this adapter stays installed
        address = credentials.get("address", "")
        if not self._destination_ok(address):
            raise OSError("destination_not_allowed")
        parts = urlsplit(address)
        if parts.scheme != "https" and not loopback_host(parts.hostname or ""):
            raise OSError("destination_not_allowed")  # the bearer token below must never go over plain http off this computer
        body = json.dumps({"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}).encode()
        headers = {"Authorization": f"Bearer {credentials.get('token', '')}", "Accept": "application/json", "Content-Type": "application/json"}
        status, raw = self._transport("POST", address, headers, body)
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return status, data if isinstance(data, dict) else {}

    def _call_tool(self, tool: str, arguments: dict[str, Any], credentials: Mapping[str, str]) -> dict[str, Any]:
        status, data = self._rpc("tools/call", {"name": tool, "arguments": arguments}, credentials)
        result = data.get("result")
        if status != HTTP_OK or not isinstance(result, dict) or result.get("isError") not in (False, None):
            raise OSError("tool_failed")
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        texts = [c.get("text") for c in result.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
        return {"items": [t for t in texts if isinstance(t, str)]}

    def check(self, credentials: Mapping[str, str]) -> str:
        """Check the server is reachable by listing its tools, and return the status it reports."""
        try:
            status, data = self._rpc("tools/list", {}, credentials)
        except OSError:
            return "unreachable"
        if status in UNAUTHORISED:
            return "unauthorised"
        tools = (data.get("result") or {}).get("tools") if isinstance(data.get("result"), dict) else None
        return "ok" if status == HTTP_OK and isinstance(tools, list) else "unreachable"

    def read(self, scope: str, credentials: Mapping[str, str]) -> dict[str, Any]:
        """Call the read tool mapped to this scope and return its result; unmapped scopes are refused."""
        tool = self.config.read_tools.get(scope)
        if tool is None:
            raise OSError("tool_not_allowed")
        return self._call_tool(tool, {}, credentials)

    def act(self, action: str, payload: dict[str, Any], credentials: Mapping[str, str]) -> dict[str, Any]:
        """Call the write tool mapped to this action with the payload; unmapped actions are refused."""
        tool = self.config.write_tools.get(action)
        if tool is None:
            raise OSError("tool_not_allowed")
        return {**self._call_tool(tool, dict(payload), credentials), "done": True}


def registration_digest(config: McpServerConfig) -> str:
    """The exact reviewed form of a declaration (name, catalogue entry, destinations and the tool map). Verification, approval and installation are bound to this digest, never to the name alone."""
    form = {
        "name": config.name,
        "connector": config.connector_id,
        "destinations": sorted(config.destinations),
        "read_tools": dict(sorted(config.read_tools.items())),
        "write_tools": dict(sorted(config.write_tools.items())),
    }
    return hashlib.sha256(json.dumps(form, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class McpServers:
    """The registry of declared MCP servers: declaration, verification, owner approval and installation, in that order.

    * **Owner-only declaration.** `declare` takes `by_owner=True` from the owner's own client path only. A model, a web page or any other
      caller cannot create a connector: nothing is ever registered, listed or installed on their say.
    * **Verified before approved.** `verify` asks the server for its tools (`tools/list`) through the same destination and token rules a
      real call uses, and it passes only when every tool the config maps is advertised. A verified registration is recorded with its
      digest; no adapter is installed by verification.
    * **Approval bound to the verified form.** `approve` refuses an unverified registration, or one whose digest is not the verified one.
      Revoking a server clears its verification too, so a later approval needs a new check.
    * **Installation needs both.** `install` puts the adapter in place only for an approved, verified, owner-requested registration."""

    def __init__(self, entries: Mapping[str, Entry] | None = None) -> None:
        self._entries = dict(entries) if entries is not None else catalogue()
        self._configs: dict[str, McpServerConfig] = {}
        self._approved: set[str] = set()
        self._verified: dict[str, str] = {}  # name -> the digest that passed verification
        self._lock = threading.Lock()

    def declare(self, config: McpServerConfig, *, by_owner: bool = False) -> None:
        """Register a server configuration after validating it; only the owner may declare one."""
        if not by_owner:
            raise CoreError("forbidden")  # no model-created or unverified connector: only the owner's own request registers one
        _check_config(config, self._entries)
        with self._lock:
            if config.name in self._configs:
                raise CoreError("conflict")
            self._configs[config.name] = config

    def verify(self, name: str, credentials: Mapping[str, str], transport: Transport = mcp_transport) -> dict[str, Any]:
        """Ask the declared server for its tools and compare them with the config. Makes one `tools/list` request; installs nothing and approves nothing."""
        with self._lock:
            config = self._configs.get(name)
        if config is None:
            raise CoreError("not_found")
        digest = registration_digest(config)
        probe = McpAdapter(config, transport, lambda: True)  # approval comes after verification, so the probe is not gated by it
        verdict, missing = "unreachable", []
        try:
            status, data = probe._rpc("tools/list", {}, credentials)
        except OSError:
            status, data = 0, {}
        result = data.get("result") if isinstance(data, dict) else None
        tools = result.get("tools") if isinstance(result, dict) else None
        if status in UNAUTHORISED:
            verdict = "unauthorised"
        elif status == HTTP_OK and isinstance(tools, list):
            advertised = {t.get("name") for t in tools if isinstance(t, dict)}
            missing = sorted({*config.read_tools.values(), *config.write_tools.values()} - advertised)
            verdict = "tool_missing" if missing else "ok"
        with self._lock:
            if verdict == "ok":
                self._verified[name] = digest
            else:
                self._verified.pop(name, None)
        return {"name": name, "verdict": verdict, "missing_tools": missing, "digest": digest}

    def listing(self) -> list[dict[str, Any]]:
        """Return the registered servers as dictionaries for display."""
        with self._lock:
            return [
                {
                    "name": c.name,
                    "connector": c.connector_id,
                    "approved": c.name in self._approved,
                    "verified": self._verified.get(c.name) == registration_digest(c),
                    "digest": registration_digest(c),
                    "tools": sorted({*c.read_tools.values(), *c.write_tools.values()}),
                }
                for c in sorted(self._configs.values(), key=lambda c: c.name)
            ]

    def approve(self, name: str, *, by_owner: bool, digest: str | None = None) -> bool:
        """Approve a registered server if the owner asked and the digest matches the checked form."""
        with self._lock:
            config = self._configs.get(name)
            if not by_owner or config is None:
                return False
            verified = self._verified.get(name)
            if verified is None or verified != registration_digest(config) or (digest is not None and digest != verified):
                return False  # never approved unverified, or a form other than the one that was checked
            self._approved.add(name)
            return True

    def revoke(self, name: str, hub: ConnectorHub | None = None) -> None:
        """Withdraw approval from a server and clear its verified status."""
        with self._lock:
            self._approved.discard(name)
            self._verified.pop(name, None)
            config = self._configs.get(name)
        if hub is not None and config is not None:
            hub.unlink(config.connector_id)

    def install(self, hub: ConnectorHub, name: str, transport: Transport = mcp_transport, *, by_owner: bool = False) -> McpAdapter:
        """Put an approved, verified server's adapter in place of its catalogue entry's adapter. Anything else is refused."""
        with self._lock:
            config = self._configs.get(name)
            if not by_owner or config is None or name not in self._approved or self._verified.get(name) != registration_digest(config):
                raise CoreError("forbidden")
        adapter = McpAdapter(config, transport, lambda: name in self._approved)
        hub.install(config.connector_id, adapter)
        return adapter


class McpOwnerPort:
    """The owner's registration path as the Core API calls it (CON-01, PRD-4-22): declare, verify, approve and install one MCP server.

    The API route checks that the caller is the active local owner before any method here runs. Declarations arrive as lists of
    `{scope|action, tool}` pairs and are turned into the config maps here; a duplicate scope or action is refused. Verification takes the
    address and token only for its one `tools/list` probe: they are neither stored nor returned. Installation goes through the connector hub,
    which replaces the catalogue entry's adapter and revokes its earlier credential, and only for an approved, verified registration."""

    def __init__(self, servers: McpServers, hub: ConnectorHub, transport: Transport = mcp_transport) -> None:
        self._servers, self._hub, self._transport = servers, hub, transport

    def listing(self) -> dict[str, Any]:
        """Return the adapter listing as a dictionary under an adapters key."""
        return {"adapters": self._servers.listing()}

    def declare(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Parse a server declaration from the request body and register it on the owner's behalf."""
        reads, writes = _pairs(body["read_tools"], "scope"), _pairs(body["write_tools"], "action")
        config = McpServerConfig(str(body["name"]), str(body["connector"]), frozenset(body["destinations"]), reads, writes)
        self._servers.declare(config, by_owner=True)
        return self._row(config.name)

    def verify(self, name: str, address: str, token: str) -> dict[str, Any]:
        """Verify a server's address and token by connecting to it and return the result."""
        return self._servers.verify(name, {"address": address, "token": token}, self._transport)

    def approve(self, name: str, digest: str) -> dict[str, Any]:
        """Approve a verified server for the given digest and return its current row."""
        if not self._servers.approve(name, by_owner=True, digest=digest):
            raise CoreError("forbidden")  # unverified, or not the form that was checked
        return self._row(name)

    def install(self, name: str) -> dict[str, Any]:
        """Install an approved server into the connector hub and return its current row."""
        self._servers.install(self._hub, name, self._transport, by_owner=True)  # refused unless approved and verified
        return self._row(name)

    def _row(self, name: str) -> dict[str, Any]:
        found = next((row for row in self._servers.listing() if row["name"] == name), None)
        if found is None:
            raise CoreError("not_found")
        return found


def _pairs(rows: object, key: str) -> dict[str, str]:
    if not isinstance(rows, list):
        raise CoreError("invalid_request")
    mapped = {str(row[key]): str(row["tool"]) for row in rows if isinstance(row, dict) and key in row and "tool" in row}
    if len(mapped) != len(rows):
        raise CoreError("invalid_request")  # one tool per scope or action
    return mapped


__all__ = ["McpAdapter", "McpOwnerPort", "McpServerConfig", "McpServers"]
