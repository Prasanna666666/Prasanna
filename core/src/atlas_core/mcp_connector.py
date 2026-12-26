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

The wire form is MCP JSON-RPC 2.0 (`tools/list`, `tools/call`) over HTTP POST, through an injected transport."""

from __future__ import annotations

import hashlib
import itertools
import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .connector_transport import request as urllib_transport
from .connectors import ADDRESS, ConnectorHub, Entry, Transport, catalogue
from .errors import CoreError

HTTP_OK = 200
UNAUTHORISED = (401, 403)


@dataclass(frozen=True)
class McpServerConfig:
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
    def __init__(self, config: McpServerConfig, transport: Transport = urllib_transport, approved: Callable[[], bool] = lambda: True) -> None:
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
        try:
            status, data = self._rpc("tools/list", {}, credentials)
        except OSError:
            return "unreachable"
        if status in UNAUTHORISED:
            return "unauthorised"
        tools = (data.get("result") or {}).get("tools") if isinstance(data.get("result"), dict) else None
        return "ok" if status == HTTP_OK and isinstance(tools, list) else "unreachable"

    def read(self, scope: str, credentials: Mapping[str, str]) -> dict[str, Any]:
        tool = self.config.read_tools.get(scope)
        if tool is None:
            raise OSError("tool_not_allowed")
        return self._call_tool(tool, {}, credentials)

    def act(self, action: str, payload: dict[str, Any], credentials: Mapping[str, str]) -> dict[str, Any]:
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
        if not by_owner:
            raise CoreError("forbidden")  # no model-created or unverified connector: only the owner's own request registers one
        _check_config(config, self._entries)
        with self._lock:
            if config.name in self._configs:
                raise CoreError("conflict")
            self._configs[config.name] = config

    def verify(self, name: str, credentials: Mapping[str, str], transport: Transport = urllib_transport) -> dict[str, Any]:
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
        with self._lock:
            self._approved.discard(name)
            self._verified.pop(name, None)
            config = self._configs.get(name)
        if hub is not None and config is not None:
            hub.unlink(config.connector_id)

    def install(self, hub: ConnectorHub, name: str, transport: Transport = urllib_transport, *, by_owner: bool = False) -> McpAdapter:
        """Put an approved, verified server's adapter in place of its catalogue entry's adapter. Anything else is refused."""
        with self._lock:
            config = self._configs.get(name)
            if not by_owner or config is None or name not in self._approved or self._verified.get(name) != registration_digest(config):
                raise CoreError("forbidden")
        adapter = McpAdapter(config, transport, lambda: name in self._approved)
        hub.install(config.connector_id, adapter)
        return adapter


__all__ = ["McpAdapter", "McpServerConfig", "McpServers"]
