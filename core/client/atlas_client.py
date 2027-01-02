"""A reference client for the Core API over its Unix socket (WP3.5). It speaks the real signed contract, so the whole conversation path can be exercised without the Mac app.

It is NOT the macOS app: the SwiftUI interface, Keychain key storage, permission dialogs and accessibility are built and verified on a Mac. This module fixes what the app must
do with the contract: sign every request (the applied version too), refuse a response whose version echo is wrong, show progress, cancel, show citations with their quotes, always
say which local model answered, and turn every state, error and limitation into plain words from `ux_catalogue.json`. Nothing here ever shows a raw error body, a stack trace, a
path or a source's content other than the cited quote.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import http.client
import json
import socket
import ssl
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from atlas_core.identity import sign_request

CATALOGUE = json.loads((Path(__file__).with_name("ux_catalogue.json")).read_text(encoding="utf-8"))
TERMINAL = ("completed", "partially_completed", "failed", "cancelled", "expired")
ECHO = "x-atlas-api-version"
DEFAULT_BUDGET = {"max_seconds": 120, "max_retries": 1}


class ClientError(Exception):
    """What the owner is told. `message` is catalogue text only; `code` is the Core's error code (or `connection`); nothing from the wire is kept."""

    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable


def message_for(code: str) -> str:
    return CATALOGUE["errors"].get(code, CATALOGUE["errors"]["internal_error"])


class _Unix(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class _PinnedTls(http.client.HTTPSConnection):
    """TLS to the relay that trusts exactly the certificate pinned from the pairing invite, checked before any byte of the request is sent."""

    def __init__(self, host: str, port: int, certificate_sha256: str, timeout: float) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = False  # trust is the pinned digest below, not a certificate authority or a name
        context.verify_mode = ssl.CERT_NONE
        super().__init__(host, port, timeout=timeout, context=context)
        self._pin = certificate_sha256

    def connect(self) -> None:
        super().connect()
        presented = self.sock.getpeercert(binary_form=True)
        if presented is None or not hmac.compare_digest(hashlib.sha256(presented).hexdigest(), self._pin):
            self.close()
            raise OSError("relay certificate is not the pinned one")


class AtlasClient:
    def __init__(
        self, socket_path: str, key: Ed25519PrivateKey, client_id: str, version: str = "1.1", clock: Callable[[], datetime] | None = None, timeout: float = 10.0
    ) -> None:
        self._path, self._key, self._id, self.version, self._timeout = socket_path, key, client_id, version, timeout
        self._clock = clock or (lambda: datetime.now(UTC))
        self._relay: tuple[str, int, str] | None = None

    def over_relay(self, host: str, port: int, certificate_sha256: str) -> AtlasClient:
        """The same signed client reaching the Core over the private relay, trusting only the pinned certificate."""
        remote = copy.copy(self)
        remote._relay = (host, port, certificate_sha256)
        return remote

    # -- transport -------------------------------------------------------------------------------------------------------------------------
    def _call(
        self,
        method: str,
        target: str,
        body: dict[str, Any] | None = None,
        *,
        discovery: bool = False,
        signed: bool = True,
        extra: dict[str, str] | None = None,
        nonce: str | None = None,
    ) -> http.client.HTTPResponse:
        raw = json.dumps(body).encode() if body is not None else b""
        applied = "1.0" if discovery else self.version
        headers = (
            sign_request(self._key, self._id, method, target, raw, self._clock(), nonce, version=applied) if signed else {"x-atlas-api-version": applied}
        )  # a caller's nonce is the one signed: it is never sent in a header that the signature does not cover
        connection = _Unix(self._path, self._timeout) if self._relay is None else _PinnedTls(*self._relay, self._timeout)
        try:
            connection.request(method, target, body=raw or None, headers={**headers, **(extra or {}), "content-type": "application/json"})
            response = connection.getresponse()
        except (OSError, http.client.HTTPException):
            connection.close()
            raise ClientError("connection", "Atlas is not running or cannot be reached. Open Atlas and try again.", True) from None
        response._conn = connection  # type: ignore[attr-defined]  # closed by the caller with _done
        if not discovery and self.version == "1.1" and response.getheader(ECHO) != "1.1":
            self._done(response)
            raise ClientError("internal_error", message_for("unsupported_version"))  # a 1.1 client rejects a response whose echo is absent or different
        return response

    @staticmethod
    def _done(response: http.client.HTTPResponse) -> None:
        response.close()
        response._conn.close()  # type: ignore[attr-defined]

    def _json(
        self,
        method: str,
        target: str,
        body: dict[str, Any] | None = None,
        *,
        discovery: bool = False,
        signed: bool = True,
        extra: dict[str, str] | None = None,
        nonce: str | None = None,
    ) -> Any:
        response = self._call(method, target, body, discovery=discovery, signed=signed, extra=extra, nonce=nonce)
        try:
            status, data = response.status, response.read()
        except (OSError, http.client.HTTPException):  # a Core that stalls after its headers is a connection failure, as one that never answers
            raise ClientError("connection", "Atlas is not running or cannot be reached. Open Atlas and try again.", True) from None
        finally:
            self._done(response)
        try:
            value = json.loads(data or b"{}")
        except ValueError:
            raise ClientError("internal_error", message_for("internal_error"), True) from None
        if status >= 400:  # noqa: PLR2004
            code = value.get("code") if isinstance(value, dict) else None
            raise ClientError(
                code if code in CATALOGUE["errors"] else "internal_error", message_for(code or ""), bool(isinstance(value, dict) and value.get("retryable"))
            )
        return value

    # -- the conversation path ------------------------------------------------------------------------------------------------------------
    def discover(self) -> dict[str, Any]:
        return self._json("GET", "/v1/version", discovery=True)

    def ask(self, question: str, scope: list[str], idempotency_key: str | None = None, budget: dict[str, int] | None = None) -> str:
        record = self._json(
            "POST",
            "/v1/tasks",
            {"objective": question, "source_scope": scope, "budget": budget or DEFAULT_BUDGET, "idempotency_key": idempotency_key or uuid.uuid4().hex},
        )
        return str(record["task_id"])

    def get(self, target: str) -> Any:
        """A signed GET of one API 1.1 path. The caller chooses the path; this method adds nothing to it (SCR-06 limits the paths the website may use)."""
        return self._json("GET", target)

    def with_timeout(self, seconds: float) -> AtlasClient:
        """The same signed client waiting up to `seconds` for a reply: for a call during which the local model writes."""
        patient = copy.copy(self)
        patient._timeout = seconds
        return patient

    def post_json(self, target: str, body: dict[str, Any] | None) -> Any:
        """A signed POST of one API 1.1 path with a JSON body. Same rule as `get`."""
        return self._json("POST", target, body)

    def enable_sources(self, sources: list[str], nonce: str) -> Any:
        """The owner's Get Started consent (API 1.1, POST /v1/consent): turn these source types on. The nonce makes the request single-use."""
        return self._json("POST", "/v1/consent", {"sources": sources}, nonce=nonce)

    def passage(self, task_id: str, index: int) -> str:
        """The cited span's text, for the "show the source passage" action (API 1.1)."""
        return str(self._json("GET", f"/v1/tasks/{task_id}/citations/{index}")["text"])

    def compute(self, kind: str, *args: str) -> dict[str, Any]:
        """An exact computation done by code (never by a model): arithmetic, convert, days_between, add_days, add_months, weekday (API 1.1)."""
        return self._json("POST", "/v1/compute", {"kind": kind, "args": list(args)})

    def public_only_search(self, query: str) -> dict[str, Any]:
        """Send an explicitly entered public query without opening any local task."""
        return self._json("POST", "/v1/web/search", {"query": query})

    def research(self, task_id: str, query: str) -> dict[str, Any]:
        """Legacy task-attached request shape; production Core refuses this operation."""
        return self._json("POST", f"/v1/tasks/{task_id}/research", {"task_id": task_id, "query": query})

    def act(self, action: str, payload: dict[str, Any], idempotency_key: str | None = None, approval_id: str | None = None) -> dict[str, Any]:
        """Propose one typed action as the owner (API 1.1; owner client only). The answer is `done`, `needs_approval` (with the exact payload and an approval id), `refused` or `failed`, with a code."""
        body: dict[str, Any] = {"action": action, "payload": payload, "idempotency_key": idempotency_key or uuid.uuid4().hex}
        if approval_id is not None:
            body["approval_id"] = approval_id
        return self._json("POST", "/v1/actions", body)

    def approve(self, approval_id: str) -> bool:
        """The owner approves one pending approval id; then the SAME action and payload are proposed again with it."""
        return bool(self._json("POST", "/v1/actions/approve", {"approval_id": approval_id})["granted"])

    def undo(self, action_id: str) -> dict[str, Any]:
        return self._json("POST", "/v1/actions/undo", {"action_id": action_id})

    def bulk_preview(self, domain: str, kind: str, ids: list[str], **change: str) -> dict[str, Any]:
        """UC-035: what one bulk change (archive, rename with `find`/`replace`, or set_field with `field`/`value`) would do to each record, with the exact count. Nothing is written."""
        return self._json("POST", "/v1/actions/bulk/preview", {"domain": domain, "kind": kind, "ids": ids, **change})

    def bulk_execute(self, preview: dict[str, Any]) -> dict[str, Any]:
        """Run exactly the previewed set: refused (and nothing written) if any record changed since the preview."""
        return self._json(
            "POST", "/v1/actions/bulk/execute", {"preview_id": preview["preview_id"], "set_digest": preview["set_digest"], "count": preview["count"]}
        )

    def bulk_undo(self, bulk_id: str) -> dict[str, Any]:
        return self._json("POST", "/v1/actions/bulk/undo", {"bulk_id": bulk_id})

    def action_receipts(self) -> list[dict[str, Any]]:
        """The owner's executed actions, newest first, with each one's outcome and whether it can be undone now (API 1.1; owner client only)."""
        return list(self._json("GET", "/v1/actions/receipts")["receipts"])

    def sync(self, ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Send a device's offline queue (API 1.1): each operation is applied once, in order; the results say applied, duplicate, conflict or rejected."""
        return list(self._json("POST", "/v1/sync", {"ops": ops})["results"])

    def records(self, domain: str) -> list[dict[str, Any]]:
        """The owner's own records of one domain: calendar, contacts or notes (API 1.1; owner client only)."""
        return list(self._json("GET", f"/v1/records/{domain}")["records"])

    def finance_summary(self) -> dict[str, Any]:
        """Spending by month and category, computed by code under a current Finance grant (API 1.1; owner client only)."""
        return self._json("GET", "/v1/finance/summary")

    def health_summary(self) -> dict[str, Any]:
        """Health readings summarised by code under a current Health grant (API 1.1; owner client only)."""
        return self._json("GET", "/v1/health/summary")

    def connectors(self) -> list[dict[str, Any]]:
        """Every integration Atlas knows and whether it is connected (API 1.1; owner client only)."""
        return list(self._json("GET", "/v1/connectors")["connectors"])

    def connect_connector(self, connector_id: str, address: str, token: str) -> dict[str, Any]:
        """Connect an integration. The token is stored by the Core and never comes back."""
        return self._json("POST", f"/v1/connectors/{connector_id}/connect", {"fields": {"address": address, "token": token}})

    def check_connector(self, connector_id: str) -> dict[str, Any]:
        return self._json("POST", f"/v1/connectors/{connector_id}/check", {})

    def disconnect_connector(self, connector_id: str) -> dict[str, Any]:
        return self._json("POST", f"/v1/connectors/{connector_id}/disconnect", {})

    def web_hosts(self) -> list[str]:
        """The hosts the owner allows the isolated browser to open (API 1.1; owner client only)."""
        return list(self._json("GET", "/v1/web/hosts")["hosts"])

    def add_web_host(self, host: str) -> list[str]:
        return list(self._json("POST", "/v1/web/hosts", {"host": host})["hosts"])

    def remove_web_host(self, host: str) -> list[str]:
        return list(self._json("POST", "/v1/web/hosts/remove", {"host": host})["hosts"])

    def read_web_page(self, url: str) -> dict[str, Any]:
        """One page on an allowed host, read in the isolated browser: untrusted text with its provenance."""
        return self._json("POST", "/v1/web/read", {"url": url})

    def review(self) -> dict[str, Any]:
        """The owner's review: calendar, finance and health, each answering only under its own grant (API 1.1; owner client only)."""
        return self._json("GET", "/v1/review")

    def conversations(self, query: str = "", view: str = "active") -> dict[str, Any]:
        """The owner's past questions (API 1.1; owner client only): pinned first, then newest first; `query` matches the question text, `view` is active, archived or all."""
        return self._json("POST", "/v1/conversations/search", {"query": query, "view": view})

    def change_conversation(self, task_id: str, change: str, approval_id: str | None = None) -> dict[str, Any]:
        """Pin, unpin, archive, unarchive or delete one conversation (API 1.1; owner client only). Delete removes it from the Core for good: without an
        approval_id it answers needs_approval and deletes nothing; with the owner's approval of exactly this conversation it deletes it."""
        body = {"task_id": task_id, "change": change}
        if approval_id is not None:
            body["approval_id"] = approval_id
        return self._json("POST", "/v1/conversations/change", body)

    def update_status(self) -> dict[str, Any]:
        """The installed app version and whether a rollback is possible (API 1.1; owner client only; absent unless the Core manages its own install)."""
        return self._json("GET", "/v1/app/updates")

    def install_update(self, folder: str) -> dict[str, Any]:
        """Install a signed release from a folder that holds manifest.json, manifest.sig and artefact.zip. A refusal comes back with its reason and changes nothing."""
        return self._json("POST", "/v1/app/updates/install", {"folder": folder})

    def rollback_update(self) -> dict[str, Any]:
        """Return to the previous app version (API 1.1; owner client only)."""
        return self._json("POST", "/v1/app/updates/rollback", {})

    def backup_status(self) -> dict[str, Any]:
        """The owner's backup destination, schedule, retention and last outcome (API 1.1; owner client only; absent unless the Core has a backup engine)."""
        return self._json("GET", "/v1/backup")

    def set_backup(self, **settings: Any) -> dict[str, Any]:
        """Set any of `destination` (a folder, or None), `daily_hour` (0-23, or None for no schedule) and `keep` (1-30). A refused destination comes back with its code and changes nothing."""
        return self._json("POST", "/v1/backup/settings", settings)

    def backup_now(self) -> dict[str, Any]:
        """Make and verify a backup now, then keep only the newest verified ones (API 1.1; owner client only)."""
        return self._json("POST", "/v1/backup/run", {})

    def verify_backup_now(self) -> dict[str, Any]:
        """Verify the newest backup in the destination now (API 1.1; owner client only)."""
        return self._json("POST", "/v1/backup/verify", {})

    def briefing(self) -> dict[str, Any]:
        """The briefing schedule, when the next one is due, and the latest briefing (API 1.1; owner client only)."""
        return self._json("GET", "/v1/briefing")

    def set_briefing_schedule(self, schedule: dict[str, Any] | None) -> dict[str, Any]:
        """Set the briefing schedule ({cadence, hour, minute, weekday}) or turn it off with None (API 1.1; owner client only)."""
        return self._json("POST", "/v1/briefing/schedule", {"schedule": schedule})

    def watchers(self) -> list[dict[str, Any]]:
        """Every source watcher with its state, cadence, daily budget and changes seen (API 1.1; owner client only)."""
        return list(self._json("GET", "/v1/watchers")["watchers"])

    def set_watcher(self, watcher_id: str, **settings: Any) -> list[dict[str, Any]]:
        """Pause or resume one watcher (`paused`), or set its `cadence_minutes` and `daily_budget` (API 1.1; owner client only)."""
        return list(self._json("POST", "/v1/watchers/settings", {"watcher_id": watcher_id, **settings})["watchers"])

    def remember(self, text: str, **options: Any) -> dict[str, Any]:
        """Remember a fact (API 1.1; owner client only): `confidence`, `source` ({"source_id", "location"?}) and `expires_at` are optional."""
        return self._json("POST", "/v1/memory/remember", {"text": text, **options})

    def search_memory(self, query: str = "", source_id: str | None = None) -> dict[str, Any]:
        """The owner's current memories matching every word of `query` (and citing `source_id`, when given)."""
        return self._json("POST", "/v1/memory/search", {"query": query, **({} if source_id is None else {"source_id": source_id})})

    def correct_memory(self, memory_id: str, expected_version: int, text: str) -> dict[str, Any]:
        """Correct a memory; the prior value stays in its history."""
        return self._json("POST", "/v1/memory/correct", {"memory_id": memory_id, "expected_version": expected_version, "text": text})

    def set_memory_expiry(self, memory_id: str, expected_version: int, expires_at: str | None) -> dict[str, Any]:
        """Set (or clear, with None) when a memory expires."""
        return self._json("POST", "/v1/memory/expiry", {"memory_id": memory_id, "expected_version": expected_version, "expires_at": expires_at})

    def delete_memory(self, memory_ids: list[str], approval_id: str | None = None) -> dict[str, Any]:
        """Delete memories for good, with their history. Without an approval_id this answers needs_approval and deletes nothing; with the approval
        for these exact ids it returns the content-free receipt."""
        body: dict[str, Any] = {"memory_ids": memory_ids}
        if approval_id is not None:
            body["approval_id"] = approval_id
        return self._json("POST", "/v1/memory/delete", body)

    def memory_deletions(self) -> dict[str, Any]:
        """The content-free audit of memory deletions."""
        return self._json("GET", "/v1/memory/deletions")

    def record_learning_feedback(self, workflow: str, strategy: str, signal: str) -> dict[str, Any]:
        """Record a content-free owner feedback signal for one workflow strategy."""
        return self._json("POST", "/v1/learning/feedback", {"workflow": workflow, "strategy": strategy, "signal": signal})

    def learning_report(self, workflow: str | None = None) -> dict[str, Any]:
        """Read aggregate continuous-intelligence feedback statistics."""
        query = "" if workflow is None else "?workflow=" + quote(workflow, safe="")
        return self._json("GET", "/v1/learning" + query)

    def learning_recommendation(self, workflow: str) -> dict[str, Any]:
        """Read a confidence-qualified advisory recommendation for a workflow."""
        return self._json("GET", "/v1/learning/recommendation?workflow=" + quote(workflow, safe=""))

    def attention(self) -> list[dict[str, Any]]:
        """What needs the owner's attention (API 1.1; owner client only): today, overlapping calendar events."""
        return list(self._json("GET", "/v1/attention")["items"])

    def storage(self) -> dict[str, Any]:
        """What Atlas holds by category, the free space, the pressure level and what Atlas does about it (API 1.1; owner client only; UC-044, UC-L24)."""
        return dict(self._json("GET", "/v1/storage"))

    def search_only(self, task_id: str) -> dict[str, Any]:
        """UC-L08 (API 1.1): for a task that failed because the local model was not available, what Atlas found for its question (no answer was written)."""
        return self._json("GET", f"/v1/tasks/{task_id}/found")

    def work(self, task_id: str) -> dict[str, Any]:
        """What a question has done so far, step by step (API 1.1; owner client only)."""
        return self._json("GET", f"/v1/tasks/{task_id}/work")

    def notifications(self) -> dict[str, Any]:
        """The owner's kept notifications, content-free, and each category's switch (API 1.1; owner client only)."""
        return dict(self._json("GET", "/v1/notifications"))

    def read_notification(self, notification_id: str) -> dict[str, Any]:
        return dict(self._json("POST", "/v1/notifications/read", {"notification_id": notification_id}))

    def dismiss_notification(self, notification_id: str) -> dict[str, Any]:
        return dict(self._json("POST", "/v1/notifications/dismiss", {"notification_id": notification_id}))

    def set_notification_category(self, category: str, on: bool) -> dict[str, Any]:
        return dict(self._json("POST", "/v1/notifications/preferences", {"category": category, "on": on}))

    def capabilities(self) -> list[dict[str, Any]]:
        """What Atlas can do now, computed by the Core from its real parts (API 1.1; owner client only)."""
        return list(self._json("GET", "/v1/capabilities")["capabilities"])

    def library_search(self, query: str, scope: list[str]) -> dict[str, Any]:
        """Search the enabled sources (API 1.1): results with a title and excerpt, plus how much of each source has been read."""
        return self._json("POST", "/v1/library/search", {"query": query, "scope": scope})

    def open_pairing_offer(self) -> dict[str, Any]:
        """An owner client opens a pairing offer for a new device (API 1.1): a single-use code, five minutes, and the Core's fingerprint to pin."""
        return self._json("POST", "/v1/devices/offer", {})

    def pair_device(self, code: str, device_id: str, label: str, public_key_b64: str, nonce: str) -> dict[str, Any]:
        """A NEW device pairs with the offer code (unsigned: it is not enrolled yet)."""
        return self._json(
            "POST", "/v1/devices/pair", {"code": code, "device_id": device_id, "label": label, "public_key": public_key_b64, "nonce": nonce}, signed=False
        )

    def devices(self) -> list[dict[str, Any]]:
        return list(self._json("GET", "/v1/devices")["devices"])

    def revoke_device(self, device_id: str) -> bool:
        return bool(self._json("POST", "/v1/devices/revoke", {"device_id": device_id})["revoked"])

    def enrol_self(self, role: str = "owner", bootstrap_code: str | None = None) -> dict[str, Any]:
        """First run: enrol THIS client's public key with the Core (unsigned, once, while no owner client exists; over the owner-only socket). Afterwards an owner client may
        enrol a member with a signed call (`enrol`)."""
        body = self._enrol_body(self._id, role)
        if bootstrap_code is not None:
            body["bootstrap_code"] = bootstrap_code  # the single-use code the process that started the Core handed to this app
        return self._json("POST", "/v1/enrol", body, signed=False)

    def enrol(self, client_id: str, public_key: Ed25519PublicKey, role: str = "member") -> dict[str, Any]:
        return self._json("POST", "/v1/enrol", self._enrol_body(client_id, role, public_key))

    def _enrol_body(self, client_id: str, role: str, public_key: Ed25519PublicKey | None = None) -> dict[str, Any]:
        raw = (public_key or self._key.public_key()).public_bytes_raw()
        return {"client_id": client_id, "public_key": base64.b64encode(raw).decode(), "role": role}

    def mode(self) -> str:
        """The owner's selected model mode (owner client only)."""
        return str(self._json("GET", "/v1/mode")["mode"])

    def set_mode(self, mode: str) -> str:
        """Select `default` or `research` (the deep model tier). Owner client only."""
        return str(self._json("POST", "/v1/mode", {"mode": mode})["mode"])

    def model_choice(self) -> dict[str, Any]:
        """The owner's model choice (`auto` or one eligible local model) and the eligible local models. Owner client only (PRD-4-06)."""
        return self._json("GET", "/v1/model-choice")

    def set_model_choice(self, choice: str) -> dict[str, Any]:
        """Choose `auto` or one eligible local model id, for the next task. Owner client only; an ineligible model is refused."""
        return self._json("POST", "/v1/model-choice", {"choice": choice})

    def consent(self) -> dict[str, Any]:
        """The owner's grants and, per source, whether macOS access is granted (an enrolled owner client only)."""
        return self._json("GET", "/v1/consent")

    def enable(self, sources: list[str]) -> dict[str, Any]:
        """The single Get Started consent: enable these source types."""
        return self._json("POST", "/v1/consent", {"sources": sources})

    def withdraw(self, grant_id: str) -> dict[str, Any]:
        return self._json("DELETE", f"/v1/consent/{grant_id}")

    def fetch(self, query: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        """The Core fetches for the model (API 1.1, POST /v1/fetch, owner only): one search across the permitted sources, with coverage."""
        body: dict[str, Any] = {"query": query}
        if filters:
            body["filters"] = filters
        return self._json("POST", "/v1/fetch", body)

    def index_status(self) -> dict[str, Any]:
        return self._json("GET", "/v1/index/status")

    def unreadable_files(self) -> dict[str, Any]:
        """Which files could not be read and why: opaque ids and reason codes only (an owner client)."""
        return self._json("GET", "/v1/index/unreadable")

    def cancel(self, task_id: str) -> dict[str, Any]:
        return self._json("POST", f"/v1/tasks/{task_id}/cancel")

    def status(self, task_id: str) -> dict[str, Any]:
        return self._json("GET", f"/v1/tasks/{task_id}")

    def events(self, task_id: str, after: int = 0) -> Iterator[dict[str, Any]]:
        """Events with seq > after, in order, until the task is finished (resumes by itself if the stream ends early)."""
        while True:
            response = self._call("GET", f"/v1/tasks/{task_id}/events?after={after}")
            try:
                if response.status != 200:  # noqa: PLR2004
                    code = json.loads(response.read() or b"{}").get("code", "")
                    raise ClientError(code if code in CATALOGUE["errors"] else "internal_error", message_for(code))
                for line in response:
                    if line.startswith(b"data: "):
                        event = json.loads(line[6:])
                        after = event["seq"]
                        yield event
                        if event["type"] in ("final", "error"):
                            return
            finally:
                self._done(response)
            if self.status(task_id)["state"] in TERMINAL:
                return
            time.sleep(0.05)

    def stream_window(self, task_id: str, after: int = 0, window: float = 1.0) -> list[dict[str, Any]]:
        """Events with seq > after that the Core sends within `window` seconds, for a page that refreshes itself. The stream is closed when the window
        ends; a frame cut short by the end is not kept, so the caller asks again from the last seq it holds."""
        response = self.with_timeout(window)._call("GET", f"/v1/tasks/{task_id}/events?after={after}")
        events: list[dict[str, Any]] = []
        deadline = time.monotonic() + window
        try:
            if response.status != 200:  # noqa: PLR2004
                return events
            while time.monotonic() < deadline:
                line = response.readline()
                if not line:
                    break
                if line.startswith(b"data: "):
                    event = json.loads(line[6:])
                    if isinstance(event, dict):
                        events.append(event)
        except (OSError, ValueError, http.client.HTTPException):
            pass  # the window ended mid-frame: the whole frames read so far are kept
        finally:
            self._done(response)
        return events

    def answer(self, task_id: str) -> dict[str, Any]:
        return self._json("GET", f"/v1/tasks/{task_id}/answer")

    def result(self, task_id: str, on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """Show progress until the task ends, then return the view of the answer (or raise ClientError with plain words)."""
        for event in self.events(task_id):
            if on_progress and event["type"] == "state":
                on_progress(CATALOGUE["task_states"][event["state"]])
            elif on_progress and event["type"] == "progress":
                on_progress(CATALOGUE["progress_steps"][event["step"]])
            elif event["type"] == "error":
                raise ClientError(event["error"]["code"], message_for(event["error"]["code"]), bool(event["error"].get("retryable")))
        return render(self.answer(task_id))

    def run_question(self, question: str, scope: list[str], on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        return self.result(self.ask(question, scope), on_progress)


# -- turning an answer into what the owner sees ---------------------------------------------------------------------------------------------------------------
def _locator(evidence: dict[str, Any]) -> str:
    kinds, locator = CATALOGUE["locator_kinds"], evidence["locator"]
    try:
        return str(kinds.get(locator["kind"], kinds["span_only"]).format_map(locator))
    except KeyError:  # a locator without the field its template needs: say "a passage" rather than guess
        return str(kinds["span_only"])


def _model_line(model, catalogue):
    if model is None:
        return catalogue["model_line_unknown"]
    label = catalogue["model_line"].format(model_id=model["model_id"], role=catalogue["model_roles"].get(model["role"], model["role"]))
    details = {
        "deep_model": "Atlas used the local research model.",
        "fallback_model": "Atlas used an approved local fallback because the first choice was unavailable.",
        "memory_fallback": "Atlas used an approved local fallback because the first choice did not fit in memory.",
    }
    return " ".join(filter(None, (label, details.get(model.get("route_reason")))))


def render(answer: dict[str, Any]) -> dict[str, Any]:
    """The view model of an answer: text, how far to trust it, which model wrote it, what was searched and what was not, and each citation with its quote."""
    cat = CATALOGUE
    model = answer.get("model")
    coverage = answer.get("coverage")
    searched_line = None
    if coverage is not None:
        template = cat["coverage_line_unknown_total"] if coverage["total"] is None else cat["coverage_line"]
        searched_line = f"{cat['coverage_state'][coverage['state']]} " + template.format(searched=coverage["searched"], total=coverage["total"])
    return {
        "text": answer["answer"],
        "trust": cat["verification"][answer["verification"]["status"]],
        "model_line": _model_line(model, cat),
        "coverage_line": searched_line,
        "notices": [cat["limitations"][x] for x in answer["limitations"]],
        "not_searched": [
            f"{cat['source_kinds'].get(n['source_type'], n['source_type'])}: {cat['not_searched_reasons'].get(n['reason_code'], '')}".strip()
            for n in answer["not_searched"]
        ],
        "citations": [
            {
                "label": f"{cat['source_kinds'].get(c['evidence']['source_type'], c['evidence']['source_type'])}, {_locator(c['evidence'])}",
                "quote": c.get("quote"),
                "evidence": c["evidence"],
            }
            for c in answer["citations"]
        ]
        or cat["no_citations"],
        "unproven_figures": answer["verification"]["unproven_figures"],
        "unproven_dates": answer["verification"]["unproven_dates"],
    }
