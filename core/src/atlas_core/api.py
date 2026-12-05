"""The Core API, independent of any transport: a request in, a response out.

Order of every request: identity (signed, fresh, single-use, not revoked), version negotiation, routing, contract validation, the service. Errors are always a
UserSafeError from the fixed taxonomy; the text of an exception, a question or a source never reaches a response or a log.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import API_VERSION, SUPPORTED_VERSIONS
from .contracts import ContractError, validate
from .errors import CoreError, UpdateError, status_of, user_error
from .events import SafeLog, new_id
from .identity import H_VERSION, BootstrapGate, ClientRegistry
from .service import (
    TERMINAL,
    BackupsPort,
    BriefingPort,
    ChangesPort,
    ConnectorsPort,
    ConsentPort,
    DevicesPort,
    MemoryPort,
    ModePort,
    NotificationsPort,
    OpsPort,
    TaskService,
    UpdatesPort,
    WatchersPort,
    WebPort,
)

JSON = "application/json"
SSE = "text/event-stream"
MAX_BODY_BYTES = 64 * 1024
FOLLOW_SECONDS = 30.0  # a stream of an unfinished task is followed this long, then ends (the client resumes with ?after=)
FOLLOW_POLL = 0.05
HTTP_ERROR = 400  # a code whose status is below this is a task outcome, reported on the stream; as a direct reply it is a conflict
ROUTE = re.compile(r"^/v1/(?:(version)|(tasks)|tasks/([A-Za-z0-9_-]{8,64})(?:/(cancel|answer|receipt|events)|/citations/([0-9]{1,4}))?)$")
CONSENT = re.compile(
    r"^/v1/(?:(consent)|consent/([A-Za-z0-9_-]{8,64})|(index/status)|(mode)|(index/unreadable)(?:/(d[0-9a-f]{24}))?)$"
)  # API 1.1 only, and only when the Core was given a consent service
H_NONCE_NAME = "x-atlas-nonce"
COMPUTE = "/v1/compute"  # API 1.1 only
RESEARCH = re.compile(r"^/v1/tasks/([A-Za-z0-9_-]{8,64})/research$")  # API 1.1 only
FOUND = re.compile(r"^/v1/tasks/([A-Za-z0-9_-]{8,64})/found$")  # API 1.1 only: what Atlas found for a task whose answer could not be written (UC-L08)
ENROL = "/v1/enrol"  # API 1.1 only
LIBRARY_SEARCH = "/v1/library/search"  # API 1.1 only, an enrolled client
CONNECTOR = re.compile(r"^/v1/connectors/([a-z_]{3,30})/(connect|check|disconnect)$")  # API 1.1 only, an enrolled OWNER client only
CONNECTORS = "/v1/connectors"
WEB_PATHS = frozenset(
    {"/v1/web/hosts", "/v1/web/hosts/remove", "/v1/web/read"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core has an isolated browser
RECORDS = re.compile(r"^/v1/records/([a-z]{3,16})$")  # API 1.1 only, an enrolled client: the owner's own or a device the owner paired
REVIEW = "/v1/review"  # API 1.1 only, an enrolled OWNER client only
CONVERSATIONS_SEARCH = "/v1/conversations/search"  # API 1.1 only, an enrolled OWNER client only: the owner's past questions
CONVERSATIONS_CHANGE = "/v1/conversations/change"  # API 1.1 only, an enrolled OWNER client only: pin, unpin, archive, unarchive or delete one
HEALTH_SUMMARY = "/v1/health/summary"  # API 1.1 only, an enrolled OWNER client, and only when the Core has a Health source
FINANCE_SUMMARY = "/v1/finance/summary"  # API 1.1 only, an enrolled OWNER client, and only when the Core has a Finance source
CHANGES, CHANGES_SEEN, CHANGES_PAGE = "/v1/changes", "/v1/changes/seen", "/v1/changes/page"  # owner-only API 1.1 routes
ATTENTION = "/v1/attention"  # API 1.1 only, an enrolled OWNER client, and only when the Core has the owner's edits store
STORAGE = "/v1/storage"  # API 1.1 only, an enrolled OWNER client, and only when the Core was given its storage report
UPDATE_PATHS = frozenset(
    {"/v1/app/updates", "/v1/app/updates/install", "/v1/app/updates/rollback"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core manages its own install
BACKUP_PATHS = frozenset(
    {"/v1/backup", "/v1/backup/settings", "/v1/backup/run", "/v1/backup/verify"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core was given a backup engine
BRIEFING_PATHS = frozenset({"/v1/briefing", "/v1/briefing/schedule"})  # API 1.1 only, an enrolled OWNER client only (UC-014, UC-029)
WATCHER_PATHS = frozenset({"/v1/watchers", "/v1/watchers/settings"})  # API 1.1 only, an enrolled OWNER client only (UC-038)
MEMORY_PATHS = frozenset(
    {"/v1/memory/remember", "/v1/memory/search", "/v1/memory/correct", "/v1/memory/expiry", "/v1/memory/delete", "/v1/memory/deletions"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core was given a memory store key
DEVICE_PAIR = "/v1/devices/pair"  # API 1.1 only, unsigned (the device is not enrolled yet), guarded by the single-use code
DEVICE_PATHS = frozenset({"/v1/devices", "/v1/devices/offer", "/v1/devices/revoke"})  # API 1.1 only, an enrolled OWNER client only
NOTIFICATION_PATHS = frozenset(
    {"/v1/notifications", "/v1/notifications/read", "/v1/notifications/dismiss", "/v1/notifications/preferences"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core keeps notifications
CAPABILITIES = "/v1/capabilities"  # API 1.1 only, an enrolled OWNER client only
OPS_PATHS = frozenset(
    {
        "/v1/actions",
        "/v1/actions/approve",
        "/v1/actions/undo",
        "/v1/actions/receipts",
        "/v1/sync",
        "/v1/actions/bulk/preview",
        "/v1/actions/bulk/execute",
        "/v1/actions/bulk/undo",
    }
)  # API 1.1 only, and only when the Core was given the owner's edits store


@dataclass(frozen=True)
class Request:
    method: str
    target: str
    headers: Mapping[str, str]
    body: bytes = b""


@dataclass
class Response:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    stream: Iterator[bytes] | None = None


def _json(status: int, value: Any) -> Response:
    return Response(status, {"content-type": JSON}, json.dumps(value).encode())


def _error(code: str, task_id: str | None = None) -> Response:
    return _json(status_of(code) if status_of(code) >= HTTP_ERROR else 409, user_error(code, task_id))


def framing_error() -> Response:
    """The reply for a request whose framing the transport refused before reading any body (the same fixed, user-safe error as any other bad request)."""
    return _error("invalid_request")


def _applied(request: Request, headers: dict[str, str]) -> str:
    """The contract version this request is handled under: 1.1 only when the client asked for exactly `1.1` and the Core serves it; `/v1/version` is never negotiated."""
    if headers.get(H_VERSION) == "1.1" and "1.1" in SUPPORTED_VERSIONS and urlsplit(request.target).path != "/v1/version":
        return "1.1"
    return "1.0"


class CoreApi:
    def __init__(  # noqa: PLR0913, PLR0917  (each part is a separate injected seam)
        self,
        service: TaskService,
        registry: ClientRegistry,
        log: SafeLog,
        clock: Callable[[], datetime] | None = None,
        check_responses: bool = False,
        consent: ConsentPort | None = None,
        bootstrap: BootstrapGate | None = None,
        mode: ModePort | None = None,
        ops: OpsPort | None = None,
        devices: DevicesPort | None = None,
        updates: UpdatesPort | None = None,
        connectors: ConnectorsPort | None = None,
        web: WebPort | None = None,
        storage: Callable[[], dict[str, Any]] | None = None,
        notifications: NotificationsPort | None = None,
        capabilities: Callable[[], dict[str, Any]] | None = None,
        changes: ChangesPort | None = None,
        backups: BackupsPort | None = None,
        briefing: BriefingPort | None = None,
        watchers: WatchersPort | None = None,
        memory: MemoryPort | None = None,
    ) -> None:
        self._updates, self._connectors, self._web, self._storage = updates, connectors, web, storage
        self._notifications, self._capabilities = notifications, capabilities
        self._changes, self._backups, self._memory = changes, backups, memory
        self._briefing, self._watchers = briefing, watchers
        self._service, self._registry, self._log, self._consent, self._bootstrap, self._mode, self._ops, self._devices = (
            service,
            registry,
            log,
            consent,
            bootstrap,
            mode,
            ops,
            devices,
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        self._closing = threading.Event()
        self._check = check_responses  # tests: every JSON response must match its contract type

    def handle(self, request: Request) -> Response:
        correlation, began = new_id(), time.perf_counter()
        headers = {k.lower(): v for k, v in request.headers.items()}
        version = _applied(request, headers)
        try:
            response = self._dispatch(request, headers, correlation, version)
        except CoreError as e:
            self._log.emit("client.rejected" if e.code in ("unauthenticated", "forbidden") else "api.request", "api", correlation, error_code=e.code)
            response = _error(e.code, e.task_id)
        except ContractError:
            response = _error("invalid_request")
        except Exception:  # noqa: BLE001  (the one place that must never leak: whatever happened, the owner sees a fixed message)
            self._log.emit("api.request", "api", correlation, error_code="internal_error")
            response = _error("internal_error")
        if version == "1.1":
            response.headers[H_VERSION] = version  # the version applied, on every response except /v1/version (CONTRACT_1_1.md, Echo)
        self._log.emit("api.request", "api", correlation, status=response.status, duration_ms=round((time.perf_counter() - began) * 1000, 3))
        return response

    def _extension_route(self, request: Request, path: str, client: str, version: str) -> Response | None:
        """The API 1.1 routes outside the task and consent families: compute, library, attention, the owner's actions and sync, device management and public research. None means the path is not one of them."""
        if version != "1.1":
            return None
        handlers: dict[str, Callable[[], Response]] = {
            COMPUTE: lambda: self._compute(request),
            LIBRARY_SEARCH: lambda: self._library(request, client),
            ATTENTION: lambda: self._attention(request, client),
            STORAGE: lambda: self._storage_status(request, client),
            FINANCE_SUMMARY: lambda: self._finance(request, client),
            HEALTH_SUMMARY: lambda: self._health(request, client),
            REVIEW: lambda: self._review(request, client),
            CONVERSATIONS_SEARCH: lambda: self._conversations(request, path, client),
            CONVERSATIONS_CHANGE: lambda: self._conversations(request, path, client),
            CONNECTORS: lambda: self._connector_list(request, client),
            CAPABILITIES: lambda: self._capability_list(request, client),
            CHANGES: lambda: self._changes_route(request, path, client),
            CHANGES_SEEN: lambda: self._changes_route(request, path, client),
            CHANGES_PAGE: lambda: self._changes_route(request, path, client),
        }
        handlers.update({p: lambda: self._notification_route(request, path, client) for p in NOTIFICATION_PATHS})
        handlers.update({p: lambda: self._ops_route(request, path, client) for p in OPS_PATHS})
        handlers.update({p: lambda: self._device_route(request, path, client) for p in DEVICE_PATHS})
        handlers.update({p: lambda: self._update_route(request, path, client) for p in UPDATE_PATHS})
        handlers.update({p: lambda: self._backup_route(request, path, client) for p in BACKUP_PATHS})
        handlers.update({p: lambda: self._briefing_route(request, path, client) for p in BRIEFING_PATHS})
        handlers.update({p: lambda: self._watcher_route(request, path, client) for p in WATCHER_PATHS})
        handlers.update({p: lambda: self._memory_route(request, path, client) for p in MEMORY_PATHS})
        handlers.update({p: lambda: self._web_route(request, path, client) for p in WEB_PATHS})
        handler = handlers.get(path)
        if handler is None:
            research, records = RESEARCH.match(path), RECORDS.match(path)
            connector, found = CONNECTOR.match(path), FOUND.match(path)
            if found is not None:
                return self._found(request, found.group(1), client)
            if connector is not None:
                return self._connector_move(request, connector.group(1), connector.group(2), client)
            if records is not None:
                return self._records(request, records.group(1), client)
            return None if research is None else self._research(request, research.group(1), client, version)
        return handler()

    def _dispatch(self, request: Request, headers: dict[str, str], correlation: str, version: str) -> Response:
        if len(request.body) > MAX_BODY_BYTES:
            raise CoreError("invalid_request")
        parts = urlsplit(request.target)
        if parts.path == ENROL and request.method == "POST" and version == "1.1":
            return self._enrol(request, headers, version)  # decides for itself whether a signature is required
        if parts.path == DEVICE_PAIR and request.method == "POST" and version == "1.1":
            return self._pair(request)
        client = self._registry.verify(request.method, request.target, headers, request.body, self._clock(), version)
        match = ROUTE.match(parts.path)
        extension = self._extension_route(request, parts.path, client, version)
        if extension is not None:
            return extension
        if match is None:
            owned = CONSENT.match(parts.path)
            if owned is None or version != "1.1" or self._consent is None:
                raise CoreError("not_found")
            return self._consent_route(request, owned, client, headers.get(H_NONCE_NAME, ""))
        if match.group(1):
            return self._version(request)
        wanted = headers.get(H_VERSION)
        if wanted is not None and wanted not in SUPPORTED_VERSIONS:
            raise CoreError("unsupported_version")
        return self._route(request, match, parse_qs(parts.query), correlation, version, client)

    def _consent_route(self, request: Request, match: re.Match[str], client: str, nonce: str) -> Response:
        """The consent and index-status routes (1.1). Reading the index status is for any enrolled client; the consent state and every change need an enrolled OWNER client.
        The signed request's nonce is the single-use id of a change, so replaying a request changes nothing (the identity layer already refuses it, the store refuses it again)."""
        port, method = self._consent, request.method
        if port is None:
            raise CoreError("not_found")
        if match.group(3):
            if method != "GET":
                raise CoreError("invalid_request")
            return self._reply(200, port.index_status(), "IndexStatus", "1.1")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if match.group(5):  # UC-L04/UC-L06: the owner can list failures or identify one file
            return self._unreadable_file_route(port, method, match.group(6))
        if match.group(4):
            return self._mode_route(request)
        request_id = f"n-{client}-{nonce}"[-64:] if nonce else ""
        if match.group(1) and method == "GET":
            return self._reply(200, port.state(), "ConsentState", "1.1")
        if match.group(1) and method == "POST":
            try:
                body = json.loads(request.body)
            except ValueError:
                raise CoreError("invalid_request") from None
            validate("ConsentRequest", body, "1.1")
            return self._reply(201, port.enable(list(body["sources"]), request_id), "ConsentState", "1.1")
        if match.group(2) and method == "DELETE":
            return self._reply(200, port.revoke(match.group(2), request_id), "ConsentState", "1.1")
        raise CoreError("invalid_request")

    def _unreadable_file_route(self, port: ConsentPort, method: str, file_id: str | None) -> Response:
        if method != "GET":
            raise CoreError("invalid_request")
        if file_id is not None:
            return self._reply(200, port.unreadable_file(file_id), "UnreadableFileIdentity", "1.1")
        return self._reply(200, port.unreadable_files(), "UnreadableFiles", "1.1")

    def _mode_route(self, request: Request) -> Response:
        """The owner's model mode: owner-only (checked by the caller). A change takes effect on the next model call and is lost on restart (back to `default`)."""
        if self._mode is None:
            raise CoreError("not_found")
        if request.method == "GET":
            return self._reply(200, {"mode": self._mode.get()}, "ModeState", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("ModeState", body, "1.1")
        self._mode.set(body["mode"])
        return self._reply(200, {"mode": self._mode.get()}, "ModeState", "1.1")

    def _version(self, request: Request) -> Response:
        if request.method != "GET":
            raise CoreError("invalid_request")
        return self._reply(200, {"api_version": API_VERSION, "supported": list(SUPPORTED_VERSIONS)}, "ApiVersion")

    def _task_access(self, client: str, task_id: str) -> None:
        """A task is reachable by the owner client, and by the device that created it; any other client is refused the same way whether the task exists or not, so nothing about it leaks."""
        if self._registry.is_owner(client):
            return
        if self._service.creator(task_id) != client:
            raise CoreError(
                "not_found"
            )  # the same answer whether the task exists or belongs to someone else; never `forbidden`, which a phone reads as its own revocation

    def _route(self, request: Request, match: re.Match[str], query: dict[str, list[str]], correlation: str, version: str, client: str) -> Response:
        method, task_id, action = request.method, match.group(3), match.group(4)
        if match.group(5) is not None:
            self._task_access(client, task_id or "")
            return self._passage(method, task_id or "", int(match.group(5)), version)
        if match.group(2):
            if method != "POST":
                raise CoreError("invalid_request")
            return self._create(request.body, version, client)
        if task_id is None:
            raise CoreError("not_found")
        self._task_access(client, task_id)
        service = self._service
        answer = service.answer_v11 if version == "1.1" else service.answer
        actions: dict[tuple[str | None, str], tuple[Callable[[str], dict[str, Any]], str]] = {
            (None, "GET"): (service.get, "TaskRecord"),
            ("cancel", "POST"): (service.cancel, "TaskRecord"),
            ("answer", "GET"): (answer, "AnswerEnvelope"),
            ("receipt", "GET"): (service.receipt, "ExecutionReceipt"),
        }
        if (action, method) in actions:
            handler, contract = actions[(action, method)]
            return self._reply(200, handler(task_id), contract, version)
        if action == "events" and method == "GET":
            return self._events(task_id, query, correlation, version, client)
        raise CoreError("invalid_request")

    def _enrol(self, request: Request, headers: dict[str, str], version: str) -> Response:
        """Enrol a client by its public key. While NO owner client is enrolled, an unsigned request (it still arrives over the owner-only socket, whose peer user was checked) may enrol
        the first owner client, exactly once. After that only a signed request from an enrolled owner client may enrol a client, and only as a member."""
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("EnrolRequest", body, version)
        try:
            key = Ed25519PublicKey.from_public_bytes(base64.b64decode(body["public_key"], validate=True))
        except ValueError:
            raise CoreError("invalid_request") from None
        if not self._registry.has_owner():
            if body["role"] != "owner":
                raise CoreError("invalid_request")
            if self._bootstrap is not None and not self._bootstrap.check(body.get("bootstrap_code")):
                raise CoreError("unauthenticated")  # a missing or wrong first-run code: nothing about why
            if not self._registry.enrol_first_owner(body["client_id"], key):
                raise CoreError("conflict")
            if self._bootstrap is not None:
                self._bootstrap.consume()
        else:
            caller = self._registry.verify(request.method, request.target, headers, request.body, self._clock(), version)
            if not self._registry.is_owner(caller):
                raise CoreError("forbidden")
            if body["role"] != "member":
                raise CoreError("invalid_request")
            if not self._registry.enrol(body["client_id"], key):
                raise CoreError("conflict")
        return self._reply(201, {"client_id": body["client_id"], "role": body["role"]}, "EnrolResponse", version)

    def _compute(self, request: Request) -> Response:
        if request.method != "POST":
            raise CoreError("invalid_request")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("ComputeRequest", body, "1.1")
        return self._reply(200, self._service.compute(body["kind"], body["args"]), "ComputeResult", "1.1")

    def _records(self, request: Request, domain: str, client: str) -> Response:
        if self._ops is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise CoreError("invalid_request")
        # the owner's own client, or a device the owner paired (it is authenticated and not revoked by now): the owner's own Calendar, Contacts, Notes and Travel only; Finance and Health are not in this store
        return self._reply(200, self._ops.records(domain), "RecordList", "1.1")

    def _finance(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._service.finance_summary(), "FinanceSummary", "1.1")

    def _health(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._service.health_summary(), "HealthSummary", "1.1")

    def _web_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's allowed hosts and reading one page in the isolated browser. Owner client only; the page comes back as untrusted data with its provenance."""
        if self._web is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/web/hosts":
            if request.method == "GET":
                return self._reply(200, self._web.hosts(), "WebHosts", "1.1")
            if request.method != "POST":
                raise CoreError("invalid_request")
            body = self._json_body(request)
            validate("WebHostRequest", body, "1.1")
            return self._reply(200, self._web.add(body["host"]), "WebHosts", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        body = self._json_body(request)
        if path == "/v1/web/hosts/remove":
            validate("WebHostRequest", body, "1.1")
            return self._reply(200, self._web.remove(body["host"]), "WebHosts", "1.1")
        validate("WebReadRequest", body, "1.1")
        return self._reply(200, self._web.read(body["url"]), "ResearchResult", "1.1")

    @staticmethod
    def _json_body(request: Request) -> dict[str, Any]:
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        if not isinstance(body, dict):
            raise CoreError("invalid_request")
        return body

    def _connector_list(self, request: Request, client: str) -> Response:
        if self._connectors is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._connectors.listing(), "ConnectorList", "1.1")

    def _connector_move(self, request: Request, connector_id: str, move: str, client: str) -> Response:
        """Connect (with the credentials the owner typed), check, or disconnect one connector. Owner client only; the credentials are never echoed, logged or returned."""
        if self._connectors is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if move == "connect":
            try:
                body = json.loads(request.body)
            except ValueError:
                raise CoreError("invalid_request") from None
            validate("ConnectRequest", body, "1.1")
            return self._reply(200, self._connectors.link(connector_id, body["fields"]), "ConnectorState", "1.1")
        done = self._connectors.check(connector_id) if move == "check" else self._connectors.unlink(connector_id)
        return self._reply(200, done, "ConnectorState", "1.1")

    def _capability_list(self, request: Request, client: str) -> Response:
        """What Atlas can do now, computed by the Core from its real parts (UC-032). Owner client only."""
        if self._capabilities is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._capabilities(), "CapabilityList", "1.1")

    def _notification_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's kept notifications: list them, mark one read, dismiss one, or turn a category on or off (UC-L25). Owner client only."""
        if self._notifications is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/notifications":
            if request.method != "GET":
                raise CoreError("invalid_request")
            return self._reply(200, self._notifications.listing(), "NotificationList", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        body = self._json_body(request)
        if path == "/v1/notifications/preferences":
            validate("NotificationPreference", body, "1.1")
            return self._reply(200, self._notifications.set_category(body["category"], body["on"]), "NotificationList", "1.1")
        validate("NotificationRequest", body, "1.1")
        port = self._notifications
        done = port.read(body["notification_id"]) if path == "/v1/notifications/read" else port.dismiss(body["notification_id"])
        return self._reply(200, done, "NotificationList", "1.1")

    def _changes_route(self, request: Request, path: str, client: str) -> Response:
        """UC-005: what changed since the owner last looked (GET), and moving the "last looked" marker to the summary just read (POST). Owner client only."""
        if self._changes is None:
            raise CoreError("not_found")
        if request.method != ("GET" if path == CHANGES else "POST"):
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == CHANGES:
            return self._reply(200, self._changes.summary(), "ChangeSummary", "1.1")
        body = self._json_body(request)
        if path == CHANGES_PAGE:
            validate("ChangePageRequest", body, "1.1")
            return self._reply(200, self._changes.page(body["cursor"]), "ChangePage", "1.1")
        validate("ChangeSeenRequest", body, "1.1")
        return self._reply(200, self._changes.seen(body["through_seq"], body["sources_digest"], body.get("seen_receipt")), "ChangeSummary", "1.1")

    def _review(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._service.review(None if self._ops is None else self._ops.attention), "ReviewResult", "1.1")

    def _conversations(self, request: Request, path: str, client: str) -> Response:
        """The owner's conversation history: search (or list, with an empty query) and change one entry. An enrolled OWNER client only, refused before the store is read; the
        question text in a search is never logged or echoed in an error."""
        if request.method != "POST":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        body = self._json_body(request)
        if path == CONVERSATIONS_SEARCH:
            validate("ConversationSearch", body, "1.1")
            return self._reply(200, self._service.conversations(body["query"], body["view"]), "ConversationList", "1.1")
        validate("ConversationChange", body, "1.1")
        return self._reply(200, self._service.change_conversation(body["task_id"], body["change"]), "ConversationChanged", "1.1")

    def _attention(self, request: Request, client: str) -> Response:
        if self._ops is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._ops.attention(), "AttentionList", "1.1")

    def _storage_status(self, request: Request, client: str) -> Response:
        """What Atlas holds by category, the free space, the pressure level and what Atlas does about it (UC-044, UC-L24). Owner client only."""
        if self._storage is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._storage(), "StorageStatus", "1.1")

    def _library(self, request: Request, client: str) -> Response:
        if request.method != "POST":
            raise CoreError("invalid_request")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("LibrarySearchRequest", body, "1.1")
        if not self._registry.is_owner(client) and not self._service.device_may_ask(body["scope"]):
            raise CoreError("source_denied")  # the same device ceiling a question has, before the policy, the index or any source is touched
        return self._reply(200, self._service.library_search(body["query"], body["scope"]), "LibraryResult", "1.1")

    def _found(self, request: Request, task_id: str, client: str) -> Response:
        if request.method != "GET":
            raise CoreError("invalid_request")
        self._task_access(client, task_id)  # the owner, or the device that asked it; anyone else is told it does not exist
        return self._reply(200, self._service.search_only(task_id), "SearchOnlyResult", "1.1")

    def _pair(self, request: Request) -> Response:
        if self._devices is None:
            raise CoreError("not_found")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("PairRequest", body, "1.1")
        return self._reply(200, self._devices.pair(body), "PairResult", "1.1")

    def _device_route(self, request: Request, path: str, client: str) -> Response:
        if self._devices is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/devices":
            if request.method != "GET":
                raise CoreError("invalid_request")
            return self._reply(200, self._devices.listing(), "DeviceList", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        if path == "/v1/devices/offer":
            return self._reply(200, self._devices.offer(client), "DeviceOffer", "1.1")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("RevokeRequest", body, "1.1")
        return self._reply(200, self._devices.revoke(client, body["device_id"]), "RevokeResult", "1.1")

    def _update_route(self, request: Request, path: str, client: str) -> Response:
        """Updates: the installed version, a signed release installed from a folder the owner chose, and rollback. An enrolled OWNER client only; a refusal is its code and nothing else."""
        if self._updates is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/app/updates":
            if request.method != "GET":
                raise CoreError("invalid_request")
            return self._reply(200, self._updates.status(), "UpdateStatus", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        try:
            if path == "/v1/app/updates/rollback":
                return self._reply(200, self._updates.rollback(), "UpdateResult", "1.1")
            try:
                body = json.loads(request.body)
            except ValueError:
                raise CoreError("invalid_request") from None
            validate("UpdateInstallRequest", body, "1.1")
            return self._reply(200, self._updates.install_from(Path(body["folder"])), "UpdateResult", "1.1")
        except UpdateError as e:  # a refused update is an answer with its reason, not a server error: nothing changed
            return self._reply(200, {"installed": None, "restart_needed": False, "refused": e.code}, "UpdateResult", "1.1")

    def _backup_route(self, request: Request, path: str, client: str) -> Response:
        """Backups: their status, the owner's destination, schedule and retention, and a backup or verification now. An enrolled OWNER client only; every answer is the status (a refused
        destination carries its code and changes nothing)."""
        if self._backups is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/backup":
            if request.method != "GET":
                raise CoreError("invalid_request")
            return self._reply(200, self._backups.status(), "BackupStatus", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        if path == "/v1/backup/settings":
            try:
                body = json.loads(request.body)
            except ValueError:
                raise CoreError("invalid_request") from None
            validate("BackupSettingsRequest", body, "1.1")
            return self._reply(200, self._backups.configure(body), "BackupStatus", "1.1")
        run = self._backups.backup_now if path == "/v1/backup/run" else self._backups.verify_now
        return self._reply(200, run(), "BackupStatus", "1.1")

    def _briefing_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's briefing (UC-014, UC-029): the latest one with its schedule (GET), or a new schedule (POST; null turns it off). Owner client only."""
        if self._briefing is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/briefing":
            if request.method != "GET":
                raise CoreError("invalid_request")
            return self._reply(200, self._briefing.view(), "Briefing", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("BriefingScheduleRequest", body, "1.1")
        return self._reply(200, self._briefing.set_schedule(body), "Briefing", "1.1")

    def _watcher_route(self, request: Request, path: str, client: str) -> Response:
        """The source watchers (UC-038): each one's state, cadence, budget and changes seen (GET), or pausing, resuming and setting one (POST). Owner client only."""
        if self._watchers is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/watchers":
            if request.method != "GET":
                raise CoreError("invalid_request")
            return self._reply(200, self._watchers.listing(), "WatcherList", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("WatcherSettings", body, "1.1")
        return self._reply(200, self._watchers.configure(body), "WatcherList", "1.1")

    def _memory_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's governed memory (UC-006, UC-028, UC-L20): remember, search, correct, set expiry, delete and the deletion audit. An enrolled OWNER client only, refused
        before the body or the store is read (a paired member device is never told what Atlas remembers). Memory text is never logged or echoed in an error."""
        memory = self._memory
        if memory is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/memory/deletions":
            if request.method != "GET":
                raise CoreError("invalid_request")
            return self._reply(200, memory.deletions(), "MemoryDeletionList", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        body = self._json_body(request)
        if path == "/v1/memory/search":
            validate("MemorySearchRequest", body, "1.1")
            return self._reply(200, memory.search(body["query"], body.get("source_id")), "MemoryList", "1.1")
        if path == "/v1/memory/delete":
            validate("MemoryDeleteRequest", body, "1.1")
            return self._reply(200, memory.delete(body["memory_ids"]), "MemoryDeletionResult", "1.1")
        if path == "/v1/memory/remember":
            validate("MemoryRememberRequest", body, "1.1")
            made = memory.remember(body["text"], confidence=body.get("confidence", "confirmed"), source=body.get("source"), expires_at=body.get("expires_at"))
            return self._reply(201, made, "MemoryRecord", "1.1")
        if path == "/v1/memory/correct":
            validate("MemoryCorrectRequest", body, "1.1")
            return self._reply(200, memory.correct(body["memory_id"], body["expected_version"], body["text"]), "MemoryRecord", "1.1")
        validate("MemoryExpiryRequest", body, "1.1")
        return self._reply(200, memory.set_expiry(body["memory_id"], body["expected_version"], body["expires_at"]), "MemoryRecord", "1.1")

    def _ops_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's actions (propose, approve, undo, receipts: an enrolled OWNER client only; the origin is always the owner's own request) and a device's sync (any enrolled client; the device is the authenticated client)."""
        if self._ops is None:
            raise CoreError("not_found")
        if path == "/v1/actions/receipts":  # what was done and what can be undone, rebuilt from durable state after a restart
            if request.method != "GET":
                raise CoreError("invalid_request")
            if not self._registry.is_owner(client):
                raise CoreError("forbidden")
            return self._reply(200, self._ops.receipts(), "ActionReceiptList", "1.1")
        if request.method != "POST":
            raise CoreError("invalid_request")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        if path == "/v1/sync":
            validate("SyncRequest", body, "1.1")
            return self._reply(200, self._ops.sync(client, body["ops"]), "SyncResult", "1.1")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/actions":
            validate("ActionRequest", body, "1.1")
            return self._reply(200, self._ops.act(body["action"], body["payload"], body["idempotency_key"], body.get("approval_id")), "ActionOutcome", "1.1")
        if path == "/v1/actions/approve":
            validate("ApprovalRequest", body, "1.1")
            return self._reply(200, self._ops.approve(body["approval_id"]), "ApprovalResult", "1.1")
        if path.startswith("/v1/actions/bulk/"):
            return self._bulk_route(path, body)
        validate("UndoRequest", body, "1.1")
        return self._reply(200, self._ops.undo(body["action_id"]), "ActionOutcome", "1.1")

    def _bulk_route(self, path: str, body: Any) -> Response:
        """UC-035 (an enrolled OWNER client, checked by the caller): preview, then run exactly the previewed set, then undo the whole run."""
        assert self._ops is not None
        if path == "/v1/actions/bulk/preview":
            validate("BulkPreviewRequest", body, "1.1")
            return self._reply(200, self._ops.bulk_preview(body), "BulkPreview", "1.1")
        if path == "/v1/actions/bulk/execute":
            validate("BulkExecuteRequest", body, "1.1")
            return self._reply(200, self._ops.bulk_execute(body["preview_id"], body["set_digest"], body["count"]), "BulkResult", "1.1")
        validate("BulkUndoRequest", body, "1.1")
        return self._reply(200, self._ops.bulk_undo(body["bulk_id"]), "BulkUndoResult", "1.1")

    def _research(self, request: Request, task_id: str, client: str, version: str) -> Response:
        """`POST /v1/tasks/{id}/research`: API 1.1 only, an enrolled OWNER client only. Off unless the Core's live-network gate is on (then `forbidden`)."""
        if version != "1.1":
            raise CoreError("not_found")
        if request.method != "POST":
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("ResearchRequest", body, "1.1")
        if body["task_id"] != task_id:
            raise CoreError("invalid_request")
        return self._reply(200, self._service.research(task_id, body["query"]), "ResearchResult", "1.1")

    def _passage(self, method: str, task_id: str, index: int, version: str) -> Response:
        """`/citations/{index}`: API 1.1 only."""
        if version != "1.1":
            raise CoreError("not_found")
        if method != "GET":
            raise CoreError("invalid_request")
        return self._reply(200, self._service.passage(task_id, index), "PassageText", version)

    def _create(self, body: bytes, version: str, client: str) -> Response:
        try:
            request = json.loads(body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("TaskRequest", request, version)
        if not self._registry.is_owner(client) and not self._service.device_may_ask(request["source_scope"]):
            raise CoreError("source_denied")  # before the policy, the index or any source is touched
        record, created = self._service.submit(request, client)
        return self._reply(201 if created else 200, record, "TaskRecord", version)

    def _reply(self, status: int, value: dict[str, Any], contract: str, version: str = "1.0") -> Response:
        if self._check:
            validate(contract, value, version)
        return _json(status, value)

    def _events(self, task_id: str, query: dict[str, list[str]], correlation: str, version: str, client: str) -> Response:
        try:
            after = int(query.get("after", ["0"])[0])
        except ValueError:
            raise CoreError("invalid_request") from None
        self._service.get(task_id)  # 404 before the stream opens
        self._log.emit("stream.opened", "stream", correlation, count=after)
        return Response(200, {"content-type": SSE, "cache-control": "no-store"}, stream=self._follow(task_id, after, version, client))

    def begin_shutdown(self) -> None:
        """The Core is closing: every open stream ends at its next step (the client resumes with ?after=) so that no handler is reading a store that is about to close."""
        self._closing.set()

    def _follow(self, task_id: str, after: int, version: str, client: str | None = None) -> Iterator[bytes]:
        """Follow a task's events. Before each event leaves, the stream is still wanted (the Core is not closing; a paired device is still active and still within the device source ceiling) and the event is
        checked once more against the grants as they are now, so a revocation or a withdrawal during an open stream stops delivery at the very next event."""
        deadline = time.monotonic() + FOLLOW_SECONDS
        while not self._closing.is_set():
            if not self._still_entitled(task_id, client):
                return  # on every poll, even when there is nothing to send: an idle stream of a revoked device does not linger until its deadline
            for queued in self._service.events_after(task_id, after, version):
                event = self._service.guard_delivery(task_id, queued)  # re-reads source material
                if self._closing.is_set() or not self._still_entitled(task_id, client):
                    return  # and once more as close to handing the event over as this layer can, after the reads above
                after = event["seq"]
                yield f"id: {after}\ndata: {json.dumps(event)}\n\n".encode()
            if self._service.get(task_id)["state"] in TERMINAL and not self._service.events_after(task_id, after, version):
                return
            if time.monotonic() > deadline:
                return
            time.sleep(FOLLOW_POLL)

    def _still_entitled(self, task_id: str, client: str | None) -> bool:
        """Whether the client that opened the stream may still receive it: unchanged for an owner; for a paired device, only while it is active and the task's sources are still within the device ceiling."""
        if client is None or self._registry.is_owner(client):
            return True
        return self._registry.is_active(client) and self._service.device_may_ask(self._service.get(task_id)["source_scope"])
