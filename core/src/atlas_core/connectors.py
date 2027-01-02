"""Connectors (Stage 6; USE_CASE_REGISTER section 5): the one place outside services plug in, so the app and the rules are the same for every one of them.

* **A catalogue held as data** (`connectors.json`): for each integration, what it can read, what it can change and how each change is judged (reversible, sends something out, spends money, unlocks physical
  access), how it behaves offline, what is kept and how a failure is reported. Adding an integration to the catalogue adds it to the app with no code.
* **A small adapter interface** (`Adapter`): `check`, `read`, `act`. The bundled `RestProfileAdapter` speaks a documented profile (`CONNECTOR_PROFILE.md`) to any service or bridge that implements it; a vendor's
  own adapter replaces it under the same id with `ConnectorHub.install`, and nothing else changes.
* **The same rules for all.** Every change a connector can make is an action in the Action Gateway with the approval category its effect implies, so approval stays the closed list in PRD 4.4 and everything else is
  prompt-free; the owner connects, checks and disconnects only as the owner client; disconnecting refuses every action of that connector and deletes its credentials; credentials live in the secret store (the
  OS keychain) and are never logged, returned or put in an audit entry.
* **Nothing is assumed.** A service that does not answer is `needs_attention`, never "connected"; a command is reported as done only if the service said so.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import threading
import urllib.parse
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any, Protocol

from . import connector_custody, home_devices
from .actions import ActionGateway, ActionNotPerformed, ActionSpec, binding_of
from .booking_quote import quote_preview
from .connector_transport import request as urllib_transport
from .contracts import ContractError, validate
from .errors import CoreError
from .github_issues import REPO as GITHUB_REPO
from .github_issues import GitHubIssuesAdapter
from .home_energy import EnergyReportError, bridge_energy
from .macos import KeychainError
from .purchase_quote import purchase_preview
from .state_file import save_json_state
from .work_projects import project_snapshot

EFFECT = {"reversible": "local_reversible", "send": "external_send", "spend": "spend", "unlock": "physical_security"}  # the catalogue's words and the gateway's
FIELDS = (("address", False), ("token", True))  # what connecting asks for: where the service is, and the access token (the only secret)
ADDRESS = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{1,300}\Z")
STATES = ("not_connected", "connected", "needs_attention")
# A generic success bit is not evidence that a consequential action reached the approved destination.
CONSEQUENTIAL_STATES = {
    "home.unlock_door": "unlocked",
    "work.post_message": "sent",
    "messaging.send_message": "sent",
    "cloud_storage.upload": "uploaded",
}
_CONFIRMATION_REFERENCE = re.compile(r"[A-Za-z0-9._-]{1,80}\Z")


@dataclass(frozen=True)
class Entry:
    """One connector in the catalogue: its ID, title and the other fields its entry describes."""

    id: str
    title: str
    category: str
    summary: str
    read_scopes: tuple[str, ...]
    writes: tuple[dict[str, str], ...]
    offline: str
    retention: str
    failure: str


def catalogue() -> dict[str, Entry]:
    """Load the built-in connector catalogue from its bundled JSON file, keyed by connector ID."""
    raw = json.loads(resources.files("atlas_core").joinpath("connectors.json").read_text())
    return {
        key: Entry(key, v["title"], v["category"], v["summary"], tuple(v["read_scopes"]), tuple(v["write_scopes"]), v["offline"], v["retention"], v["failure"])
        for key, v in raw.items()
    }


class SecretStore(Protocol):
    """Store for connector secrets, keyed by name."""

    def get(self, name: str) -> str | None:
        """Return the secret stored under a name, or None when there is none."""
        ...

    def set(self, name: str, value: str) -> None:
        """Store a secret under a name."""
        ...

    def delete(self, name: str) -> None:
        """Remove the secret stored under a name."""
        ...


class MemorySecrets:
    """TEST ONLY and development: secrets kept in memory."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        """Return the secret stored under a name in memory, or None when there is none."""
        return self.items.get(name)

    def set(self, name: str, value: str) -> None:
        """Store a secret under a name in memory."""
        self.items[name] = value

    def delete(self, name: str) -> None:
        """Remove the in-memory secret stored under a name, if any."""
        self.items.pop(name, None)


class Adapter(Protocol):
    """Adapter that talks to one connector service to check, read and act on its data."""

    def check(self, credentials: Mapping[str, str]) -> str:
        """`ok`, `unauthorised` or `unreachable`."""
        ...

    def read(self, scope: str, credentials: Mapping[str, str]) -> dict[str, Any]:
        """Read the data for a scope from the connector service with the given credentials."""
        ...

    def act(self, action: str, payload: dict[str, Any], credentials: Mapping[str, str]) -> dict[str, Any]:
        """Do it and say what it did. A reversible action returns `previous`, the state it replaced."""
        ...

    # An adapter may also implement `account(credentials) -> str | None`: the provider account the credentials belong to (UC-043).


Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


class RestProfileAdapter:
    """The bundled adapter: the Atlas connector profile over HTTP (`CONNECTOR_PROFILE.md`). `GET /atlas/v1/ping`, `GET /atlas/v1/read/{scope}`, `POST /atlas/v1/act/{action}`, bearer token."""

    def __init__(self, transport: Transport = urllib_transport) -> None:
        self._transport = transport
        self._pinged: tuple[str, str, str | None] | None = None  # the last ping's address, token and account (UC-043)

    def _call(self, method: str, path: str, credentials: Mapping[str, str], body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        address = credentials.get("address", "")
        if not ADDRESS.match(address):
            raise OSError("bad_address")
        headers = {"Authorization": f"Bearer {credentials.get('token', '')}", "Accept": "application/json", "Content-Type": "application/json"}
        status, raw = self._transport(method, address.rstrip("/") + path, headers, None if body is None else json.dumps(body).encode())
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return status, data if isinstance(data, dict) else {}

    def check(self, credentials: Mapping[str, str]) -> str:
        """Check that the connector accepts the credentials and return the account it reports."""
        try:
            status, data = self._call("GET", "/atlas/v1/ping", credentials)
        except OSError:
            return "unreachable"
        account = data.get("account")  # kept for `account()`, so a link makes one ping, not two (UC-043)
        self._pinged = (credentials.get("address", ""), credentials.get("token", ""), account if isinstance(account, str) and account else None)
        if status in (401, 403):
            return "unauthorised"
        return "ok" if status == 200 else "unreachable"  # noqa: PLR2004

    def account(self, credentials: Mapping[str, str]) -> str | None:
        """The provider account named by the ping response, if it names one (UC-043). The ping `check()` just made is reused for the same credentials."""
        pinged = getattr(self, "_pinged", None)
        if pinged is not None and pinged[:2] == (credentials.get("address", ""), credentials.get("token", "")):
            self._pinged = None
            return pinged[2]
        try:
            _, data = self._call("GET", "/atlas/v1/ping", credentials)
        except OSError:
            return None
        value = data.get("account")
        return value if isinstance(value, str) and value else None

    def read(self, scope: str, credentials: Mapping[str, str]) -> dict[str, Any]:
        """Read the data for a scope from the connector service and return it."""
        status, data = self._call("GET", f"/atlas/v1/read/{urllib.parse.quote(scope, safe='')}", credentials)
        if status != 200:  # noqa: PLR2004
            raise OSError("read_failed")
        return data

    def act(self, action: str, payload: dict[str, Any], credentials: Mapping[str, str]) -> dict[str, Any]:
        """Send an action with its payload to the connector service and return the reply."""
        status, data = self._call("POST", f"/atlas/v1/act/{urllib.parse.quote(action, safe='')}", credentials, payload)
        if status != 200 or data.get("done") is not True:  # noqa: PLR2004
            raise OSError("act_failed")  # a command is reported as done only if the service said so
        return data


class ConnectorHub:
    """Hub that holds the connectors, their adapters, links and credential checks for the core."""

    def __init__(  # noqa: PLR0913 - explicit injected ports and the durable link generation file
        self,
        gateway: ActionGateway,
        secrets: SecretStore,
        adapters: Mapping[str, Adapter] | None = None,
        *,
        stop_watch: Callable[[str], None] | None = None,
        clock: Callable[[], datetime] | None = None,
        owner_is_active: Callable[[str], bool] = lambda _: False,
        on_link_written: Callable[[str], None] | None = None,
        generation_path: Path | None = None,
    ) -> None:
        self._gateway, self._secrets = gateway, secrets
        self._generation_path = generation_path
        self._memory_generations: dict[str, int] = {}
        self._stop_watch = stop_watch
        self._on_link_written = on_link_written  # UC-052: a link identity change is reported when it is written, not at the next watch round
        self._owner_is_active = owner_is_active
        self._clock = clock or (lambda: datetime.now(UTC))
        self._authority_lock = threading.RLock()
        self._link_revision: dict[str, int] = {}
        self._revoked: set[str] = set()  # CON-02: connectors whose revocation holds in memory even if the stored delete fails
        self._account_changed: set[str] = set()  # UC-043: refused because the provider named a different account; shown until the next link or disconnect
        self._entries = catalogue()
        default = RestProfileAdapter()
        self._adapters: dict[str, Adapter] = dict.fromkeys(self._entries, default) | {"github_work": GitHubIssuesAdapter()} | dict(adapters or {})
        self._default_adapter = default
        self._last_ok: dict[str, str] = {}  # UC-027: when each current link last answered a check, in this run only
        self._health: dict[str, str] = {}
        self._read_generation: dict[str, int] = {}
        for entry in self._entries.values():
            for write in entry.writes:
                gateway.register(self._spec(entry, write))
            gateway.revoke_connector(
                entry.id
            )  # nothing may act until a check in THIS run has positively authenticated it (`verify_all`, or the owner's connect or check)
            if self._credentials(entry.id) is not None:
                self._health[entry.id] = "unverified"

    # -- plugging in ------------------------------------------------------------------------------------------------------------------------------
    def install(self, connector_id: str, adapter: Adapter) -> None:
        """Replace the bundled adapter for one integration with the vendor's own. The catalogue, the actions, the approval rules and the screen do not change. The existing link is revoked and its saved credential deleted: the owner connects the new adapter's service again."""
        if connector_id not in self._entries:
            raise CoreError("not_found")
        with self._authority_lock:  # R8-P1-1: replacing an adapter revokes the credential issued to the previous one; it is never handed to the new adapter
            self.unlink(connector_id)  # revoke and delete first, so no read or check can pair the new adapter with the old credential
            self._adapters[connector_id] = adapter

    # -- state ------------------------------------------------------------------------------------------------------------------------------------
    def _link_snapshot(self, connector_id: str) -> tuple[dict[str, str], str] | None:
        if connector_id in self._revoked:
            return None
        stored = self._secrets.get(f"connector-{connector_id}")
        if stored is None:
            return None
        try:
            data = json.loads(stored)
        except ValueError:
            return None
        if not isinstance(data, dict) or "_revoked" in data or "_account_changed" in data:  # a tombstone left by a failed delete (CON-02), or the UC-043 notice
            return None
        return ({name: str(data.get(name, "")) for name, _ in FIELDS}, str(data.get("_link", "")))

    def _generations(self) -> dict[str, int] | None:
        """UC-052: how many links have been saved for each connector, kept across restarts and disconnects. It holds counts only, never a credential or
        address, and so is kept outside the secret store, which a disconnect leaves empty. None when the kept file cannot be read."""
        if self._generation_path is None:
            return self._memory_generations
        try:
            stored = json.loads(self._generation_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return None
        if not isinstance(stored, dict) or not all(type(count) is int and count >= 0 for count in stored.values()):
            return None
        return stored

    def _count_link(self, connector_id: str) -> None:
        counts = dict(self._generations() or {})
        counts[connector_id] = counts.get(connector_id, 0) + 1
        if self._generation_path is None:
            self._memory_generations = counts
        else:
            save_json_state(self._generation_path, counts, durable=True)

    def link_identity(self, connector_id: str) -> str | None:
        """UC-052: the watcher binding with the link generation. Any saved link since the labels were reviewed gives a different identity, even one
        that started and ended between two watch rounds. A link saved before generations were counted keeps its plain binding."""
        binding = self.watcher_binding(connector_id)
        if binding is None:
            return None
        counts = self._generations()
        if counts is None:
            return f"{binding}#unreadable"  # a damaged count never matches earlier reviewed labels
        generation = counts.get(connector_id, 0)
        return f"{binding}#{generation}" if generation else binding

    def _checked_at(self, connector_id: str) -> str | None:
        """UC-027: when the current link last answered a check, kept across a restart. The moment is bound to the link it was made for, so an
        earlier link's moment is never shown for a new one."""
        link = self._link_snapshot(connector_id)
        if link is None or not link[1]:
            return None
        try:
            stored = json.loads(self._secrets.get(f"connector-checked-{connector_id}") or "null")
        except ValueError:
            return None
        if isinstance(stored, dict) and stored.get("link") == link[1] and isinstance(stored.get("at"), str):
            return stored["at"]
        return None

    def _stored_account(self, connector_id: str) -> str | None:
        """The digest of the account the current link was made for, if one was recorded (UC-043)."""
        stored = self._secrets.get(f"connector-{connector_id}")
        try:
            data = json.loads(stored) if stored is not None else None
        except ValueError:
            return None
        value = data.get("_account") if isinstance(data, dict) else None
        return value if isinstance(value, str) and value else None

    def _account_digest(self, connector_id: str, credentials: Mapping[str, str], adapter: Adapter | None = None) -> str | None:
        probe = getattr(adapter or self._adapters[connector_id], "account", None)
        if probe is None:
            return None
        try:
            account = probe(credentials)
        except Exception:  # noqa: BLE001 - an unreadable account is no identity: nothing is compared
            return None
        return hashlib.sha256(account.encode("utf-8")).hexdigest() if account else None

    def _credentials(self, connector_id: str) -> dict[str, str] | None:
        current = self._link_snapshot(connector_id)
        return current[0] if current else None

    def _permitted(self, connector_id: str) -> tuple[frozenset[str], frozenset[str]]:
        """CON-01: the read scopes and writes the owner allowed for the current link. A link made before scopes could be chosen has all of them; a
        damaged choice allows nothing."""
        entry = self._entries[connector_id]
        reads, writes = frozenset(entry.read_scopes), frozenset(w["name"] for w in entry.writes)
        if self._link_snapshot(connector_id) is None:
            return frozenset(), frozenset()
        data = json.loads(self._secrets.get(f"connector-{connector_id}") or "{}")

        def chosen(name: str, full: frozenset[str]) -> frozenset[str]:
            if name not in data:
                return full
            kept = data[name]
            return full & frozenset(k for k in kept if isinstance(k, str)) if isinstance(kept, list) else frozenset()

        return chosen("_reads", reads), chosen("_writes", writes)

    def _adapter_kind(self, connector_id: str) -> str:
        """CON-01: which registered, typed adapter serves an entry; nothing else can."""
        adapter = self._adapters[connector_id]
        if adapter is self._default_adapter:
            return "atlas_profile"
        return "github_issues" if isinstance(adapter, GitHubIssuesAdapter) else "registered"

    def _state(self, connector_id: str) -> str:
        if self._credentials(connector_id) is None:
            return "not_connected"
        return "needs_attention" if self._health.get(connector_id) in ("unauthorised", "unreachable", "unverified") else "connected"

    def listing(self) -> dict[str, Any]:
        """Return a listing of every connector with its described state."""
        return {"connectors": [self._describe(e) for e in self._entries.values()]}

    def _describe(self, entry: Entry) -> dict[str, Any]:
        state = self._state(entry.id)
        reads, writes = self._permitted(entry.id)
        return {
            "id": entry.id,
            "title": entry.title,
            "category": entry.category,
            "summary": entry.summary,
            "state": state,
            "problem": self._health.get(entry.id)
            if state == "needs_attention"
            else ("identity_changed" if state == "not_connected" and self._account_changed_notice(entry.id) else None),
            "read_scopes": list(entry.read_scopes),
            "writes": [{"name": w["name"], "title": w["title"], "approval": self._approval(w["effect"])} for w in entry.writes],
            "offline": entry.offline,
            "retention": entry.retention,
            "failure": entry.failure,
            "fields": [{"name": name, "secret": secret} for name, secret in FIELDS],
            "adapter": self._adapter_kind(entry.id),
            "permitted_reads": [scope for scope in entry.read_scopes if scope in reads],
            "permitted_writes": [w["name"] for w in entry.writes if w["name"] in writes],
            "last_ok_at": self._last_ok.get(entry.id) or self._checked_at(entry.id),
            "last_ok_before_restart": entry.id not in self._last_ok and self._checked_at(entry.id) is not None,
            "identity": self._identity(entry.id),
        }

    def _identity(self, connector_id: str) -> dict[str, str | None]:
        """CON-01 / UC-027: which service and which provider account the current link is for. The service is its host and path (never the
        token, the userinfo or a query); the account is a short fingerprint of the digest the Core compares for UC-043, never its name."""
        current = self._credentials(connector_id)
        if current is None:
            return {"service": None, "account": None}
        try:
            parts = urllib.parse.urlsplit(current.get("address", ""))
            host = parts.hostname or ""
            service = (host + (f":{parts.port}" if parts.port else "") + parts.path.rstrip("/")) if host else None
        except ValueError:  # an address that does not parse names no service
            service = None
        digest = self._stored_account(connector_id)
        return {"service": service, "account": digest[:12] if digest else None}

    @staticmethod
    def _approval(effect: str) -> str:
        return {"reversible": "never", "send": "always", "spend": "always", "unlock": "always"}[effect]

    # -- the owner's three moves ------------------------------------------------------------------------------------------------------------------
    def _link_request(
        self, entry: Any, fields: Mapping[str, str], reads: Collection[str] | None, writes: Collection[str] | None
    ) -> tuple[dict[str, str], dict[str, list[str]]]:
        """The checked credentials and allowed scopes of a link request; refused when a scope is not listed or a required field is empty."""
        if not set(reads or ()) <= set(entry.read_scopes) or not set(writes or ()) <= {w["name"] for w in entry.writes}:
            raise CoreError("invalid_request")
        limits = {name: sorted(set(kept)) for name, kept in (("_reads", reads), ("_writes", writes)) if kept is not None}
        credentials = {name: str(fields.get(name, "")) for name, _secret in FIELDS}
        if not credentials["address"] or not credentials["token"]:
            raise CoreError("invalid_request")
        return credentials, limits

    def _begin_link(self, connector_id: str, owner_active: Callable[[], bool], only_unlinked_verified: bool) -> tuple[int, Any]:
        """Start a link attempt for this connector and return its number and adapter; refused when the owner is not active or an unlinked-only link finds one."""
        with self._authority_lock:
            if not owner_active():
                raise CoreError("forbidden")
            if only_unlinked_verified and self._credentials(connector_id) is not None:
                raise CoreError("conflict")
            attempt = self._link_revision.get(connector_id, 0) + 1
            self._link_revision[connector_id] = attempt
            return attempt, self._adapters[connector_id]

    def _store_link(self, connector_id: str, credentials: dict[str, str], limits: dict[str, list[str]], verdict: str, account: str | None) -> None:
        """Keep a verified link: the credentials, scopes and provider account are stored, and the old reads and health are reset. Caller holds the lock."""
        self._health[connector_id] = "unverified"
        self._gateway.revoke_connector(connector_id)
        self._invalidate_reads(connector_id)
        record = credentials | {"_link": uuid.uuid4().hex} | ({"_account": account} if account is not None else {}) | limits
        self._count_link(connector_id)  # UC-052: counted before the record is kept, so a record that comes back byte for byte is still a later link
        self._secrets.set(f"connector-{connector_id}", json.dumps(record))
        self._revoked.discard(connector_id)
        self._account_changed.discard(connector_id)
        self._last_ok.pop(connector_id, None)
        self._apply(connector_id, verdict)
        if self._on_link_written is not None:
            self._on_link_written(connector_id)  # UC-052: the new identity is visible now; an A -> B -> A switch is recorded even with no watch round between

    def link(
        self,
        connector_id: str,
        fields: Mapping[str, str],
        *,
        owner_active: Callable[[], bool] = lambda: True,
        only_unlinked_verified: bool = False,
        reads: Collection[str] | None = None,
        writes: Collection[str] | None = None,
    ) -> dict[str, Any]:
        """`reads` and `writes` are the scopes the owner allows this link (CON-01); None means every scope the catalogue lists for it."""
        entry = self._entry(connector_id)
        credentials, limits = self._link_request(entry, fields, reads, writes)
        attempt, adapter = self._begin_link(connector_id, owner_active, only_unlinked_verified)
        verdict = self._check_verdict(connector_id, credentials, adapter)
        account = self._account_digest(connector_id, credentials, adapter) if verdict == "ok" else None
        with self._authority_lock:
            if not owner_active():
                raise CoreError("forbidden")
            if self._link_revision.get(connector_id) != attempt or self._adapters[connector_id] is not adapter:
                return self._describe(entry)  # superseded link request; never replace the newer authority
            prior = self._stored_account(connector_id)
            if verdict == "ok" and prior is not None and account is not None and account != prior:
                # UC-043: a different provider account never takes over a link silently; the earlier authority is revoked and the owner must unlink first.
                return self._revoke_refused_relink(connector_id, entry, "identity_changed")
            if verdict == "unauthorised" or (only_unlinked_verified and verdict != "ok"):
                # A refused re-link must not leave an earlier authority in force (ATLAS-CONN-085, CON-02).
                return self._revoke_refused_relink(connector_id, entry, verdict)
            self._store_link(connector_id, credentials, limits, verdict, account)
            return self._describe(entry)

    def protect_connection(self, connector: str, path: Path, phrase: str, *, owner_active: Callable[[], bool]) -> dict[str, object]:
        """Protect a connector connection at a path with a phrase, if the owner is active."""
        self._entry(connector)
        if not owner_active():
            raise CoreError("forbidden")
        with self._authority_lock:
            snapshot = self._link_snapshot(connector)
            revision = self._link_revision.get(connector, 0)
            reads, writes = self._permitted(connector)
        if snapshot is None or not snapshot[1]:
            raise CoreError("source_denied")
        fields, _ = snapshot
        selected = connector_custody.ArchivedConnection(connector, fields["address"], fields["token"], tuple(sorted(reads)), tuple(sorted(writes)))

        def current() -> bool:
            with self._authority_lock:
                return owner_active() and self._link_revision.get(connector, 0) == revision and self._link_snapshot(connector) == snapshot

        return connector_custody.save(path, phrase, selected, allowed=frozenset(self._entries), current=current)

    def preview_protected_connection(self, path: Path, phrase: str, *, owner_active: Callable[[], bool]) -> dict[str, object]:
        """Inspect a protected connection file with its phrase and return the result without changing it."""
        if not owner_active():
            raise CoreError("forbidden")
        result = connector_custody.inspect(path, phrase, allowed=frozenset(self._entries))
        if not owner_active() or not connector_custody.review_is_current(path, str(result["review_sha256"])):
            raise CoreError("forbidden")
        return result

    def reconnect_protected_connection(
        self,
        path: Path,
        phrase: str,
        review: str,
        address: str,
        *,
        owner_active: Callable[[], bool],
    ) -> dict[str, Any]:
        # A restore never chooses an address from the archive by itself. The owner
        # must enter the complete expected endpoint to approve this one ping.
        """Reconnect a protected connection file with its phrase, replacing the old link if the owner is active."""
        if not owner_active():
            raise CoreError("forbidden")
        previous = connector_custody.reveal(path, phrase, review, allowed=frozenset(self._entries))
        if address != previous.address:
            raise CoreError("conflict")
        return self.link(
            previous.connector,
            {"address": address, "token": previous.token},
            only_unlinked_verified=True,
            owner_active=lambda: owner_active() and connector_custody.review_is_current(path, review),
            reads=previous.reads,
            writes=previous.writes,
        )

    def _check_verdict(self, connector_id: str, credentials: Mapping[str, str], adapter: Adapter | None = None) -> str:
        try:
            verdict = (adapter or self._adapters[connector_id]).check(credentials)
        except Exception:  # noqa: BLE001 - a failed provider check grants no authority
            return "unreachable"
        return verdict if verdict in ("ok", "unauthorised", "unreachable") else "unreachable"

    def _invalidate_reads(self, connector_id: str) -> None:
        self._read_generation[connector_id] = self._read_generation.get(connector_id, 0) + 1
        if self._stop_watch is not None:
            self._stop_watch(connector_id)

    def _apply(self, connector_id: str, verdict: str) -> None:
        """The one place a health result changes authority: `ok` enables the connector's actions, anything else revokes them at once."""
        self._health[connector_id] = verdict
        if verdict == "ok":
            self._last_ok[connector_id] = self._clock().isoformat()
            link = self._link_snapshot(connector_id)
            if link is not None and link[1]:
                with contextlib.suppress(Exception):  # the moment is also kept for a restart; a store that refuses it still shows it for this run
                    self._secrets.set(f"connector-checked-{connector_id}", json.dumps({"at": self._last_ok[connector_id], "link": link[1]}))
            allowed = self._permitted(connector_id)[1]
            withheld = frozenset(f"{connector_id}.{w['name']}" for w in self._entries[connector_id].writes if w["name"] not in allowed)
            self._gateway.allow_connector(connector_id, withheld)
        else:
            self._gateway.revoke_connector(connector_id)
            self._invalidate_reads(connector_id)

    def check(self, connector_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Check that a connector is still linked and healthy and return the result."""
        entry = self._entry(connector_id)
        with self._authority_lock:
            if not owner_active():
                raise CoreError("forbidden")
            generation = self._read_generation.get(connector_id, 0)
            snapshot = self._link_snapshot(connector_id)
            adapter = self._adapters[connector_id]  # resolved with the credential, under the same lock: never a replacement's adapter
        if snapshot is None:
            raise CoreError("conflict")
        credentials, link_id = snapshot
        verdict = self._check_verdict(connector_id, credentials, adapter)
        with self._authority_lock:
            if not owner_active():
                raise CoreError("forbidden")
            if generation == self._read_generation.get(connector_id, 0) and snapshot == self._link_snapshot(connector_id):
                if verdict == "ok" and not link_id:
                    # Older installs saved credentials but no stable identity to scope undo.
                    # Persist a fresh binding before granting action authority.
                    try:
                        self._secrets.set(f"connector-{connector_id}", json.dumps(credentials | {"_link": uuid.uuid4().hex}))
                    except (OSError, KeychainError):
                        verdict = "unverified"
                self._apply(connector_id, verdict)
            return self._describe(entry)

    def verify_all(self) -> None:
        """Only checks for the same current connection can change its authority."""
        for entry in self._entries.values():
            if self._credentials(entry.id) is not None:
                try:
                    self.check(entry.id)
                except CoreError:
                    continue  # owner disconnected between the presence check and the liveness check

    def unlink(self, connector_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Remove the link to a connector and forget its credentials."""
        entry = self._entry(connector_id)
        with self._authority_lock:
            if not owner_active():
                raise CoreError("forbidden")
            self._link_revision[connector_id] = self._link_revision.get(connector_id, 0) + 1
            self._health[connector_id] = "unauthorised"
            self._gateway.revoke_connector(connector_id)
            self._last_ok.pop(connector_id, None)
            self._revoked.add(connector_id)  # CON-02: holds for this run before any storage call can fail
            with contextlib.suppress(Exception):  # the last check of a link that no longer exists is not kept
                self._secrets.delete(f"connector-checked-{connector_id}")
            try:
                self._secrets.delete(f"connector-{connector_id}")
            except Exception:
                # The stored credential survived the failed delete. Replace it with a tombstone so a reload cannot restore it; the error still reaches the caller.
                with contextlib.suppress(Exception):
                    self._secrets.set(f"connector-{connector_id}", json.dumps({"_revoked": uuid.uuid4().hex}))
                raise
            finally:
                self._invalidate_reads(connector_id)
            self._health.pop(connector_id, None)
            self._account_changed.discard(connector_id)
            return self._describe(entry)

    def _revoke_refused_relink(self, connector_id: str, entry: Entry, problem: str) -> dict[str, Any]:
        """CON-02: a refused relink revokes the earlier link's authority at once, by the unlink path (same lock, held by the caller). The earlier
        credential is deleted, so a later check or verify_all cannot restore it, and the owner must connect again."""
        self.unlink(connector_id)
        if problem == "identity_changed":
            self._account_changed.add(connector_id)
            with contextlib.suppress(Exception):  # kept in the store too, so the notice survives a restart until the next link or disconnect
                self._secrets.set(f"connector-{connector_id}", json.dumps({"_account_changed": uuid.uuid4().hex}))
        return self._describe(entry) | {"state": "not_connected", "problem": problem}

    def _account_changed_notice(self, connector_id: str) -> bool:
        """UC-043: the owner has not yet linked again after a refused different account (kept in memory and in the store)."""
        if connector_id in self._account_changed:
            return True
        try:
            data = json.loads(self._secrets.get(f"connector-{connector_id}") or "null")
        except ValueError:
            return False
        return isinstance(data, dict) and "_account_changed" in data

    def _entry(self, connector_id: str) -> Entry:
        entry = self._entries.get(connector_id)
        if entry is None:
            raise CoreError("not_found")
        return entry

    # -- reading and acting (for the agents and the action gateway) ---------------------------------------------------------------------------------
    def read(self, connector_id: str, scope: str) -> dict[str, Any]:
        """Read one scope from a linked connector after checking the scope is allowed."""
        entry = self._entry(connector_id)
        if scope not in entry.read_scopes:
            raise CoreError("source_denied")
        return self._authorised_read(connector_id, scope)

    def _authorised_read(self, connector_id: str, scope: str) -> dict[str, Any]:
        # Do not hold the authority lock across provider I/O. The booking action can call this
        # while holding the Action Gateway lock, and revocation takes those locks in reverse order.
        generation = self._read_generation.get(connector_id, 0)
        snapshot = self._link_snapshot(connector_id)
        adapter = self._adapters[connector_id]

        def still_current() -> bool:
            return (
                snapshot is not None
                and bool(snapshot[1])
                and self._health.get(connector_id) == "ok"
                and self._link_snapshot(connector_id) == snapshot
                and self._adapters[connector_id] is adapter
                and self._read_generation.get(connector_id, 0) == generation
            )

        if snapshot is None or not still_current():
            raise CoreError("source_denied")
        reads = self._permitted(connector_id)[0]
        if not reads or (scope in self._entries[connector_id].read_scopes and scope not in reads):
            raise CoreError("source_denied")  # CON-01: the owner did not allow this link to read it (the revision mark needs any one read)
        result = adapter.read(scope, snapshot[0].copy())
        if not still_current():
            raise CoreError("source_denied")
        return result

    def may_watch(self, connector_id: str) -> bool:
        """Report whether a connector is linked, healthy and holds credentials, so it can be watched."""
        return connector_id in self._entries and self._health.get(connector_id) == "ok" and self._credentials(connector_id) is not None

    def watcher_binding(self, connector_id: str) -> str | None:
        """Stable opaque link identity for kept notices, and never provider credentials."""
        if not self.may_watch(connector_id):
            return None
        snapshot = self._link_snapshot(connector_id)
        return snapshot[1] if snapshot is not None and snapshot[1] else None

    def watcher_revision(self, connector_id: str) -> str | None:
        """Read a fixed revision-only endpoint, never a document, order, device action or message body."""
        if not self.may_watch(connector_id):
            return None
        generation = self._read_generation.get(connector_id, 0)
        credentials = self._credentials(connector_id)
        if credentials is None:
            return None
        try:
            report = self._authorised_read(connector_id, "watch_revision")
        except (CoreError, OSError, ValueError):
            return None
        if not self.may_watch(connector_id) or generation != self._read_generation.get(connector_id, 0):
            return None
        if not isinstance(report, dict) or set(report) != {"revision"}:
            return None
        stamp = report["revision"]
        return stamp if isinstance(stamp, str) and re.fullmatch(r"[A-Za-z0-9._-]{8,120}", stamp) else None

    def investment_report(self) -> dict[str, Any] | None:
        """Return the investment report from the linked investment connector, or None when unavailable."""
        try:
            view = self._authorised_read("brokerage", "valuations")
        except (CoreError, OSError, ValueError):
            return None
        return view if isinstance(view, dict) else None

    def briefing_status(self, connector_id: str) -> dict[str, Any] | None:
        """Only fixed read-only bridge views; the explicit schedule selects which to ask for."""
        scopes = {"weather": "forecast", "travel": "status_updates"}
        scope = scopes.get(connector_id)
        if scope is None or not self.may_watch(connector_id):
            return None
        try:
            view = self._authorised_read(connector_id, scope)
        except (CoreError, OSError, ValueError):
            return None
        return view if isinstance(view, dict) else None

    def travel_booking_preview(self, quote_id: str, clock: Callable[[], datetime]) -> dict[str, Any]:
        """Build the travel booking preview for a quote from the linked travel connector."""
        generation = self._read_generation.get("travel", 0)
        credentials = self._credentials("travel")
        if credentials is None:
            return {"status": "not_connected"}
        if self._state("travel") != "connected":
            return {"status": "unavailable"}
        try:
            report = self._authorised_read("travel", "booking_preview")
        except (CoreError, OSError, ValueError):
            return {"status": "unavailable"}
        result = quote_preview(report, quote_id, clock())
        if generation != self._read_generation.get("travel", 0) or not self.may_watch("travel"):
            return {"status": "unavailable"}
        return result

    def shopping_purchase_preview(self, quote_id: str, clock: Callable[[], datetime]) -> dict[str, Any]:
        """Build the shopping purchase preview for a quote from the linked shopping connector."""
        generation = self._read_generation.get("shopping", 0)
        link = self._link_snapshot("shopping")
        if link is None:
            return {"status": "not_connected"}
        if not self.may_watch("shopping") or not link[1]:
            return {"status": "unavailable"}
        try:
            report = self._authorised_read("shopping", "purchase_preview")
        except (CoreError, OSError, ValueError):
            return {"status": "unavailable"}
        result = purchase_preview(report, quote_id, clock())
        if self._read_generation.get("shopping", 0) != generation or self._link_snapshot("shopping") != link or not self.may_watch("shopping"):
            return {"status": "unavailable"}
        return result

    def home_energy(self, change_at: datetime | None = None) -> dict[str, Any]:
        """Answer one explicit owner request from the connected bridge; no background poll or retained copy."""
        generation = self._read_generation.get("home", 0)
        credentials = self._credentials("home")
        if credentials is None:
            return {"status": "not_connected", "summary": None}
        if self._state("home") != "connected":
            return {"status": "unavailable", "summary": None}
        try:
            summary, detail = bridge_energy(self._authorised_read("home", "energy"), change_at)
        except (CoreError, OSError, EnergyReportError):
            return {"status": "unavailable", "summary": None}
        if generation != self._read_generation.get("home", 0) or credentials != self._credentials("home") or self._state("home") != "connected":
            return {"status": "unavailable", "summary": None}
        data: dict[str, Any] = {
            "starts_at": summary.starts_at.isoformat(),
            "ends_at": summary.ends_at.isoformat(),
            "measured_wh": summary.measured_wh,
            "estimated_wh": summary.estimated_wh,
            "measured_seconds": summary.measured_seconds,
            "estimated_seconds": summary.estimated_seconds,
            "missing_seconds": summary.missing_seconds,
            **detail,
        }
        if summary.measured_days:
            data["measured_days"] = [{"day": day.isoformat(), "energy_wh": wh} for day, wh in summary.measured_days]
        if summary.comparison is not None:
            data["comparison"] = {
                "split_at": summary.comparison.split_at.isoformat(),
                "earlier_wh": summary.comparison.earlier_wh,
                "later_wh": summary.comparison.later_wh,
            }
        if summary.change_comparison is not None:
            measured, duration = summary.change_comparison
            data["change_comparison"] = {
                "split_at": measured.split_at.isoformat(),
                "duration_seconds": duration,
                "earlier_wh": measured.earlier_wh,
                "later_wh": measured.later_wh,
            }
        return {"status": "available", "summary": data}

    def home_device_state(self) -> dict[str, Any]:
        """Return the current state of the linked home devices."""
        if self._link_snapshot("home") is None:
            return {"state": "not_connected", "devices": []}
        try:
            snapshot = self._link_snapshot("home")
            generation = self._read_generation.get("home", 0)
            listed = home_devices.states(self._authorised_read("home", "device_state"), self._clock())
            if snapshot != self._link_snapshot("home") or generation != self._read_generation.get("home", 0):
                return {"state": "unavailable", "devices": []}
        except (CoreError, OSError, EnergyReportError):
            return {"state": "unavailable", "devices": []}
        return {"state": "available", "devices": listed}

    def _check_heating_request(self, payload: dict[str, Any], current: tuple[dict[str, str], str]) -> None:
        """The request's own target, link and owner checks, before the live device is read."""
        if not home_devices.accepts(payload):
            raise ActionNotPerformed("invalid_device_target")
        if "scheduled_link" in payload and payload["scheduled_link"] != current[1]:
            raise ActionNotPerformed("link_changed")
        self._require_scheduled_owner(payload)

    def _require_scheduled_owner(self, payload: dict[str, Any]) -> None:
        scheduled_owner = payload.get("scheduled_owner")
        if scheduled_owner is not None and not self._owner_is_active(scheduled_owner):
            raise ActionNotPerformed("owner_changed")

    def _check_live_heating(self, payload: dict[str, Any]) -> None:
        """The device must still exist, be changeable, and be at the version and target the owner approved."""
        live = next((row for row in self.home_device_state()["devices"] if row["id"] == payload["id"]), None)
        if live is None or not live["can_change"] or live["version"] != payload["version"] or live["target_tenths_c"] != payload["expected_tenths_c"]:
            raise ActionNotPerformed("device_state_changed")

    def _set_heating(self, payload: dict[str, Any], current: tuple[dict[str, str], str]) -> dict[str, Any]:
        self._check_heating_request(payload, current)
        generation = self._read_generation.get("home", 0)
        self._check_live_heating(payload)
        if self._link_snapshot("home") != current or generation != self._read_generation.get("home", 0):
            raise ActionNotPerformed("link_changed")
        self._require_scheduled_owner(payload)
        device_payload = {key: value for key, value in payload.items() if key not in {"scheduled_link", "scheduled_owner"}}
        reply = self._adapters["home"].act("set_heating_target", device_payload, current[0])
        previous = home_devices.receipt(payload, reply)
        if previous is None:
            raise OSError("heating_result_unconfirmed")
        return {"done": True, "previous": previous, "_undo_link": current[1]}

    def github_issues(self) -> dict[str, Any]:
        """Return the open issues from the linked GitHub work connector."""
        connector = "github_work"
        empty: dict[str, Any] = {"state": "not_connected", "repository": None, "issues": [], "more": False}
        link = self._link_snapshot(connector)
        if link is None:
            return empty
        invalid = empty | {"state": "unavailable"}
        match = GITHUB_REPO.fullmatch(link[0].get("address", ""))
        if match is None:
            return invalid
        generation = self._read_generation.get(connector, 0)
        try:
            report = self._authorised_read(connector, "issues")
            validate("GitHubIssueReport", report, "1.1")
        except (ContractError, CoreError, ValueError, OSError):
            return invalid
        if (
            report["repository"] != "/".join(match.groups())
            or self._link_snapshot(connector) != link
            or generation != self._read_generation.get(connector, 0)
            or not self.may_watch(connector)
        ):
            return invalid
        return report

    def work_projects(self) -> dict[str, Any]:
        """Return the work projects from the linked work connector."""
        link = self._link_snapshot("work")
        if link is None:
            return {"state": "not_connected", "projects": [], "more": False}
        generation = self._read_generation.get("work", 0)
        invalid = {"state": "unavailable", "projects": [], "more": False}
        try:
            result = project_snapshot(self._authorised_read("work", "projects"))
        except (CoreError, ValueError, OSError):
            return invalid
        if self._link_snapshot("work") != link or generation != self._read_generation.get("work", 0) or not self.may_watch("work"):
            return invalid
        return result

    def _verified_charge_scope(
        self,
        connector: str,
        payload: dict[str, Any],
        credentials: dict[str, str],
        link: str,
        generation: int,
    ) -> None:
        if (
            self._state(connector) != "connected"
            or self._read_generation.get(connector, 0) != generation
            or self._link_snapshot(connector) != (credentials, link)
        ):
            raise ActionNotPerformed("link_changed")
        if not self._gateway.current_dispatch_authorized():
            raise ActionNotPerformed("approval_state_changed")
        if datetime.fromisoformat(payload["expires_at"]) <= self._clock():
            raise ActionNotPerformed("quote_changed")

    def _book_exact_quote(self, payload: dict[str, Any], credentials: dict[str, str], link_id: str) -> dict[str, Any]:
        quote_id = payload.get("id")
        generation = self._read_generation.get("travel", 0)
        if not isinstance(quote_id, str):
            raise ActionNotPerformed("quote_required")
        current = self.travel_booking_preview(quote_id, self._clock)
        if current.get("status") != "reported_offer" or json.dumps(current.get("offer"), sort_keys=True) != json.dumps(payload, sort_keys=True):
            raise ActionNotPerformed("quote_changed")
        if generation != self._read_generation.get("travel", 0) or self._link_snapshot("travel") != (credentials, link_id):
            raise ActionNotPerformed("link_changed")
        self._verified_charge_scope("travel", payload, credentials, link_id, generation)
        if not self._gateway.reserve_external_charge("travel.book", payload["provider"], quote_id):
            raise ActionNotPerformed("quote_already_attempted")
        self._verified_charge_scope("travel", payload, credentials, link_id, generation)
        # From here a request may have been accepted by the provider. Any ambiguous reply must not be retried automatically.
        result = self._adapters["travel"].act("book", payload, credentials)
        ref = result.get("booking_reference")
        if result.get("done") is not True or result.get("quote_id") != quote_id or not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", ref):
            raise OSError("booking_not_confirmed")
        if type(result.get("paid_minor")) is not int or result.get("paid_minor") != payload["total_minor"] or result.get("currency") != payload["currency"]:
            raise OSError("booking_total_not_confirmed")
        return {"booking_reference": ref, "paid_minor": result["paid_minor"], "currency": result["currency"]}

    def _buy_exact_quote(self, payload: dict[str, Any], credentials: dict[str, str], link_id: str) -> dict[str, Any]:
        quote_id = payload.get("id")
        if not isinstance(quote_id, str):
            raise ActionNotPerformed("quote_required")
        generation = self._read_generation.get("shopping", 0)
        current = self.shopping_purchase_preview(quote_id, self._clock)
        if current.get("status") != "reported_offer" or json.dumps(current.get("offer"), sort_keys=True) != json.dumps(payload, sort_keys=True):
            raise ActionNotPerformed("quote_changed")
        if self._read_generation.get("shopping", 0) != generation or self._link_snapshot("shopping") != (credentials, link_id):
            raise ActionNotPerformed("link_changed")
        self._verified_charge_scope("shopping", payload, credentials, link_id, generation)
        if not self._gateway.reserve_external_charge("shopping.purchase", payload["vendor"], quote_id):
            raise ActionNotPerformed("quote_already_attempted")
        self._verified_charge_scope("shopping", payload, credentials, link_id, generation)
        result = self._adapters["shopping"].act("purchase", payload, credentials)
        ref = result.get("order_reference")
        if result.get("done") is not True or result.get("quote_id") != quote_id or not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", ref):
            raise OSError("purchase_not_confirmed")
        if type(result.get("paid_minor")) is not int or result["paid_minor"] != payload["total_minor"] or result.get("currency") != payload["currency"]:
            raise OSError("purchase_total_not_confirmed")
        return {"order_reference": ref, "paid_minor": result["paid_minor"], "currency": result["currency"]}

    def _run_consequential_bridge(
        self,
        name: str,
        connector: str,
        action: str,
        payload: dict[str, Any],
        current: tuple[dict[str, str], str],
    ) -> dict[str, Any]:
        expected_state = CONSEQUENTIAL_STATES.get(name)
        if expected_state is None:
            raise ActionNotPerformed("consequential_result_unsupported")
        generation = self._read_generation.get(connector, 0)
        if not current[1] or self._link_snapshot(connector) != current or not self._gateway.current_dispatch_authorized():
            raise ActionNotPerformed("approval_state_changed")
        digest = binding_of(name, payload)
        reply = self._adapters[connector].act(action, payload, current[0])
        reference = reply.get("effect_reference")
        if (
            reply.get("done") is not True
            or reply.get("effect_state") != expected_state
            or reply.get("effect_binding") != digest
            or not isinstance(reference, str)
            or not _CONFIRMATION_REFERENCE.fullmatch(reference)
            or self._link_snapshot(connector) != current
            or self._read_generation.get(connector, 0) != generation
            or self._health.get(connector) != "ok"
        ):
            raise OSError("consequential_result_unconfirmed")  # might already have happened; never replay blindly
        return {"done": True, "effect_reference": reference, "effect_state": expected_state}

    def _perform_write(
        self,
        entry: Entry,
        write: dict[str, str],
        name: str,
        payload: dict[str, Any],
        current: tuple[dict[str, str], Any],
        reversible: bool,
    ) -> dict[str, Any]:
        """Run one permitted connector write: the special-cased actions first, then the bridge or the connector's adapter."""
        credentials, link = current
        if name == "home.set_heating_target":
            return self._set_heating(payload, current)
        if name == "travel.book":
            return self._book_exact_quote(payload, credentials, link)
        if name == "shopping.purchase":
            return self._buy_exact_quote(payload, credentials, link)
        if write["effect"] in {"send", "unlock", "spend"}:
            return self._run_consequential_bridge(name, entry.id, write["name"], payload, current)
        result = self._adapters[entry.id].act(write["name"], payload, credentials)
        if reversible and not isinstance(result.get("previous"), dict):
            # The remote action may already have happened; report an ambiguous outcome.
            raise OSError("undo_unavailable")
        return result | {"_undo_link": link} if reversible else result

    def _perform_undo(
        self,
        entry: Entry,
        write: dict[str, str],
        name: str,
        previous: dict[str, Any],
        credentials: dict[str, str],
        result: dict[str, Any],
    ) -> None:
        """Restore the previous state of one reversible connector write, and confirm the restore."""
        if name == "home.set_heating_target":
            self._set_heating(previous, (credentials, result["_undo_link"]))
            return
        restored = self._adapters[entry.id].act(write["name"], previous, credentials)
        if restored.get("done") is not True:
            raise OSError("undo_not_confirmed")

    def _spec(self, entry: Entry, write: dict[str, str]) -> ActionSpec:
        name = f"{entry.id}.{write['name']}"
        reversible = write["effect"] == "reversible"

        def handler(payload: dict[str, Any]) -> dict[str, Any]:
            current = self._link_snapshot(entry.id)
            if current is None or self._health.get(entry.id) != "ok" or (reversible and not current[1]):
                raise ActionNotPerformed("not_connected")
            if write["name"] not in self._permitted(entry.id)[1]:
                raise ActionNotPerformed("scope_not_permitted")
            return self._perform_write(entry, write, name, payload, current, reversible)

        def matching(result: dict[str, Any]) -> dict[str, str] | None:
            current = self._link_snapshot(entry.id)
            if current is None or not current[1] or current[1] != result.get("_undo_link") or self._state(entry.id) != "connected":
                return None
            return current[0]

        def undo(_payload: dict[str, Any], result: dict[str, Any]) -> None:
            credentials, previous = matching(result), result.get("previous")
            if credentials is None or not isinstance(previous, dict):
                raise ActionNotPerformed("undo_unavailable")
            self._perform_undo(entry, write, name, previous, credentials, result)

        return ActionSpec(
            name,
            frozenset({EFFECT[write["effect"]]}),
            handler,
            undo if reversible else None,
            connector=entry.id,
            undo_available=(lambda result: matching(result) is not None) if reversible else None,
        )
