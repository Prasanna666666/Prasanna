"""The Core API, independent of any transport: a request in, a response out.

Order of every request: identity (signed, fresh, single-use, not revoked), version negotiation, routing, contract validation, the service. Errors are always a
UserSafeError from the fixed taxonomy; the text of an exception, a question or a source never reaches a response or a log.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol, TypedDict, Unpack, runtime_checkable
from urllib.parse import SplitResult, parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import API_VERSION, SUPPORTED_VERSIONS
from .contracts import INVENTORY_OWNER_FIELDS, TRAVEL_OWNER_FIELDS, ContractError, validate
from .errors import CoreError, UpdateError, status_of, user_error
from .events import SafeLog, new_id
from .identity import H_VERSION, BootstrapGate, ClientRegistry, VerifiedClient
from .mail_safety import MailHeld
from .read_audit import count_of
from .reply_proof import PUBLIC_KEY, SIGNATURE, canonical_reply, request_binding
from .service import (
    AGENT_PREFIX,
    GROUPS_KEY,
    HEALTH_DOMAIN,
    MONEY_DOMAIN,
    TERMINAL,
    BackupsPort,
    BriefingPort,
    ChangesPort,
    ConnectorsPort,
    ConsentPort,
    DevicesPort,
    DirectMailPort,
    GoalPort,
    HeatingSchedulePort,
    HouseholdPort,
    InvoiceMonitorPort,
    LocationPort,
    MemoryPort,
    ModelChoicePort,
    ModePort,
    NotificationsPort,
    OccasionPort,
    OpsPort,
    ProposalPort,
    SelectedAttachmentPort,
    TaskService,
    UpdatesPort,
    WatchersPort,
    WebPort,
    WorkspacePort,
    XTimelinePort,
    format_passage_location,
    load_rules,
    task_outcome_record,
    too_vague,
)

log = logging.getLogger("atlas_core.api")  # counts and error class names only, never document or mail text

JSON = "application/json"
SSE = "text/event-stream"
MAX_MEMORY_LOCATION = 120
MAX_BODY_BYTES = 64 * 1024
MAX_PICKED_TEXT_BODY = 80_000
CHAT_PLAN, MAX_CHAT_PLAN_BODY = "/v1/chat/plan", 20_000  # CHAT-01: owner only, API 1.1; plans lookups, reads nothing


MAX_RESTRICTED_DOMAIN_BODY = 80_000
RESTRICTED_DOMAIN_ASK = "/v1/domain/ask"  # G-021 / PRD-O02: one owner-authorised Finance or Health question, answered under that domain's live grant
MAX_OFFLINE_SAMPLE_BODY = 64
FOLLOW_SECONDS = 30.0  # a stream of an unfinished task is followed this long, then ends (the client resumes with ?after=)
FOLLOW_POLL = 0.05
HTTP_ERROR = 400  # a code whose status is below this is a task outcome, reported on the stream; as a direct reply it is a conflict
ROUTE = re.compile(r"^/v1/(?:(version)|(tasks)|tasks/([A-Za-z0-9_-]{8,64})(?:/(cancel|answer|receipt|events)|/citations/([0-9]{1,4}))?)$")
CONSENT = re.compile(
    r"^/v1/(?:(consent)|consent/([A-Za-z0-9_-]{8,64})|(index/(?:status|run))|(mode)|(index/unreadable)(?:/(d[0-9a-f]{24}))?|(fetch)|(model-choice))$"
)  # API 1.1 only, and only when the Core was given a consent service
H_NONCE_NAME = "x-atlas-nonce"
H_REQUEST_ID = "x-atlas-request-id"  # a client's correlation id: echoed back and logged, never trusted for anything else
REPLY_REQUEST_ID = "X-Atlas-Request-Id"
REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
HEALTH = "/v1/health"  # API 1.1 only, unauthenticated liveness: {"ok": true} and nothing else
NEWS_FILE = "/v1/interests/news-file"
NEWS_PREPARE = "/v1/interests/news-brief"
NEWS_BRIEFING = "/v1/interests/news"
WELLNESS_PLAN = "/v1/health/wellness-plan"
HOUSEHOLD = {
    "/v1/household/week": ("week", "WeekPlan"),
    "/v1/household/projects": ("projects", "HouseholdProjects"),
    "/v1/home/energy-rooms": ("energy_rooms", "EnergyRooms"),
}  # UC-052, UC-065, UC-066
MEDICATION_LOG = "/v1/health/medication-log"
MEDICATION_REMOVE = "/v1/health/medication-log/remove"
HEALTH_IMPORT = "/v1/health/import-csv"
HEALTH_EXPORT = "/v1/health/import/apple-export"
HEALTHKIT_IMPORT = "/v1/health/import/healthkit"  # HLT-03: a signed owner Apple client sends a batch of HealthKit samples (API 1.1 additive)
HEALTH_ENTRY = "/v1/health/readings"  # API 1.1, owner-entered measurements only
HEALTH_ERASE_READING = "/v1/health/readings/erase"  # GDPR Art. 17: permanent erasure of one owner Health reading (category 3: approval of the exact id)
# GDPR Art. 15 and 20, API 1.1, owner only: one sealed file of every Health and Finance record (read-audited, no approval)
RECORDS_EXPORT = "/v1/records/export"
FINANCE_ERASE_ENTRY = "/v1/finance/entry/erase"  # GDPR Art. 17: permanent erasure of one owner Finance record (category 3: approval of the exact id)
DIAGNOSTICS = "/v1/diagnostics"  # API 1.1, owner-only content-free readiness checks
SOURCES = "/v1/sources"  # API 1.1, owner or enrolled paired phone, GET: one plain row per source the owner can connect (grant and connector state)
WEATHER = "/v1/weather"  # API 1.1, owner-only, read-only: not_configured until an owner provider and location are set; never invented weather
TRIP_PACKING_IMPORT = "/v1/travel/packing-import/preview"
TRAVEL_RESEARCH = "/v1/travel/research"
TRIP_COMPARE = "/v1/travel/compare"  # API 1.1, owner-supplied values only
WALL_TIME = "/v1/calendar/resolve-local-time"  # API 1.1, owner-only preview; never books anything
COMPUTE = "/v1/compute"  # API 1.1 only
RESEARCH = re.compile(r"^/v1/tasks/([A-Za-z0-9_-]{8,64})/research$")  # API 1.1 only
PAGE = re.compile(r"^/v1/pages/(today|money|health|photos|energy|travel|documents)$")  # PAGE-01: API 1.1 only, GET; one page per screen
FOUND = re.compile(r"^/v1/tasks/([A-Za-z0-9_-]{8,64})/found$")  # API 1.1 only: what Atlas found for a task whose answer could not be written (UC-L08)
AGENT_RUN_PAUSE = re.compile(
    r"^/v1/agent-runs/([A-Za-z0-9_-]{8,64})/(pause|resume|reply)$"
)  # API 1.1 only: the owner pauses, resumes or answers one agent run (UC-030, UC-004)
ENROL = "/v1/enrol"  # API 1.1 only
LIBRARY_SEARCH = "/v1/library/search"  # API 1.1 only, an enrolled client
DIRECT_MAIL = re.compile(r"^/v1/provider-mail/(gmail|outlook)/(status|begin|disconnect|search|preview|ask|compare|ask-with-domain|attachments)$")
CONNECTOR = re.compile(r"^/v1/connectors/([a-z_]{3,30})/(connect|check|disconnect)$")  # API 1.1 only, an enrolled OWNER client only
ADAPTERS = "/v1/connectors/adapters"  # CON-01: API 1.1 only, an enrolled OWNER client only: the MCP adapter list (GET) and declaration (POST)
ADAPTER_STEP = re.compile(r"^/v1/connectors/adapters/([a-z0-9][a-z0-9-]{2,39})/(verify|approve|install)$")  # CON-01: owner only, POST
HOME_ENERGY = "/v1/home/energy"
WORK = re.compile(r"^/v1/tasks/([A-Za-z0-9_-]{8,64})/work$")  # API 1.1, owner only: what a question has done so far, step by step
SPECIALISTS = "/v1/ask/specialists"
SPECIALIST_RECEIPT = re.compile(r"^/v1/tasks/([A-Za-z0-9_-]{8,64})/specialists$")
GOAL_PREVIEW = "/v1/goals/preview"
_MAX_GOAL_PREVIEW_BYTES = 80_000
CALENDAR_PLAN = "/v1/calendar/windows/preview"
REVEAL_FILE = "/v1/evidence/reveal-file"
RECORD_DOCUMENT = "/v1/record-document"  # UC-057, API 1.1, owner only: the stored original of a Finance transaction or trip
ATTENTION_SOURCE = "/v1/evidence/attention-source"  # API 1.1, owner only: the original behind one listed invoice, by source id and version
HOME_SCHEDULE = "/v1/home/heating-schedule"
HOME_SCHEDULE_STOP = "/v1/home/heating-schedule/stop"
HOME_DEVICES = "/v1/home/devices"
WORK_PROJECTS = "/v1/work/projects"
GITHUB_ISSUES = "/v1/work/github-issues"
SPACES = frozenset({"/v1/spaces/items", "/v1/spaces/open", "/v1/spaces/record", "/v1/spaces/remove"})
MAIL_ATTACHMENT_ACCESS = "/v1/mail/attachments/access"
ATTACHMENT_REVIEW = {
    "/v1/mail/attachments/review": ("begin", "AttachmentReviewRequest", "AttachmentReviewChoices"),
    "/v1/mail/attachments/preview": ("inspect", "AttachmentPreviewRequest", "AttachmentReviewPreview"),
    "/v1/mail/attachments/close": ("close", "AttachmentCloseRequest", "AttachmentReviewClosed"),
    "/v1/mail/attachments/scan-input": ("scan", "AttachmentScanRequest", "AttachmentScanInput"),
    "/v1/mail/attachments/search-preview": ("search", "AttachmentSearchRequest", "AttachmentSearchResult"),
    "/v1/mail/attachments/mailbox-search/begin": ("mailbox_begin", "MailboxAttachmentSearchBegin", "MailboxAttachmentSearchScope"),
    "/v1/mail/attachments/mailbox-search/page": ("mailbox_page", "MailboxAttachmentSearchPage", "MailboxAttachmentSearchResults"),
    "/v1/mail/attachments/mailbox-search/preview": ("mailbox_inspect", "MailboxAttachmentSearchPreview", "AttachmentReviewPreview"),
    "/v1/mail/attachments/mailbox-search/scan-input": ("mailbox_scan", "MailboxAttachmentScan", "AttachmentScanInput"),
    "/v1/mail/attachments/mailbox-search/ask": ("mailbox_ask", "MailboxAttachmentQuestion", "MailboxAttachmentAnswer"),
    "/v1/mail/attachments/mailbox-search/close": ("mailbox_close", "AttachmentCloseRequest", "AttachmentReviewClosed"),
}
CONNECTORS = "/v1/connectors"
CONNECTION_CUSTODY = {"/v1/connectors/protect": "protect", "/v1/connectors/inspect-protected": "inspect", "/v1/connectors/reconnect-protected": "reconnect"}
WEB_PATHS = frozenset(
    {"/v1/web/hosts", "/v1/web/hosts/remove", "/v1/web/read", "/v1/web/feed", "/v1/web/wikipedia/search", "/v1/web/wikipedia/stop"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core has an isolated browser
RECORDS = re.compile(r"^/v1/records/([a-z]{3,16})$")  # API 1.1 only, an enrolled client: the owner's own or a device the owner paired
REVIEW = "/v1/review"  # API 1.1 only, an enrolled OWNER client only
CONVERSATIONS_SEARCH = "/v1/conversations/search"  # API 1.1 only, an enrolled OWNER client only: the owner's past questions
CONVERSATIONS_CHANGE = "/v1/conversations/change"  # API 1.1 only, an enrolled OWNER client only: pin, unpin, archive, unarchive or delete one
INGREDIENT_CHECK = "/v1/health/ingredient-check"  # API 1.1, owner-input-only, no persistence
HEALTH_SUMMARY = "/v1/health/summary"  # API 1.1 only, an enrolled OWNER client, and only when the Core has a Health source
HEALTH_GOALS = "/v1/health/goals"  # API 1.1, owner only: nutrition and fitness goals with progress (SCR-03)
HEALTH_HISTORY = "/v1/health/history"  # API 1.1, owner only: one measure\'s dated readings, page by page (UC-018)
HEALTH_ORIGINAL = "/v1/health/original"  # API 1.1, owner only: one imported reading's original, only while its source still matches (UC-018)
PORTFOLIO_SAVED = "/v1/finance/portfolio/saved"
PORTFOLIO_CLEAR = "/v1/finance/portfolio/saved/clear"
PORTFOLIO_PREVIEW = "/v1/finance/portfolio/preview"  # API 1.1, owner-input-only, no persistence
FINANCE_ENTRY = "/v1/finance/entry"
FINANCE_REMOVE_ENTRY = "/v1/finance/entry/remove"
BANK_STATEMENT_IMPORT = "/v1/finance/bank-statement"  # API 1.1, owner-chosen CSV or OFX statement (FIN-03)
FINANCE_BILL_PAYMENT = "/v1/finance/bill-payment"
FINANCE_MONTH_EVIDENCE = "/v1/finance/month-evidence"
FINANCE_ARCHIVE = "/v1/finance/archive"
FINANCE_REVIEW = "/v1/finance/review"  # UC-017: exceptions, dates and currencies, and a scenario over the owner's assumptions; reads only
FINANCE_REVIEW_SOURCE = "/v1/finance/review/source"  # UC-017 selected exact original paper lines only
TRAVEL_EVIDENCE = "/v1/travel/evidence"  # SCR-05: the owner's travel quotes and booking documents, exact figures; reads only
FINANCE_REVIEW_DECIDE = "/v1/finance/review/decide"  # UC-017: one owner decision about one exception
FINANCE_SUMMARY = "/v1/finance/summary"  # API 1.1 only, an enrolled OWNER client, and only when the Core has a Finance source
CHANGES, CHANGES_SEEN, CHANGES_PAGE = "/v1/changes", "/v1/changes/seen", "/v1/changes/page"  # owner-only API 1.1 routes
ATTENTION = "/v1/attention"  # API 1.1 only, an enrolled OWNER client, and only when the Core has the owner's edits store
PAPERWORK_ZONE_MAX = 80
ATTENTION_ITEMS = 50  # the contract's bound on one AttentionList
PHOTO_TIMELINE = "/v1/photos/timeline"
INDEX_REBUILD = "/v1/storage/rebuild-index"
STORAGE = "/v1/storage"  # API 1.1 only, an enrolled OWNER client, and only when the Core was given its storage report
DESKTOP_SESSION = "/v1/desktop/session"  # DSK-01: API 1.1 only, an enrolled OWNER client only, and only when the Core has the desktop port
DESKTOP_WINDOWS = "/v1/desktop/windows"  # DSK-01: API 1.1 only, an enrolled OWNER client only; open window titles on request, nothing kept
UPDATE_PATHS = frozenset(
    {"/v1/app/updates", "/v1/app/updates/install", "/v1/app/updates/rollback", "/v1/app/updates/locate"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core manages its own install
BACKUP_PATHS = frozenset(
    {"/v1/backup", "/v1/backup/settings", "/v1/backup/run", "/v1/backup/verify"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core was given a backup engine
BRIEFING_PATHS = frozenset(
    {"/v1/briefing", "/v1/briefing/schedule", "/v1/briefing/priority-mail"}
)  # API 1.1 only, an enrolled OWNER client only (UC-014, UC-029)
PLACE_PATHS = frozenset({"/v1/location-triggers", "/v1/location-triggers/settings", "/v1/location-triggers/fix"})  # UC-037, OWNER only
WATCHER_PATHS = frozenset({"/v1/watchers", "/v1/watchers/settings"})  # API 1.1 only, an enrolled OWNER client only (UC-038)
OCCASIONS = "/v1/occasions"
OCCASION_DATE = "/v1/occasions/date"
OCCASION_PREFERENCE = "/v1/occasions/preference"
OCCASION_DONE = "/v1/occasions/done"
OCCASION_DRAFT = "/v1/occasions/draft"
OCCASION_DRAFTS = "/v1/occasions/drafts"
OCCASION_DISCARD = "/v1/occasions/draft/discard"
OCCASION_RESCHEDULE = "/v1/occasions/reschedule"
OCCASION_DRAFT_OPEN = "/v1/occasions/draft/open"
OCCASION_HELD_DISCARD = "/v1/occasions/held/discard"
OCCASION_HELD_REPAIR = "/v1/occasions/held/repair"  # R14: repairs a held record in place (UC-024), owner only
OCCASION_DRAFT_EDIT = "/v1/occasions/draft/edit"
OCCASION_PREFERENCES = "/v1/occasions/preferences"
OCCASION_PATHS = frozenset(
    {
        OCCASIONS,
        OCCASION_DATE,
        OCCASION_PREFERENCE,
        OCCASION_DONE,
        OCCASION_DRAFT,
        OCCASION_DRAFTS,
        OCCASION_DISCARD,
        OCCASION_RESCHEDULE,
        OCCASION_DRAFT_OPEN,
        OCCASION_HELD_DISCARD,
        OCCASION_HELD_REPAIR,
        OCCASION_DRAFT_EDIT,
        OCCASION_PREFERENCES,
    }
)  # UC-024: owner only, API 1.1, needs the memory store
MEMORY_PATHS = frozenset(
    {"/v1/memory/remember", "/v1/memory/search", "/v1/memory/correct", "/v1/memory/expiry", "/v1/memory/delete", "/v1/memory/deletions"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core was given a memory store key
PRACTICE = "/v1/practice"  # UC-064, local owner only; ephemeral
TASK_PLAN = "/v1/task-plan"  # UC-061 / UC-062, local owner only; plans, never reads or acts
GOALS, GOAL_SAVE, GOAL_CHANGE = "/v1/goals", "/v1/goals/save", "/v1/goals/change"  # UC-051: owner only, API 1.1, needs the memory store
MEMORY_PROPOSE, MEMORY_PROPOSAL_DECIDE = "/v1/memory/propose", "/v1/memory/propose/decide"  # PRD-P05: owner only; nothing is saved until the owner accepts
LEARNING, LEARNING_FEEDBACK = "/v1/learning", "/v1/learning/feedback"  # Continuous Intelligence: owner-only, content-free feedback and aggregate report
LEARNING_RECOMMENDATION = "/v1/learning/recommendation"
PURCHASE_PREVIEW = "/v1/shopping/purchase-preview"
BOOKING_PREVIEW = "/v1/travel/booking-preview"
STATEMENT_RECONCILE = "/v1/finance/statement-reconcile"
UNREADABLE_RETRY = "/v1/index/unreadable/retry"
UNREADABLE_PAGE = "/v1/index/unreadable/page"
UNREADABLE_SCAN = "/v1/index/unreadable/scan-input"
INSIGHTS = "/v1/insights"  # INS-01: 3 to 5 short cards over the granted sources; owner or enrolled paired phone; GET only
LIBRARY_DOCUMENTS = "/v1/library/documents"  # NA-93: the owner's document names, no query; GET, owner only
MAIL_DRAFTS = "/v1/mail/drafts"  # owner-only: GET the saved drafts, POST to create or autosave one. Sending is the approved "mail.send" action
MAIL_DRAFT_OPEN = "/v1/mail/drafts/open"
MAIL_DRAFT_DISCARD = "/v1/mail/drafts/discard"
MAIL_LIST = "/v1/mail/list"  # owner-only POSTs: the Mail screen over the local Gmail copy
MAIL_OPEN = "/v1/mail/open"
MAIL_ATTACHMENT = "/v1/mail/attachment"
MAIL_DISMISS = "/v1/mail/dismiss"  # owner-only: a message the owner put aside or dealt with no longer waits
MAIL_USEFUL = "/v1/mail/useful"  # owner-only GET: Mail items to act on (kind, sender, date); no query, no subject or body
OCR_DRAFT_SEARCH = "/v1/library/scan-drafts"
OCR_DRAFT_REVIEW = "/v1/library/scan-drafts/review"
DOCUMENT_SCAN_BUDGET = "/v1/index/document-budget"
DOCUMENT_FOLDER = "/v1/index/documents-folder"
ACCESS_HISTORY = "/v1/consent/history"
ACCOUNT_REVIEW = "/v1/consent/account-review"
RESEARCH_SETTINGS = "/v1/settings/public-research"
PUBLIC_ONLY_SEARCH = "/v1/web/search"
HOST_PRESSURE = "/v1/app/host-pressure"
MEMORY_PRIVACY = "/v1/memory/privacy-preview"
MEMORY_SOURCE = "/v1/memory/source"
HANDOFF_SHARE = "/v1/handoffs/share"
HANDOFF_REVOKE = "/v1/handoffs/revoke"
HANDOFF_LIST = "/v1/handoffs"
HANDOFF_READ = "/v1/handoffs/read"
HANDOFF_CONTROL = "/v1/handoffs/control"  # UC-033: the chosen paired device, only for a task the owner shared with control
DEVICE_PAIR = "/v1/devices/pair"  # API 1.1 only, unsigned (the device is not enrolled yet), guarded by the single-use code
DEVICE_PATHS = frozenset({"/v1/devices", "/v1/devices/offer", "/v1/devices/revoke"})  # API 1.1 only, an enrolled OWNER client only
NOTIFICATION_PATHS = frozenset(
    {"/v1/notifications", "/v1/notifications/read", "/v1/notifications/dismiss", "/v1/notifications/preferences"}
)  # API 1.1 only, an enrolled OWNER client only, and only when the Core keeps notifications
CAPABILITIES = "/v1/capabilities"  # API 1.1 only, an enrolled OWNER client only
TRAVEL_WORKFLOW_PREVIEW = "/v1/actions/workflow/travel/preview"
TRAVEL_WORKFLOW_APPLY = "/v1/actions/workflow/travel/apply"
PLAN_PREVIEW = "/v1/actions/plan/preview"  # UC-030: planned steps and effects, nothing runs
PLAN_RUN = "/v1/actions/plan/run"  # UC-030: exactly the previewed steps, through the Action Gateway
APPROVAL_HISTORY = "/v1/actions/decisions"
PENDING_APPROVALS = "/v1/actions/pending"
REVIEW_PENDING_APPROVAL = "/v1/actions/pending/review"
RECEIPT_PAGE = "/v1/actions/receipts/page"
OPS_PATHS = frozenset(
    {
        "/v1/actions",
        "/v1/actions/approve",
        "/v1/actions/workflow/preparation",
        "/v1/actions/workflow/preparation/stop",
        "/v1/actions/undo",
        "/v1/actions/receipts",
        "/v1/sync",
        "/v1/actions/bulk/preview",
        "/v1/actions/bulk/execute",
        "/v1/actions/bulk/status",
        "/v1/actions/bulk/undo",
    }
)  # API 1.1 only, and only when the Core was given the owner's edits store


def _without_approval(body: dict[str, Any]) -> dict[str, Any]:
    """The occasion request schemas hold the memory id only; an approval_id is the gate's, so it is not validated as part of the request."""
    return {key: value for key, value in body.items() if key != "approval_id"}


@dataclass(frozen=True)
class Request:
    """One incoming API request: its method, target, headers and body."""

    method: str
    target: str
    headers: Mapping[str, str]
    body: bytes = b""


@dataclass
class Response:
    """One API response: its status code, headers and body."""

    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    stream: Iterator[bytes] | None = None
    delivery_guard: Callable[[], None] | None = field(default=None, repr=False, compare=False)
    delivery_error: Callable[[str], Response] | None = field(default=None, repr=False, compare=False)

    def for_delivery(self) -> Response:
        """One last access check at the transport, before sending headers or a body."""
        if self.delivery_guard is None:
            return self
        try:
            self.delivery_guard()
        except CoreError as denied:
            return self.delivery_error(denied.code) if self.delivery_error is not None else _error(denied.code)
        except Exception:  # noqa: BLE001 - a failed checked delivery may not expose stale bytes
            return self.delivery_error("internal_error") if self.delivery_error is not None else _error("internal_error")
        return self


def _json(status: int, value: Any) -> Response:
    return Response(status, {"content-type": JSON}, json.dumps(value).encode())


def _request_id(headers: dict[str, str]) -> str:
    """The client's X-Atlas-Request-Id when it is 1-64 characters of [A-Za-z0-9._-]; otherwise a new id. Anything else is ignored, never echoed."""
    sent = headers.get(H_REQUEST_ID) or ""
    return sent if REQUEST_ID.fullmatch(sent) else new_id()


def _with_request_id(response: Response, request_id: str) -> Response:
    response.headers[REPLY_REQUEST_ID] = request_id
    return response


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


def _method_error(request: Request) -> CoreError:
    """A route called with the wrong HTTP method: 405 method_not_allowed under API 1.1; 1.0 keeps its invalid_request (400). The version is negotiated the same way as in `handle`."""
    headers = {k.lower(): v for k, v in request.headers.items()}
    return CoreError("method_not_allowed" if _applied(request, headers) == "1.1" else "invalid_request")


_LIST_CURSOR = re.compile(r"[A-Za-z0-9._:-]{1,200}")


def _added_finance(receipt: dict[str, Any]) -> bool:
    """An owner finance entry that was new (201); a replay of one already saved, or a duplicate confirmation, is 200."""
    return receipt.get("status") == "saved"


def _added_statement(receipt: dict[str, Any]) -> bool:
    """A bank statement import that stored at least one new row (201); a replay that stored nothing is 200."""
    return receipt.get("added", 0) > 0


def _added_health(receipt: dict[str, Any]) -> bool:
    """A health reading or CSV import that stored something new (201); a replay that stored nothing is 200."""
    return receipt.get("status") == "saved" or receipt.get("imported", 0) > 0


def _list_cursor(request: Request) -> str | None:
    """The one `cursor` query parameter an owner list takes (API 1.1). It is opaque and only the server reads it: any other parameter, a repeated one, or a
    value outside the allowed form is an invalid request, never a guess."""
    query = parse_qs(urlsplit(request.target).query, keep_blank_values=True)
    if not query:
        return None
    values = query.get("cursor")
    if set(query) != {"cursor"} or values is None or len(values) != 1 or not _LIST_CURSOR.fullmatch(values[0]):
        raise CoreError("invalid_request")
    return values[0]


def _memory_search(memory: MemoryPort, body: dict[str, Any]) -> dict[str, Any]:
    current, exact = body.get("current_only", False), body.get("exact_topic", False)
    if body.get("settings_page"):
        if current or exact or body.get("context_preview") or "source_id" in body:
            raise CoreError("invalid_request")
        return memory.settings_page(body["query"], body.get("category"), body.get("cursor"))
    if "cursor" in body:
        raise CoreError("invalid_request")
    if body.get("context_preview"):
        if not current or exact or "source_id" in body or "category" in body:
            raise CoreError("invalid_request")
        return memory.context_preview(body["query"])
    return memory.search(body["query"], body.get("source_id"), current_only=current, exact_topic=exact, category=body.get("category"))


def _iso_date(text: str) -> date:
    """A calendar date in YYYY-MM-DD form; anything else is an invalid request, never a guessed date."""
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise CoreError("invalid_request") from None


@runtime_checkable
class HeldRepairPort(Protocol):
    """The occasion port method behind POST /v1/occasions/held/repair (occasions.repair_held over the owner-checked store)."""

    def repair_held(self, memory_id: str, expected_version: int, person: str, kind: str, on: date, *, yearly: bool) -> dict[str, Any]:
        """Repair a held memory record at its expected version and return the updated record."""
        ...


class _ApiPorts(TypedDict, total=False):
    task_plan: Callable[[dict[str, Any]], dict[str, Any]] | None
    consent: ConsentPort | None
    memory_erase_fault: Callable[[], str | None] | None
    bootstrap: BootstrapGate | None
    mode: ModePort | None
    model_choice: ModelChoicePort | None
    occasions: OccasionPort | None
    ops: OpsPort | None
    devices: DevicesPort | None
    updates: UpdatesPort | None
    connectors: ConnectorsPort | None
    direct_mail: DirectMailPort | None
    picked_text_answer: Callable[..., dict[str, Any]] | None
    offline_sample: Callable[[Callable[[], bool]], dict[str, Any]] | None
    chat_plan: Callable[[str, tuple[str, ...], Callable[[], bool]], dict[str, Any]] | None
    reviewed_domain_ask: Callable[[dict[str, Any], Callable[[], bool]], tuple[dict[str, Any], Callable[[], bool]]] | None
    restricted_domain_answer: Callable[[dict[str, Any], Callable[[], bool]], tuple[dict[str, Any], Callable[[], bool]]] | None
    web: WebPort | None
    storage: Callable[[], dict[str, Any]] | None
    index_rebuild: Callable[[str], dict[str, Any]] | None
    photo_timeline: Callable[[dict[str, str]], dict[str, Any]] | None
    photo_shown: Callable[[], list[tuple[str, int]]] | None
    photo_groups: Callable[[], list[dict[str, Any]]] | None
    notifications: NotificationsPort | None
    capabilities: Callable[[], dict[str, Any]] | None
    changes: ChangesPort | None
    backups: BackupsPort | None
    briefing: BriefingPort | None
    briefing_authority: Callable[[], Callable[[], bool]]
    watchers: WatchersPort | None
    invoice_monitor: InvoiceMonitorPort | None
    obligations: Callable[[], list[dict[str, Any]]] | None
    places: LocationPort | None
    place_fix: Callable[[dict[str, Any]], None] | None
    memory: MemoryPort | None
    goals: GoalPort | None
    fact_proposals: ProposalPort | None
    learning: Any | None
    diagnostics: Callable[[], dict[str, Any]] | None
    sources_status: Callable[[], dict[str, Any]] | None  # GET /v1/sources: the rows, built by the Core from the grant and connector state
    weather: Callable[[], dict[str, Any]] | None  # GET /v1/weather: the WeatherService status; absent means not_configured
    health_entry: Callable[[dict[str, Any], str, Callable[[], bool]], dict[str, Any]] | None
    read_audit: Callable[[str, str, int], None] | None  # the owner's access log for Finance and Health reads: (domain, route label, item count)
    # the owner's sealed export: writes it after its access-log line, given the audit callable
    subject_export: Callable[[Callable[[str, str, int], None]], dict[str, Any]] | None
    restricted_grant: Callable[[str], str | None]
    mail_attachment_granted: Callable[[], bool] | None
    finance_entry: Callable[[dict[str, Any], str, Callable[[], bool]], dict[str, str]] | None
    finance_review: Callable[[dict[str, Any], str, Callable[[], bool]], tuple[dict[str, Any], Callable[[], bool]]] | None
    travel_evidence: Callable[[dict[str, Any]], tuple[dict[str, Any], Callable[[], bool]]] | None
    trip_weather: Callable[[], list[dict[str, Any]]] | None  # weather facts at upcoming trips' destinations; the Travel grant is checked by the caller
    trip_map: (
        Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None
    )  # map pins for the Travel page, given the trip weather facts; the Travel grant is checked by the caller
    day: (
        Callable[[list[dict[str, Any]]], dict[str, Any]] | None
    )  # Today: weather, schedule, due and coming up, given the planned bills; the calendar grant is checked by the caller
    trip_records: Callable[[], list[dict[str, Any]]] | None  # the Travel records as trip rows for the Travel page's trip cards; [] without the Travel grant
    bank_statement_import: Callable[[dict[str, Any], str, Callable[[], bool]], dict[str, Any]] | None
    saved_portfolio: Callable[[int | None, str | None, bytes | None, str, Callable[[], bool]], dict[str, Any]] | None
    connected_portfolio: Callable[[Callable[[], bool]], tuple[dict[str, Any], Callable[[], bool]]] | None
    heating_schedule: HeatingSchedulePort | None
    household: HouseholdPort | None
    x_timeline: XTimelinePort | None
    calendar_plan: Callable[[dict[str, Any]], dict[str, Any]] | None
    native_calendar_targets: Callable[[Callable[[], bool]], dict[str, object]] | None
    reveal_source: Callable[[str, int, str], str] | None
    attention_source: Callable[[str, str], dict[str, str]] | None
    record_document: Callable[[dict[str, Any], Callable[[], bool]], dict[str, str]] | None
    host_pressure: Callable[[str], dict[str, Any]] | None
    desktop: Any | None  # DSK-01: a DesktopPort (desktop_bridge.py); None means the desktop routes are not served
    reconcile_statement: Callable[[bytes, date], dict[str, Any]] | None
    account_review: Callable[[bool | None], dict[str, bool]] | None
    research_settings: Callable[[], dict[str, Any]] | None
    set_research_settings: Callable[[str | None], dict[str, Any]] | None
    set_chat_internet: Callable[[bool], bool] | None  # the owner's "Internet for answers" switch; saved in the Core's owner settings file
    briefing_mail_mark: Callable[[str, bool, Callable[[], bool]], dict[str, bool]] | None
    workspace: WorkspacePort | None
    selected_attachments: SelectedAttachmentPort | None
    mail_attachment_access: Callable[[bool | None, Callable[[], bool]], dict[str, bool]] | None
    adapters: Any | None  # CON-01: a McpOwnerPort (mcp_connector.py); None means the adapter routes are not served


class CoreApi:
    """Dispatch API requests to the core ports and return their responses."""

    def __init__(
        self,
        service: TaskService,
        registry: ClientRegistry,
        log: SafeLog,
        clock: Callable[[], datetime] | None = None,
        check_responses: bool = False,
        **ports: Unpack[_ApiPorts],
    ) -> None:
        if unknown := ports.keys() - _ApiPorts.__annotations__.keys():
            raise TypeError(f"Unknown Core API ports: {sorted(unknown)}")
        self._connect_optional_ports(ports)
        self._service, self._registry, self._log = service, registry, log
        self._consent, self._bootstrap, self._mode = ports.get("consent"), ports.get("bootstrap"), ports.get("mode")
        self.mail_mirror: Any = None  # MailMirror, likewise
        self.mail_outbox: Any = None  # MailOutbox, set by the composition root when Gmail is configured
        self._model_choice = ports.get("model_choice")
        self._ops, self._devices = ports.get("ops"), ports.get("devices")
        self._clock = clock or (lambda: datetime.now(UTC))
        self._closing = threading.Event()
        self._check = check_responses  # tests: every JSON response must match its contract type

    def _connect_optional_ports(self, ports: _ApiPorts) -> None:
        self._updates, self._connectors, self._web, self._storage = ports.get("updates"), ports.get("connectors"), ports.get("web"), ports.get("storage")
        self._notifications, self._capabilities = ports.get("notifications"), ports.get("capabilities")
        self._changes, self._backups, self._memory = ports.get("changes"), ports.get("backups"), ports.get("memory")
        self._memory_erase_fault = ports.get("memory_erase_fault")
        self._erase_versions: dict[str, dict[str, int]] = {}  # approval_id -> the memory versions held for that approval
        self._occasions = ports.get("occasions")
        self._goals, self._fact_proposals = ports.get("goals"), ports.get("fact_proposals")
        self._learning = ports.get("learning")
        self._task_plan = ports.get("task_plan")
        self._briefing, self._watchers, self._diagnostics = ports.get("briefing"), ports.get("watchers"), ports.get("diagnostics")
        self._obligations = ports.get("obligations")
        self._weather_port = ports.get("weather")
        self._sources_status = ports.get("sources_status")
        self._invoice_monitor = ports.get("invoice_monitor")
        self._places, self._place_fix = ports.get("places"), ports.get("place_fix")
        self._briefing_authority = ports.get("briefing_authority", lambda: lambda: True)
        self._briefing_mail_mark = ports.get("briefing_mail_mark")
        self._workspace = ports.get("workspace")
        self._adapters = ports.get("adapters")
        self._selected_attachments = ports.get("selected_attachments")  # not enabled in the packaged app until the separate attachment acceptance passes
        self._mail_attachment_access = ports.get("mail_attachment_access")
        self._health_entry, self._restricted_grant = ports.get("health_entry"), ports.get("restricted_grant", lambda _: None)
        self._mail_attachment_granted = ports.get("mail_attachment_granted")
        self._read_audit = ports.get("read_audit")  # the owner's access log for Finance and Health reads (one content-free line per read)
        self._subject_export = ports.get("subject_export")
        self._host_pressure = ports.get("host_pressure")
        self._x_timeline = ports.get("x_timeline")
        self._saved_portfolio = ports.get("saved_portfolio")
        self._direct_mail = ports.get("direct_mail")
        self._picked_text_answer = ports.get("picked_text_answer")
        self._offline_sample = ports.get("offline_sample")
        self._chat_plan = ports.get("chat_plan")
        self._reviewed_domain_ask = ports.get("reviewed_domain_ask")
        self._restricted_domain_answer = ports.get("restricted_domain_answer")
        self._connect_page_ports(ports)

    def _connect_page_ports(self, ports: _ApiPorts) -> None:
        """The ports the pages and the owner's own review screens read."""
        self._connected_portfolio_port = ports.get("connected_portfolio")
        self._heating_schedule = ports.get("heating_schedule")
        self._household_port = ports.get("household")
        self._calendar_plan = ports.get("calendar_plan")
        self._native_calendar_targets = ports.get("native_calendar_targets")
        self._reveal_source = ports.get("reveal_source")
        self._attention_source = ports.get("attention_source")
        self._record_document = ports.get("record_document")
        self._statement_reconcile = ports.get("reconcile_statement")
        self._account_review_port = ports.get("account_review")
        self._research_settings_port = ports.get("research_settings")
        self._set_research_settings_port = ports.get("set_research_settings")
        self._set_chat_internet_port = ports.get("set_chat_internet")
        self._finance_entry = ports.get("finance_entry")
        self._finance_review_port = ports.get("finance_review")
        self._travel_evidence_port = ports.get("travel_evidence")
        self._trip_weather_port = ports.get("trip_weather")
        self._trip_map_port = ports.get("trip_map")
        self._trip_records_port = ports.get("trip_records")
        self._day_port = ports.get("day")
        self._bank_statement = ports.get("bank_statement_import")
        self._index_rebuild = ports.get("index_rebuild")
        self._photo_timeline_port = ports.get("photo_timeline")
        self._photo_shown = ports.get("photo_shown")
        self._photo_groups = ports.get("photo_groups")
        self._desktop = ports.get("desktop")

    def handle(self, request: Request) -> Response:
        """Serve one API request: route it, time it, log it under a correlation ID and return the response."""
        correlation, began = new_id(), time.perf_counter()
        headers = {k.lower(): v for k, v in request.headers.items()}
        request_id = _request_id(headers)
        version = _applied(request, headers)
        try:
            response = self._dispatch(request, headers, correlation, version)
        except CoreError as e:
            self._log.emit(
                "client.rejected" if e.code in ("unauthenticated", "forbidden") else "api.request", "api", correlation, error_code=e.code, request_id=request_id
            )
            response = _error(e.code, e.task_id)
        except ContractError:
            response = _error("invalid_request")
        except Exception:  # noqa: BLE001  (the one place that must never leak: whatever happened, the owner sees a fixed message)
            self._log.emit("api.request", "api", correlation, error_code="internal_error", request_id=request_id)
            response = _error("internal_error")
        self._prepare_reply_headers(request, headers, response, version)
        response.headers[REPLY_REQUEST_ID] = request_id
        if response.delivery_guard is not None and response.delivery_error is None:  # a route's own fallback (e.g. the unavailable report) is kept
            response.delivery_error = lambda reason: _with_request_id(self._delivery_refusal(reason, request, headers, version), request_id)
        self._log.emit(
            "api.request", "api", correlation, status=response.status, duration_ms=round((time.perf_counter() - began) * 1000, 3), request_id=request_id
        )
        return response

    def _prepare_reply_headers(self, request: Request, headers: dict[str, str], response: Response, version: str) -> None:
        if version != "1.1":
            return
        response.headers[H_VERSION] = version
        if self._devices is not None and response.stream is None:
            proof = request_binding(request.method, request.target, headers)
            if proof is not None:
                self._authenticate_device_reply(request, response, proof, version)

    def _delivery_refusal(self, reason: str, request: Request, headers: dict[str, str], version: str) -> Response:
        refused = _error(reason)
        self._prepare_reply_headers(request, headers, refused, version)
        return refused

    def _check_transport_read(self, verified: VerifiedClient, check: Callable[[], None] | None) -> None:
        with self._registry.bind_request(verified):
            if self._closing.is_set():
                raise CoreError("forbidden")
            if check is not None:
                check()

    def _authenticate_device_reply(self, request: Request, response: Response, proof: tuple[str, str], version: str) -> None:
        if self._devices is None:
            return
        client, nonce = proof
        message = canonical_reply(request.method, request.target, client, nonce, request.body, response.status, version, response=response.body)
        signed = self._devices.authenticate_reply(message)
        if signed is not None:
            response.headers[PUBLIC_KEY], response.headers[SIGNATURE] = signed

    def _extension_route(self, request: Request, path: str, client: str, version: str) -> Response | None:
        """The API 1.1 routes outside the task and consent families: compute, library, attention, the owner's actions and sync, device management and public research. None means the path is not one of them."""
        if version != "1.1":
            return None
        handlers = self._feature_handlers(request, client)
        handlers.update(self._library_handlers(request, client))
        handlers.update(self._management_handlers(request, path, client))
        handlers[TRIP_PACKING_IMPORT] = lambda: self._trip_packing_import(request, client)
        handlers.update({p: lambda: self._notification_route(request, path, client) for p in NOTIFICATION_PATHS})
        handlers.update({p: lambda: self._ops_route(request, path, client) for p in OPS_PATHS})
        handlers.update({p: lambda: self._device_route(request, path, client) for p in DEVICE_PATHS})
        handlers.update(
            {p: lambda: self._handoff_route(request, path, client) for p in (HANDOFF_SHARE, HANDOFF_REVOKE, HANDOFF_LIST, HANDOFF_READ, HANDOFF_CONTROL)}
        )
        handlers.update({p: lambda: self._update_route(request, path, client) for p in UPDATE_PATHS})
        handlers.update({p: lambda: self._backup_route(request, path, client) for p in BACKUP_PATHS})
        handlers.update({p: lambda: self._briefing_route(request, path, client) for p in BRIEFING_PATHS})
        handlers.update({p: lambda: self._watcher_route(request, path, client) for p in WATCHER_PATHS})
        handlers["/v1/invoice-monitor"] = lambda: self._invoice_monitor_route(request, client)
        handlers["/v1/invoice-monitor/settings"] = lambda: self._invoice_monitor_route(request, client)
        handlers.update({p: lambda: self._place_route(request, path, client) for p in PLACE_PATHS})
        handlers[TASK_PLAN] = lambda: self._task_plan_route(request, client)
        if path in SPACES:
            return self._space_items(request, path, client)
        if path in ATTACHMENT_REVIEW:
            return self._attachment_review(request, path, client)
        handlers.update({p: lambda: self._memory_route(request, path, client) for p in MEMORY_PATHS})
        handlers.update({p: lambda: self._household(request, path, client) for p in HOUSEHOLD})
        handlers.update({p: lambda: self._occasion_route(request, path, client) for p in OCCASION_PATHS})
        handlers.update({p: lambda: self._web_route(request, path, client) for p in WEB_PATHS})
        handler = handlers.get(path)
        return self._extension_pattern_route(request, path, client, version) if handler is None else handler()

    def _feature_handlers(self, request: Request, client: str) -> dict[str, Callable[[], Response]]:
        return {
            COMPUTE: lambda: self._compute(request),
            SPECIALISTS: lambda: self._specialist_ask(request, client),
            "/v1/ask/offline-sample": lambda: self._first_offline_answer(request, client),
            HEALTH_ENTRY: lambda: self._owner_health_entry(request, client, csv_import=False),
            HEALTH_ERASE_READING: lambda: self._restricted_erase(request, client, HEALTH_DOMAIN),
            RECORDS_EXPORT: lambda: self._subject_export_route(request, client),
            HEALTH_EXPORT: lambda: self._owner_health_export(request, client),
            HEALTHKIT_IMPORT: lambda: self._owner_healthkit_import(request, client),
            HEALTH_IMPORT: lambda: self._owner_health_entry(request, client, csv_import=True),
            WELLNESS_PLAN: lambda: self._wellness_plan(request, client),
            HEALTH_GOALS: lambda: self._health_goals(request, client),
            MEDICATION_LOG: lambda: self._medication_log(request, client, remove=False),
            MEDICATION_REMOVE: lambda: self._medication_log(request, client, remove=True),
            MEMORY_PRIVACY: lambda: self._memory_privacy_preview(request, client),
            MEMORY_SOURCE: lambda: self._inspect_memory_source(request, client),
            ACCOUNT_REVIEW: lambda: self._account_review(request, client),
            RESEARCH_SETTINGS: lambda: self._research_settings(request, client),
            PUBLIC_ONLY_SEARCH: lambda: self._standalone_public_search(request, client),
            MAIL_ATTACHMENT_ACCESS: lambda: self._selected_mail_attachment_access(request, client),
            UNREADABLE_RETRY: lambda: self._retry_unreadable(request, client),
            UNREADABLE_PAGE: lambda: self._unreadable_page(request, client),
            UNREADABLE_SCAN: lambda: self._unreadable_scan(request, client),
            INSIGHTS: lambda: self._insights(request, client),
            LEARNING: lambda: self._learning_route(request, client, feedback=False),
            LEARNING_FEEDBACK: lambda: self._learning_route(request, client, feedback=True),
            LEARNING_RECOMMENDATION: lambda: self._learning_recommendation(request, client),
            LIBRARY_DOCUMENTS: lambda: self._library_documents(request, client),
            MAIL_USEFUL: lambda: self._mail_useful(request, client),
            MAIL_LIST: lambda: self._mail_screen(request, client, MAIL_LIST),
            MAIL_OPEN: lambda: self._mail_screen(request, client, MAIL_OPEN),
            MAIL_ATTACHMENT: lambda: self._mail_screen(request, client, MAIL_ATTACHMENT),
            MAIL_DISMISS: lambda: self._mail_screen(request, client, MAIL_DISMISS),
            MAIL_DRAFTS: lambda: self._mail_drafts(request, client, MAIL_DRAFTS),
            MAIL_DRAFT_OPEN: lambda: self._mail_drafts(request, client, MAIL_DRAFT_OPEN),
            MAIL_DRAFT_DISCARD: lambda: self._mail_drafts(request, client, MAIL_DRAFT_DISCARD),
            OCR_DRAFT_SEARCH: lambda: self._ocr_draft_search(request, client),
            OCR_DRAFT_REVIEW: lambda: self._ocr_draft_review(request, client),
            DOCUMENT_SCAN_BUDGET: lambda: self._document_scan_budget(request, client),
            DOCUMENT_FOLDER: lambda: self._document_folder(request, client),
            DIAGNOSTICS: lambda: self._diagnostic_status(request, client),
            WEATHER: lambda: self._weather(request, client),
            SOURCES: lambda: self._sources(request, client),
            HOST_PRESSURE: lambda: self._host_pressure_report(request, client),
            TRIP_COMPARE: lambda: self._trip_compare(request, client),
            TRAVEL_RESEARCH: lambda: self._travel_research(request, client),
            BOOKING_PREVIEW: lambda: self._travel_booking_preview(request, client),
            PURCHASE_PREVIEW: lambda: self._shopping_purchase_preview(request, client),
            "/v1/calendar/local-targets": lambda: self._local_calendar_targets(request, client),
            WALL_TIME: lambda: self._wall_time(request, client),
            "/v1/interests/x-live/preview": lambda: self._x_live(request, client, preview=True),
            "/v1/interests/x-live/read": lambda: self._x_live(request, client, preview=False),
            NEWS_BRIEFING: lambda: self._news_briefing(request, client),
            NEWS_FILE: lambda: self._news_file(request, client),
            NEWS_PREPARE: lambda: self._news_prepare(request, client),
        }

    def _library_handlers(self, request: Request, client: str) -> dict[str, Callable[[], Response]]:
        return {
            LIBRARY_SEARCH: lambda: self._library(request, client),
            ATTENTION: lambda: self._attention(request, client),
            STORAGE: lambda: self._storage_status(request, client),
            DESKTOP_SESSION: lambda: self._desktop_session(request, client),
            DESKTOP_WINDOWS: lambda: self._desktop_windows(request, client),
            INDEX_REBUILD: lambda: self._queue_index_rebuild(request, client),
            PHOTO_TIMELINE: lambda: self._photo_timeline(request, client),
            ACCESS_HISTORY: lambda: self._access_history(request, client),
            FINANCE_SUMMARY: lambda: self._finance(request, client),
            FINANCE_MONTH_EVIDENCE: lambda: self._finance_month_evidence(request, client),
            FINANCE_ARCHIVE: lambda: self._finance_archive(request, client),
            FINANCE_REVIEW: lambda: self._finance_review(request, client, "FinanceReviewRequest", "FinanceReview"),
            FINANCE_REVIEW_DECIDE: lambda: self._finance_review(request, client, "FinanceReviewDecision", "FinanceReviewReceipt"),
            FINANCE_REVIEW_SOURCE: lambda: self._finance_review(request, client, "FinancePaperSourceRequest", "FinancePaperSource"),
            TRAVEL_EVIDENCE: lambda: self._travel_evidence(request, client),
            FINANCE_BILL_PAYMENT: lambda: self._bill_payment(request, client),
            "/v1/investments/connected": lambda: self._connected_portfolio(request, client),
            FINANCE_ENTRY: lambda: self._write_finance_entry(request, client, remove=False),
            FINANCE_REMOVE_ENTRY: lambda: self._write_finance_entry(request, client, remove=True),
            FINANCE_ERASE_ENTRY: lambda: self._restricted_erase(request, client, MONEY_DOMAIN),
            BANK_STATEMENT_IMPORT: lambda: self._bank_statement_import(request, client),
            PORTFOLIO_PREVIEW: lambda: self._portfolio_preview(request, client),
            PORTFOLIO_SAVED: lambda: self._portfolio_saved(request, client),
            PORTFOLIO_CLEAR: lambda: self._portfolio_saved(request, client, clear=True),
            STATEMENT_RECONCILE: lambda: self._reconcile_statement(request, client),
            HEALTH_SUMMARY: lambda: self._health(request, client),
            HEALTH_HISTORY: lambda: self._health_history(request, client),
            HEALTH_ORIGINAL: lambda: self._health_original(request, client),
            INGREDIENT_CHECK: lambda: self._ingredient_check(request, client),
            REVIEW: lambda: self._review(request, client),
        }

    def _management_handlers(self, request: Request, path: str, client: str) -> dict[str, Callable[[], Response]]:
        return {
            CONVERSATIONS_SEARCH: lambda: self._conversations(request, path, client),
            CONVERSATIONS_CHANGE: lambda: self._conversations(request, path, client),
            CONNECTORS: lambda: self._connector_list(request, client),
            HOME_ENERGY: lambda: self._home_energy(request, client),
            "/v1/actions/policy": lambda: self._reversible_policy(request, client),
            PRACTICE: lambda: self._practice_route(request, client),
            GOAL_PREVIEW: lambda: self._goal_preview(request, client),
            GOALS: lambda: self._goal_list(request, client),
            GOAL_SAVE: lambda: self._goal_write(request, client, change=False),
            GOAL_CHANGE: lambda: self._goal_write(request, client, change=True),
            MEMORY_PROPOSE: lambda: self._fact_proposal(request, client, decide=False),
            MEMORY_PROPOSAL_DECIDE: lambda: self._fact_proposal(request, client, decide=True),
            CALENDAR_PLAN: lambda: self._calendar_windows(request, client),
            REVEAL_FILE: lambda: self._reveal_file(request, client),
            ATTENTION_SOURCE: lambda: self._attention_original(request, client),
            RECORD_DOCUMENT: lambda: self._record_document_route(request, client),
            TRAVEL_WORKFLOW_PREVIEW: lambda: self._travel_workflow(request, client, apply=False),
            TRAVEL_WORKFLOW_APPLY: lambda: self._travel_workflow(request, client, apply=True),
            PLAN_PREVIEW: lambda: self._plan_route(request, client, run=False),
            PLAN_RUN: lambda: self._plan_route(request, client, run=True),
            PENDING_APPROVALS: lambda: self._approval_queue_route(request, client, path),
            REVIEW_PENDING_APPROVAL: lambda: self._approval_queue_route(request, client, path),
            RECEIPT_PAGE: lambda: self._receipt_page(request, client),
            APPROVAL_HISTORY: lambda: self._approval_queue_route(request, client, path),
            HOME_SCHEDULE: lambda: self._home_schedule(request, client),
            HOME_SCHEDULE_STOP: lambda: self._home_schedule(request, client, stop=True),
            HOME_DEVICES: lambda: self._home_devices(request, client),
            WORK_PROJECTS: lambda: self._work_projects(request, client),
            GITHUB_ISSUES: lambda: self._github_issues(request, client),
            CAPABILITIES: lambda: self._capability_list(request, client),
            CHANGES: lambda: self._changes_route(request, path, client),
            CHANGES_SEEN: lambda: self._changes_route(request, path, client),
            CHANGES_PAGE: lambda: self._changes_route(request, path, client),
        }

    def _extension_pattern_route(self, request: Request, path: str, client: str, version: str) -> Response | None:  # noqa: PLR0911, PLR0912 - one return per route
        research, records = RESEARCH.match(path), RECORDS.match(path)
        specialist = SPECIALIST_RECEIPT.match(path)
        if specialist is not None:
            return self._specialist_receipt(request, specialist.group(1), client, version)
        if path == "/v1/chat/plan":
            return self._chat_plan_lookups(request, client)
        if path == "/v1/picked-text/ask":
            return self._picked_text_evidence(request, client)
        if path == "/v1/picked-text/ask-with-domain":
            return self._picked_domain_evidence(request, client)
        if path == RESTRICTED_DOMAIN_ASK:
            return self._restricted_domain_ask(request, client)
        if direct := DIRECT_MAIL.fullmatch(path):
            return self._direct_mail_request(request, direct.group(1), direct.group(2), client)
        if operation := CONNECTION_CUSTODY.get(path):
            return self._connector_custody(request, operation, client)
        if agent_run := AGENT_RUN_PAUSE.match(path):
            return self._agent_run_pause(request, agent_run.group(1), agent_run.group(2), client, version)
        connector, found = CONNECTOR.match(path), FOUND.match(path)
        if (work := WORK.match(path)) is not None:
            return self._work(request, work.group(1), client)
        if found is not None:
            return self._found(request, found.group(1), client)
        if connector is not None:
            return self._connector_move(request, connector.group(1), connector.group(2), client)
        if path.startswith(ADAPTERS):
            return self._adapter_route(request, path, client)
        if page := PAGE.match(path):
            return self._page(request, page.group(1), client, version)
        if records is not None:
            return self._records(request, records.group(1), client)
        return None if research is None else self._research(request, research.group(1), client, version)

    def _agent_run_pause(self, request: Request, task_id: str, action: str, client: str, version: str) -> Response:
        """UC-030 / UC-004: the owner pauses, resumes or answers an agent run. Only the answer has a body; the reply is the run's state only."""
        if version != "1.1":
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if bool(request.body) != (action == "reply"):
            raise CoreError("invalid_request")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")  # a paired device never controls the owner's run
        if action == "reply":
            body = self._json_body(request)
            validate("AgentRunReply", body, "1.1")
            state = self._service.reply_to_agent_run(task_id, client, body["answer"])
        else:
            state = self._service.set_agent_paused(task_id, client, paused=action == "pause")
        return self._owner_reply(client, {"task_id": state["task_id"], "state": state["state"], "paused": bool(state["paused"])}, "AgentRunState")

    def _specialist_receipt(self, request: Request, task_id: str, client: str, version: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        receipt = self._service.specialist_receipt(task_id, client)
        response = self._reply(200, receipt, "SpecialistReceipt", version)

        # The saved receipt checks the originating owner and original grant generations.
        def recheck() -> None:
            if self._service.specialist_receipt(task_id, client) != receipt:
                raise CoreError("conflict")

        recheck()
        response.delivery_guard = recheck
        return self._deliver_active_read(response, client)

    def _dispatch(self, request: Request, headers: dict[str, str], correlation: str, version: str) -> Response:
        if len(request.body) > MAX_BODY_BYTES:
            raise CoreError("invalid_request")
        parts = urlsplit(request.target)
        if parts.path == HEALTH and request.method == "GET" and version == "1.1":
            return self._liveness()  # before any identity check: a liveness probe holds no key
        if parts.path == ENROL and request.method == "POST" and version == "1.1":
            return self._enrol(request, headers, version)  # decides for itself whether a signature is required
        if parts.path == DEVICE_PAIR and request.method == "POST" and version == "1.1":
            return self._pair(request)
        verified = self._registry.verify_request(request.method, request.target, headers, request.body, self._clock(), version)
        with self._registry.bind_request(verified):
            response = self._dispatch_verified(request, headers, parts, correlation, version, verified.id)
            if not self._registry.is_active(verified.id):
                raise CoreError("forbidden")
            if response.stream is not None:
                response.stream = self._bound_event_stream(response.stream, verified)
            elif request.method == "GET" or response.delivery_guard is not None:
                check = response.delivery_guard
                response.delivery_guard = lambda: self._check_transport_read(verified, check)
            return response

    def _dispatch_verified(self, request: Request, headers: dict[str, str], parts: SplitResult, correlation: str, version: str, client: str) -> Response:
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

    def _consent_route(self, request: Request, match: re.Match[str], client: str, nonce: str) -> Response:  # noqa: PLR0911, PLR0912 - one return per owner route
        """The consent routes require the owner; a paired device can use the index-status path as a content-free signature probe."""
        port, method = self._consent, request.method
        if port is None:
            raise CoreError("not_found")
        if match.group(3):
            return self._index_status(request, client, urlsplit(request.target).path)
        paired_route = bool(match.group(1) or match.group(2) or match.group(8))  # PAIR-OWNER: allowSources, its revoke and the model choice only
        if not (self._registry.is_owner(client) or (paired_route and self._owner_or_paired(client))):
            raise CoreError("forbidden")
        if match.group(5):  # UC-L04/UC-L06: the owner can list failures or identify one file
            return self._unreadable_file_route(port, request, match.group(6))
        if match.group(7):  # the Core fetches for the model: one search across the permitted sources, owner only
            if method != "POST":
                raise _method_error(request)
            try:
                body = json.loads(request.body)
            except ValueError:
                raise CoreError("invalid_request") from None
            validate("FetchRequest", body, "1.1")
            return self._reply_under_sources(
                port.fetch_scope(),
                client,
                lambda: self._reply(200, port.fetch(body["query"], body.get("filters")), "FetchResult", "1.1"),
                changed=lambda: self._reply(200, {"state": "withheld", "results": [], "coverage": []}, "FetchResult", "1.1"),
            )  # a source's grant changing before delivery withholds the whole answer
        if match.group(4):
            return self._mode_route(request)
        if match.group(8):
            return self._model_choice_route(request)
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
        raise _method_error(request)

    def _document_folder(self, request: Request, client: str) -> Response:
        """Owner only: the Settings page moves the documents folder. The index is purged and rescanned for the new folder; nothing restarts."""
        if request.method != "POST" or not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._consent
        if port is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        folder = body.get("folder")
        if not isinstance(folder, str) or not folder:
            raise CoreError("invalid_request")
        return self._owner_reply(client, port.move_documents(folder), "IndexStatus")

    def _document_scan_budget(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._consent
        if port is None:
            raise CoreError("not_found")
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")

        def render() -> Response:
            if request.method == "GET" and not request.body:
                value = port.document_scan_budget()
            elif request.method == "POST":
                body = self._json_body(request)
                validate("DocumentScanBudgetRequest", body, "1.1")
                value = port.document_scan_budget(body["limit"], body["grant_id"])
            elif request.method != "GET":
                raise _method_error(request)
            else:
                raise CoreError("invalid_request")
            return self._owner_reply(client, value, "DocumentScanBudget")

        return self._reply_under_sources([port.document_scan_source()], client, render)

    def _unreadable_page(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if self._consent is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("UnreadablePageRequest", body, "1.1")
        port, source = self._consent, body["source_type"]
        return self._reply_under_sources([source], client, lambda: self._reply(200, port.unreadable_page(source, body.get("cursor")), "UnreadablePage", "1.1"))

    def _mail_drafts(self, request: Request, client: str, path: str) -> Response:
        """The owner's Gmail drafts. Nothing here sends: sending is `mail.send` through the Action Gateway."""
        listing = path == MAIL_DRAFTS and request.method == "GET" and not request.body
        if not listing and request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        outbox = self.mail_outbox
        if outbox is None:
            raise CoreError("not_found")
        if listing:
            return self._owner_reply(client, outbox.listing(), "MailDraftList")
        body = self._json_body(request)
        if path == MAIL_DRAFTS:
            validate("MailDraftSave", body, "1.1")
            return self._owner_reply(client, outbox.save(body, owner_active=lambda: self._active_local_owner(client)), "MailDraft")
        validate("MailDraftRef", body, "1.1")
        if path == MAIL_DRAFT_OPEN:
            return self._owner_reply(client, outbox.open(body["draft_id"]), "MailDraft")
        return self._owner_reply(client, outbox.discard(body["draft_id"]), "MailDraftDiscard")

    def _mail_screen(self, request: Request, client: str, path: str) -> Response:
        """The owner's Mail screen: list, open and one attachment, all from the checked local copy."""
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        mirror = self.mail_mirror
        body = self._json_body(request)
        if path == MAIL_LIST:
            validate("MailListRequest", body, "1.1")
            if mirror is None:  # no Gmail sign-in is set up on this computer
                return self._owner_reply(client, {"status": "off", "synced": 0, "total": 0, "scanner": "not_running", "messages": []}, "MailList")
            return self._owner_reply(client, mirror.screen_list(body["view"], body.get("query", ""), body.get("limit", 50)), "MailList")
        if path == MAIL_DISMISS:
            validate("MailOpenRequest", body, "1.1")
            return self._owner_reply(client, {"discarded": bool(mirror and mirror.mark("dismissed", body["id"]))}, "MailDraftDiscard")
        if path == MAIL_OPEN:
            validate("MailOpenRequest", body, "1.1")
            found, contract = mirror and mirror.screen_open(body["id"]), "MailMessage"
        else:
            validate("MailAttachmentRequest", body, "1.1")
            contract = "MailAttachment"
            try:
                found = mirror and mirror.screen_attachment(body["id"], body["part"])
            except MailHeld:
                raise CoreError("conflict") from None  # blocked or not checked: the list says which
            except OSError:
                raise CoreError("network_unavailable") from None
        if found is None:
            raise CoreError("not_found")
        return self._owner_reply(client, found, contract)

    def _mail_useful(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._consent
        if port is None:
            raise CoreError("not_found")
        source = load_rules().mail_index_source
        return self._reply_under_sources([source], client, lambda: self._reply(200, port.list_useful_mail(), "MailUseful", "1.1"))

    def _library_documents(self, request: Request, client: str) -> Response:
        port = self._consent
        if port is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if not self._registry.is_owner(client) and not self._service.device_may_list_documents():
            raise CoreError("source_denied")  # the same device ceiling a Library search has, before any index is touched
        source = port.document_scan_source()
        return self._reply_under_sources([source], client, lambda: self._reply(200, port.list_documents(), "DocumentList", "1.1"))

    def _allowed(self, read: Callable[[], dict[str, Any]], source: str, granted: list[str]) -> dict[str, Any] | None:
        """One area's summary when its own grant allows the read, with the source noted; None when it is refused."""
        found = self._insight_read(read)
        if found is None or found.get("state") == "denied":
            return None
        granted.append(source)
        return found

    def _insight_inputs(self, owner: bool, names: Mapping[str, str], granted: list[str]) -> tuple[Any, ...]:
        money = self._allowed(self._service.finance_summary, names["money"], granted)
        health = self._allowed(lambda: self._service.health_summary(None), names["wellbeing"], granted)
        docs = None
        if self._consent is not None and (owner or self._service.device_may_list_documents()):
            listed = self._insight_read(self._consent.list_documents)
            if listed is not None:
                docs = list(next(iter(listed.values()), []))
                granted.append(names["papers"])
        mail = travel = None
        if owner and self._consent is not None:
            mail = self._insight_read(self._consent.list_useful_mail)
            if mail is not None and mail.get("state") == "available":
                granted.append(names["inbox"])
                attachments = self._mail_attachment_facts()
                if attachments:
                    granted.append(self._service.attachment_source())
                mail = mail | {"attachments": attachments}
            else:
                mail = None
        if owner and (travel_port := self._travel_evidence_port) is not None:
            travel = self._insight_read(lambda: travel_port({"travellers": 1, "cancel_on": None})[0])
            if travel is not None and travel.get("state") in ("ready", "partial"):
                if names["papers"] not in granted:
                    granted.append(names["papers"])
            else:
                travel = None
        trips = self._trip_weather_facts() if owner else None
        if trips:
            granted.append("travel")
        return money, docs, mail, travel, health, trips

    def _insights(self, request: Request, client: str) -> Response:
        """INS-01: insight cards. Each input is read only under its own grant; numbers come from code, the model only words them."""
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if not self._owner_or_paired(client):
            raise CoreError("forbidden")
        owner = self._active_local_owner(client)
        mail_stamps = self._mail_source_stamps(owner)
        names = self._service.insight_sources()
        granted: list[str] = []
        money, docs, mail, travel, health, trips = self._insight_inputs(owner, names, granted)
        found = self._service.noticed("", {"money": money} if money is not None else {})
        if not granted:
            return self._reply(200, {"status": "no_source", "cards": []}, "InsightList", "1.1")
        cards, model_unavailable = self._service.insight_cards(
            money=money, documents=docs, mail=mail, travel=travel, health=health, sources=granted, trips=trips, found=self._service.choose(found, granted)
        )
        log.info("insights served: sources=%d cards=%d", len(granted), len(cards))
        reply = self._reply(200, {"status": "ok", "cards": cards, "model_unavailable": model_unavailable}, "InsightList", "1.1")

        def delivery_guard() -> None:
            self._check_current_read(lambda: self._owner_or_paired(client))
            self._check_mail_source_stamps(mail_stamps)

        reply.delivery_guard = delivery_guard
        return reply

    def _page_card_inputs(self, page: str, inputs: dict[str, Any], ledger: dict[str, Any] | None, owner: bool) -> dict[str, Any]:
        """What the page's cards are made from, and every source the model may see them under."""
        service = self._service
        card_areas = [area for area in inputs if area in service.page_card_areas()]
        sources = list(dict.fromkeys(service.page_source(area) for area in card_areas))
        if "trips" in inputs:
            sources.append("travel")  # the trip weather facts are the Travel records' facts: the model sees them under that grant
        if "inbox" in inputs and inputs["inbox"].get("attachments"):
            sources.append(service.attachment_source())  # the model may only see attachment facts under that grant
        if ledger:
            sources = list(dict.fromkeys([*sources, *ledger["coverage"]]))  # the model may see a ledger card only under its sources' grants
        card_inputs: dict[str, Any] = dict(  # noqa: C408 - the names of the keyword arguments they become
            money=inputs.get("money"),
            documents=inputs.get("papers"),
            mail=inputs.get("inbox"),
            travel=inputs.get("travel"),
            health=inputs.get("wellbeing"),
            sources=sources,
            trips=inputs.get("trips"),
            ledger=ledger or None,
        )
        found = service.noticed(page, inputs) if owner else []
        if found:  # the model may see a finding only under the grants of every source it was made from
            used = [str(card["source"]) for card in found] + (["travel"] if inputs.get("trip_records") else [])
            sources = card_inputs["sources"] = list(dict.fromkeys([*sources, *used]))
            card_inputs["found"] = found if page == "today" else service.choose(found, sources)
        return card_inputs

    def _page(self, request: Request, page: str, client: str, version: str) -> Response:
        """PAGE-01: one page per screen, built by the Core. Each source is read only when the caller may see it (the owner, or a paired device the
        policy allows for that source) and only under its own grant; the insight cards are the INS-01 cards, worded by the local model without
        changing a number. Owner or enrolled paired phone; GET only; no query."""
        if version != "1.1":
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if not self._owner_or_paired(client):
            raise CoreError("forbidden")
        owner = self._active_local_owner(client)
        service = self._service
        mail_stamps = self._mail_source_stamps(owner)

        def may(area: str) -> bool:
            return owner or service.device_may_ask([service.page_source(area)])

        stamps = dict(mail_stamps)
        inputs = self._page_inputs(page, owner, may)
        ledger = self._insight_read(lambda: service.page_ledger(page, lambda source: owner or service.device_may_ask([source])))
        if ledger:
            inputs["ledger"] = ledger
            stamps |= {source: service.source_read_stamp([source]) for source in ledger["coverage"]}
        if "papers" in inputs and service.papers_page_only(page) and (consent := self._consent) is not None:
            found = (ledger or {}).get("entries", [])
            if grouped := self._insight_read(lambda: consent.group_documents(found, service.today_date())):
                inputs[GROUPS_KEY] = grouped
        if not inputs:
            return self._reply(200, service.page_body(page, {}, []) | {"model_unavailable": False}, "PageView", "1.1")
        if page == "today":  # the date Today is ranked by, and the news catalogue (bundled with Atlas: nothing is fetched)
            inputs |= {"today": service.today_date(), "news": service.news_briefing(service.today_date())}
        card_inputs = self._page_card_inputs(page, inputs, ledger, owner)
        if page == "today":
            # the candidates from every granted area; the model picks three to five and writes their headlines, the code keeps the numbers
            cards, model_unavailable = service.today_cards(
                **card_inputs, spending=inputs.get("spending"), health_week=inputs.get("health_week"), today=service.today_date()
            )
        else:
            cards, model_unavailable = service.insight_cards(**card_inputs)
            cards = service.with_meter_facts(inputs.get("energy"), cards)
        body: dict[str, Any] = {**service.page_body(page, inputs, cards), "model_unavailable": model_unavailable}
        log.info("page served: page=%s areas=%d visuals=%d", page, len(inputs), len(body["visuals"]))
        reply = self._reply(200, body, "PageView", "1.1")

        def delivery_guard() -> None:
            self._check_current_read(lambda: self._owner_or_paired(client))
            self._check_mail_source_stamps(stamps)

        reply.delivery_guard = delivery_guard
        return reply

    def _money_inputs(self, page: str) -> dict[str, Any]:
        """The Finance summary; Today adds the spending so far today against the usual day, under the same Finance grant."""
        money = self._insight_read(self._service.finance_summary)
        if money is None or money.get("state") == "denied":
            return {}
        spending = self._insight_read(self._service.today_spending) if page == "today" else None
        return {"money": money} | ({"spending": spending} if spending is not None and spending.get("state") == "ready" else {})

    def _trip_inputs(self) -> dict[str, Any]:
        """The trips of a page: their weather, their map pins (pages.MAP_KEY) and their records as cards (pages.TRIP_RECORDS_KEY); an empty part is left out."""
        trips = self._trip_weather_facts()
        found = {"trips": trips, "trip_map": self._trip_map_pins(trips), "trip_records": self._trip_record_rows()}
        return {name: value for name, value in found.items() if value}

    def _page_inputs(self, page: str, owner: bool, may: Callable[[str], bool]) -> dict[str, Any]:  # noqa: C901, PLR0912 - one read per source area
        """PAGE-01: the granted inputs of one page, each read under its own grant; an absent, denied or refused area is simply not in the result."""
        service = self._service
        inputs: dict[str, Any] = {}
        areas = service.page_areas(page)
        if "money" in areas and may("money"):
            inputs |= self._money_inputs(page)
        if page == "today" and (day_port := self._day_port) is not None and (owner or service.device_may_ask(["calendar"])):
            day = self._insight_read(lambda: day_port((inputs.get("money") or {}).get("planned_bills") or []))
            if day is not None:
                inputs["day"] = day
        if "wellbeing" in areas and may("wellbeing"):
            health = self._insight_read(lambda: service.health_summary(None))
            if health is not None and health.get("state") != "denied":
                trend = self._insight_read(service.health_trend)  # PAGE-01: the 30-day trend, under the same grant; {} with fewer than seven readings
                inputs["wellbeing"] = health | ({"trend": trend} if trend else {})
                if page == "today":  # Today: the newest reading against the last seven days' average, under the same Health grant
                    week = self._insight_read(lambda: service.health_summary(7))
                    if week is not None and week.get("state") == "ready":
                        inputs["health_week"] = week
        if "papers" in areas and may("papers") and self._consent is not None:
            listed = self._insight_read(self._consent.list_documents)
            if listed is not None:
                inputs["papers"] = list(next(iter(listed.values()), []))
        if "inbox" in areas and owner and self._consent is not None:
            mail = self._insight_read(self._consent.list_useful_mail)
            if mail is not None and mail.get("state") == "available":
                inputs["inbox"] = mail | {"attachments": self._mail_attachment_facts()}
        if owner and page in service.page_attachment_pages() and "inbox" not in inputs:
            attachments = self._mail_attachment_facts()
            if attachments:
                inputs[service.page_attachments_key()] = attachments
        if "travel" in areas and owner and (travel_port := self._travel_evidence_port) is not None:
            travel = self._insight_read(lambda: travel_port({"travellers": 1, "cancel_on": None})[0])
            if travel is not None and travel.get("state") in ("ready", "partial"):
                inputs["travel"] = travel
        if "travel" in areas and (owner or service.device_may_ask(["travel"])):
            inputs |= self._trip_inputs()
        if "photos" in areas and owner and (photo_port := self._photo_timeline_port) is not None:
            photos = self._insight_read(lambda: photo_port({}))
            if photos is not None and photos.get("state") == "metadata_snapshot":
                shown = self._insight_read(self._photo_shown) if self._photo_shown is not None else None  # PHO-04
                inputs["photos"] = {**photos, "shown": shown or []}
                if page == "photos" and self._photo_groups is not None and (grouped := self._insight_read(self._photo_groups)):
                    inputs[GROUPS_KEY] = grouped
        if "energy" in areas and owner and self._connectors is not None:
            energy = self._insight_read(self._connectors.home_energy)
            if energy is not None and energy.get("summary"):
                inputs["energy"] = energy
        return inputs

    def _trip_map_pins(self, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Map pins for the Travel page from the Core's port; [] when the port is absent or refused. The caller checks who may see them."""
        port = self._trip_map_port
        if port is None:
            return []
        return list(self._insight_read(lambda: port(facts)) or [])

    def _trip_record_rows(self) -> list[dict[str, Any]]:
        """The Travel records as trip rows, from the Core's port; [] when the port is absent or refused. The caller checks who may see them."""
        if self._trip_records_port is None:
            return []
        return list(self._insight_read(self._trip_records_port) or [])

    def _trip_weather_facts(self) -> list[dict[str, Any]]:
        """Weather at upcoming trips' destinations, from the Core's port; [] when the port is absent or refused. The caller checks who may see them."""
        if self._trip_weather_port is None:
            return []
        return list(self._insight_read(self._trip_weather_port) or [])

    def _mail_attachment_facts(self) -> list[dict[str, Any]]:
        """INS-01 / PAGE-01: attachment facts for the owner, read only under the mail and mail-attachment grants; [] when either is absent or refused."""
        if self._consent is None:
            return []
        listed = self._insight_read(self._consent.list_mail_attachments)
        if listed is None or listed.get("state") != "available":
            return []
        return list(listed.get("items", []))

    def _insight_read(self, load: Callable[[], Any]) -> Any:
        """One input for the insight cards: None when its grant or source is absent or refused (never a partial read)."""
        try:
            return load()
        except CoreError:
            return None

    def _mail_source_stamps(self, owner: bool) -> dict[str, tuple[tuple[str, tuple[str, ...]], ...]]:
        """Capture both live-mail grants before a page/dashboard read so revocation cannot race model wording or delivery."""
        if not owner:
            return {}
        rules = load_rules()
        return {source: self._service.source_read_stamp([source]) for source in dict.fromkeys((rules.mail_index_source, rules.attachment_type))}

    def _check_mail_source_stamps(self, stamps: dict[str, tuple[tuple[str, tuple[str, ...]], ...]]) -> None:
        """Refuse page/dashboard output if either live-mail grant changed after its source was read."""
        for source, before in stamps.items():
            if self._service.source_read_stamp([source]) != before:
                raise CoreError("source_denied")

    def _ocr_draft_search(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._consent
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("LibrarySearchRequest", body, "1.1")
        source = port.document_scan_source()
        if body["scope"] != [source]:
            raise CoreError("invalid_request")
        return self._reply_under_sources([source], client, lambda: self._reply(200, port.search_document_ocr_drafts(body["query"]), "DocumentOCRDrafts", "1.1"))

    def _ocr_draft_review(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._consent
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("DocumentOCRReviewRequest", body, "1.1")
        return self._reply_under_sources(
            [port.document_scan_source()],
            client,
            lambda: self._reply(200, port.change_document_ocr_review(body, lambda: self._active_local_owner(client)), "DocumentOCRReviewState", "1.1"),
            include_derivatives=False,
        )

    def _unreadable_scan(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._consent
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("UnreadableScanRequest", body, "1.1")
        return self._reply_under_sources(
            [port.document_scan_source()],
            client,
            lambda: self._reply(
                200,
                port.unreadable_scan_input(
                    body["file_id"],
                    body["page"],
                    body["expected_version"],
                    prepare=body.get("prepare", False),
                    is_owner_current=lambda: self._active_local_owner(client),
                ),
                "UnreadableScanInput",
                "1.1",
            ),
        )

    def _retry_unreadable(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise CoreError("method_not_allowed")
        if self._consent is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("UnreadableRetryRequest", body, "1.1")
        return self._reply(200, self._consent.retry_unreadable_file(body["file_id"]), "UnreadableRetryReceipt", "1.1")

    def _index_status(self, request: Request, client: str, path: str = "/v1/index/status") -> Response:
        if not (self._consent is not None):
            raise RuntimeError("invariant violated")
        method = request.method
        if path == "/v1/index/run":  # the owner's "index now": asks each permitted index to scan; the background loop does the work
            if method != "POST" or not self._registry.is_owner(client):
                raise CoreError("forbidden" if method == "POST" else "method_not_allowed")
            return self._owner_reply(client, self._consent.request_index_run(), "IndexStatus")
        if method != "GET":
            raise CoreError("method_not_allowed")
        if self._registry.is_owner(client):
            return self._owner_reply(client, self._consent.index_status(), "IndexStatus")
        empty = {"state": "idle", "indexed": 0, "total": 0, "newest_indexed": None, "failed": [], "paused": None, "sources": []}
        return self._deliver_active_read(self._reply(200, empty, "IndexStatus", "1.1"), client)

    def _unreadable_file_route(self, port: ConsentPort, request: Request, file_id: str | None) -> Response:
        if request.method != "GET":
            raise _method_error(request)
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
            raise _method_error(request)
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("ModeState", body, "1.1")
        self._mode.set(body["mode"])
        return self._reply(200, {"mode": self._mode.get()}, "ModeState", "1.1")

    def _model_choice_route(self, request: Request) -> Response:
        """PRD-4-06: the owner's model choice (Auto, or one eligible local model) and the eligible list. Owner-only (checked by the caller). A choice applies to the next
        task; a task already asked keeps the choice it was asked under. An ineligible model is refused and nothing changes."""
        if self._model_choice is None:
            raise CoreError("not_found")
        if request.method == "GET":
            return self._reply(200, {"choice": self._model_choice.get(), "eligible": self._model_choice.eligible()}, "ModelChoiceState", "1.1")
        if request.method != "POST":
            raise _method_error(request)
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("ModelChoiceState", body, "1.1")
        if set(body) != {"choice"}:
            raise CoreError("invalid_request")
        self._model_choice.set(body["choice"])
        return self._reply(200, {"choice": self._model_choice.get(), "eligible": self._model_choice.eligible()}, "ModelChoiceState", "1.1")

    def _liveness(self) -> Response:
        reply = self._reply(200, {"ok": True}, "Liveness", "1.1")
        reply.headers["Cache-Control"] = "no-store"
        return reply

    def _version(self, request: Request) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        return self._reply(200, {"api_version": API_VERSION, "supported": list(SUPPORTED_VERSIONS)}, "ApiVersion")

    def _deliver_active_read(self, response: Response, client: str) -> Response:
        """A response built under an identity revoked during reading has no recipient."""
        if not self._registry.is_active(client):
            raise CoreError("forbidden")
        return response

    def _task_access(self, client: str, task_id: str) -> None:
        """A task is reachable by the owner client, and by the device that created it; any other client is refused the same way whether the task exists or not, so nothing about it leaks."""
        if self._registry.is_owner(client):
            return
        if self._service.creator(task_id) != client:
            raise CoreError(
                "not_found"
            )  # the same answer whether the task exists or belongs to someone else; never `forbidden`, which a phone reads as its own revocation

    def _reply_under_sources(
        self,
        scope: list[str],
        client: str,
        render: Callable[[], Response],
        *,
        changed: Callable[[], Response] | None = None,
        include_derivatives: bool = True,
    ) -> Response:
        before = self._service.source_read_stamp(scope, derive=include_derivatives)
        response = render()

        def recheck() -> None:
            if self._service.source_read_stamp(scope, derive=include_derivatives) != before:
                raise CoreError("source_denied")

        if self._service.source_read_stamp(scope, derive=include_derivatives) != before:
            if changed is None:
                raise CoreError("source_denied")
            response = changed()
        else:
            response.delivery_guard = recheck
        return self._deliver_active_read(response, client)

    def _task_record(self, task_id: str, version: str) -> dict[str, Any]:
        record = task_outcome_record(self._service.get(task_id), version)
        return {**record, **self._service.conversation_marks(task_id)} if version == "1.1" else record

    def _route(self, request: Request, match: re.Match[str], query: dict[str, list[str]], correlation: str, version: str, client: str) -> Response:
        method, task_id, action = request.method, match.group(3), match.group(4)
        if match.group(5) is not None:
            self._task_access(client, task_id or "")
            if query not in ({}, {"context": ["1"]}):
                raise CoreError("invalid_request")
            context = bool(query)
            if context and not self._registry.is_owner(client):
                raise CoreError("forbidden")
            return self._reply_under_sources(
                self._service.get(task_id or "")["source_scope"],
                client,
                lambda: self._passage(method, task_id or "", int(match.group(5)), version, context=context),
            )
        if match.group(2):
            if method != "POST":
                raise _method_error(request)
            return self._create(request.body, version, client)
        if task_id is None:
            raise CoreError("not_found")
        self._task_access(client, task_id)
        service = self._service
        answer = service.answer_v11 if version == "1.1" else service.answer
        actions: dict[tuple[str | None, str], tuple[Callable[[str], dict[str, Any]], str]] = {
            (None, "GET"): (lambda task: self._task_record(task, version), "TaskRecord"),
            ("cancel", "POST"): (lambda task: task_outcome_record(service.cancel(task), version), "TaskRecord"),
            ("answer", "GET"): (answer, "AnswerEnvelope"),
            ("receipt", "GET"): (service.receipt, "ExecutionReceipt"),
        }
        if (action, method) in actions:
            handler, contract = actions[(action, method)]
            if action == "answer":
                return self._reply_under_sources(service.get(task_id)["source_scope"], client, lambda: self._reply(200, handler(task_id), contract, version))
            response = self._reply(200, handler(task_id), contract, version)
            return self._deliver_active_read(response, client) if method == "GET" else response
        if action == "events" and method == "GET":
            return self._events(task_id, query, correlation, version, client)
        raise _method_error(request)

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
            caller = self._registry.verify_request(request.method, request.target, headers, request.body, self._clock(), version)
            with self._registry.bind_request(caller):
                if not self._registry.is_owner(caller.id):
                    raise CoreError("forbidden")
                if body["role"] != "member":
                    raise CoreError("invalid_request")
                if not self._registry.enrol(body["client_id"], key):
                    raise CoreError("conflict")
        return self._reply(201, {"client_id": body["client_id"], "role": body["role"]}, "EnrolResponse", version)

    def _compute(self, request: Request) -> Response:
        if request.method != "POST":
            raise _method_error(request)
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("ComputeRequest", body, "1.1")
        return self._reply(200, self._service.compute(body["kind"], body["args"], explain=body.get("explain", False)), "ComputeResult", "1.1")

    def _news_file(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        validate("NewsFileRequest", body, "1.1")
        return self._owner_reply(client, self._service.news_file_preview(body["feed"], self._clock()), "NewsFilePreview")

    def _travel_research(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("TravelResearchRequest", body, "1.1")
        web = self._web
        generation = web.permission_generation() if web is not None else None

        def current() -> bool:
            return self._active_local_owner(client) and (generation is None or (web is not None and web.permission_generation() == generation))

        def read(url: str) -> dict[str, Any]:
            if web is None:
                raise CoreError("not_found")
            return web.read(url, request_active=current)

        result = self._service.travel_research(body, read, self._picked_text_answer, current)
        reply = self._owner_reply(client, result, "TravelResearchResult")
        reply.delivery_guard = lambda: self._check_current_read(current)
        reply.delivery_guard()
        return reply

    def _news_prepare(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("NewsDeskRequest", body, "1.1")
        web = self._web
        generation = web.permission_generation() if web is not None and body["urls"] else None

        def current() -> bool:
            return self._active_local_owner(client) and (generation is None or (web is not None and web.permission_generation() == generation))

        def public(url: str) -> dict[str, Any]:
            if web is None:
                raise CoreError("not_found")
            return web.read(url, as_feed=True, request_active=current)

        quotes = None if self._picked_text_answer is None else partial(self._picked_text_answer, extracts=True)  # a briefing shows only exact extracts
        result = self._service.news_model_briefing(body, self._clock(), public, quotes, current)
        reply = self._owner_reply(client, result, "NewsDeskBriefing")
        reply.delivery_guard = lambda: self._check_current_read(current)
        reply.delivery_guard()
        return reply

    def _x_live(self, request: Request, client: str, *, preview: bool) -> Response:
        def owner_active() -> bool:
            return self._active_local_owner(client)

        if not owner_active():
            raise CoreError("forbidden")
        timeline = self._x_timeline
        if timeline is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise CoreError("method_not_allowed")
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("XLivePreviewRequest" if preview else "XLiveReadRequest", body, "1.1")
        if preview:
            return self._owner_reply(client, timeline.preview(client, body["account"], owner_active=owner_active), "XLivePreview")
        reply = self._owner_reply(client, timeline.read(client, body, owner_active=owner_active), "XLiveResult")
        reply.delivery_guard = lambda: self._check_current_read(owner_active)
        return reply

    def _news_briefing(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._service.news_briefing(self._clock().date()), "NewsBriefingResponse", "1.1")

    def _reconcile_statement(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if self._statement_reconcile is None:
            raise CoreError("not_found")
        return self._owner_reply(client, self._statement_reconcile(request.body, self._clock().date()), "StatementReconciliation")

    def _portfolio_saved(self, request: Request, client: str, *, clear: bool = False) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        port = self._saved_portfolio
        if port is None:
            raise CoreError("not_found")
        query = urlsplit(request.target).query
        if clear:
            if request.method != "POST":
                raise _method_error(request)
            if query:
                raise CoreError("invalid_request")
            body = self._json_body(request)
            validate("PortfolioClearRequest", body, "1.1")
            expected, digest, document = body["revision"], None, None
        elif request.method == "GET" and not query and not request.body:
            expected, digest, document = None, None, None
        elif request.method == "POST":
            match = re.fullmatch(r"revision=(0|[1-9][0-9]{0,8})&review=([a-f0-9]{64})", query)
            if match is None:
                raise CoreError("invalid_request")
            expected, digest, document = int(match[1]), match[2], request.body
        elif request.method not in ("GET", "POST"):
            raise _method_error(request)
        else:
            raise CoreError("invalid_request")

        def operate(_: dict[str, Any], grant: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
            return port(expected, digest, document, grant, owner_active)

        return self._restricted_entry_reply(client, MONEY_DOMAIN, {}, "PortfolioSaved", operate, read=expected is None and document is None and digest is None)

    def _portfolio_preview(self, request: Request, client: str) -> Response:
        """Compute solely from this signed owner request, without storing it or accessing another source."""
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        result = self._service.portfolio_preview(request.body, self._clock().date())
        return self._owner_reply(client, result, "PortfolioPreviewResponse")

    def _ingredient_check(self, request: Request, client: str) -> Response:
        """Review words in the owner's pasted label without reading Health records or sending the text anywhere."""
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        body = self._json_body(request)
        validate("IngredientCheckRequest", body, "1.1")
        result = self._service.ingredient_check(body["label"], body["exclusions"])
        return self._reply(200, result, "IngredientCheckResponse", "1.1")

    def _bill_payment(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._finance_entry is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("OwnerBillPaymentRequest", body, "1.1")
        return self._restricted_entry_reply(client, MONEY_DOMAIN, body, "OwnerBillPaymentReceipt", self._finance_entry)

    def _finance_review(self, request: Request, client: str, asked: str, answered: str) -> Response:
        """UC-017: owner only, under the Finance grant; what it read from documents is also withheld if the Documents grant goes before delivery."""
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        port = self._finance_review_port
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate(asked, body, "1.1")
        documents: list[Callable[[], bool]] = []

        def operate(body: dict[str, Any], grant: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
            result, current = port(body, grant, owner_active)
            documents.append(current)
            return result

        reply = self._restricted_entry_reply(client, MONEY_DOMAIN, body, answered, operate, read=asked != "FinanceReviewDecision")
        finance_guard = reply.delivery_guard

        def recheck() -> None:
            if finance_guard is not None:
                finance_guard()
            self._check_current_read(documents[0])

        reply.delivery_guard = recheck
        return reply

    def _travel_evidence(self, request: Request, client: str) -> Response:
        """SCR-05: owner only. What was read from documents is withheld if the Documents grant or the owner goes before delivery."""
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if self._travel_evidence_port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("TravelEvidenceRequest", body, "1.1")
        result, current = self._travel_evidence_port(body)
        reply = self._owner_reply(client, result, "TravelEvidence")
        owner = reply.delivery_guard

        def recheck() -> None:
            if owner is not None:
                owner()
            self._check_current_read(current)

        reply.delivery_guard = recheck
        return reply

    def _connected_portfolio(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query or request.body:
            raise CoreError("invalid_request")
        if self._connected_portfolio_port is None:
            raise CoreError("not_found")

        def owner_active() -> bool:
            return self._active_local_owner(client)

        result, current = self._connected_portfolio_port(owner_active)
        reply = self._reply(200, result, "ConnectedPortfolio", "1.1")
        still_connected = current()
        if not owner_active():
            raise CoreError("forbidden")
        if not still_connected:
            return self._reply(200, {"status": "not_permitted"}, "ConnectedPortfolio", "1.1")
        reply.delivery_guard = lambda: self._check_current_read(current)
        return reply

    def _write_finance_entry(self, request: Request, client: str, *, remove: bool) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._finance_entry is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        if not remove and isinstance(body, dict) and "original_id" in body:  # UC-L23: a duplicate confirmation on the entry route
            validate("OwnerFinanceDuplicate", body, "1.1")
            return self._restricted_entry_reply(client, MONEY_DOMAIN, body, "OwnerFinanceDuplicateReceipt", self._finance_entry)
        validate("OwnerFinanceRemoval" if remove else "OwnerFinanceEntry", body, "1.1")
        return self._restricted_entry_reply(client, MONEY_DOMAIN, body, "OwnerFinanceReceipt", self._finance_entry, created=None if remove else _added_finance)

    def _subject_export_route(self, request: Request, client: str) -> Response:
        """GDPR Art. 15 and 20: the owner's whole Health and Finance record set, written as one sealed file. Owner only (anyone else gets not_found). The access-log
        line is written before the file, and a read that cannot be logged writes nothing. It needs no approval: it changes no record and sends nothing."""
        if not self._registry.is_owner(client):
            raise CoreError("not_found")
        if request.method != "POST":
            raise CoreError("invalid_request")
        validate("OwnerRecordExport", self._json_body(request), "1.1")
        if self._subject_export is None or self._read_audit is None:
            raise CoreError("not_found")  # the export and its access log are set up together; without the log nothing is written
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        return self._owner_reply(client, self._subject_export(self._read_audit), "OwnerRecordExported")

    def _restricted_erase(self, request: Request, client: str, domain: str) -> Response:
        """GDPR Art. 17: permanent erasure of one owner Finance or Health record. Owner only (anyone else gets not_found). Without an approval_id the
        answer is needs_approval and nothing is erased; with the owner's approval of exactly this id it is erased once, through the Action Gateway.
        Erasure needs no live grant: it reads no content, and it must work after a grant is withdrawn."""
        if not self._registry.is_owner(client):
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        validate("OwnerRecordErase", body, "1.1")
        if self._ops is None:
            raise CoreError("not_found")  # the Action Gateway is set up with the edits store; without it nothing can be approved
        record_id, approval = body["id"], body.get("approval_id")
        key = f"erase-{domain}-{approval}" if approval is not None else f"erase-{domain}-{secrets.token_hex(16)}"
        outcome = self._ops.act(f"{domain}.erase", {"id": record_id}, key, approval, owner_active=lambda: self._active_local_owner(client))
        if outcome["status"] == "done":
            return self._owner_reply(client, {"id": record_id, "status": "erased"}, "OwnerRecordErased")
        if outcome["status"] == "needs_approval":
            return self._owner_reply(client, outcome, "ActionOutcome")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        raise CoreError("conflict")  # refused by the handler (an unknown or already erased id): nothing changed, and the gateway reports no finer code

    def _bank_statement_import(self, request: Request, client: str) -> Response:
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._bank_statement is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("OwnerBankStatementImport", body, "1.1")
        return self._restricted_entry_reply(client, MONEY_DOMAIN, body, "OwnerBankStatementReceipt", self._bank_statement, created=_added_statement)

    def _owner_health_export(self, request: Request, client: str) -> Response:
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._health_entry is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("OwnerAppleHealthExport", body, "1.1")
        return self._health_entry_reply(client, {"health_export": body}, "OwnerAppleHealthReceipt")

    def _owner_healthkit_import(self, request: Request, client: str) -> Response:
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._health_entry is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("OwnerHealthKitSamples", body, "1.1")
        return self._health_entry_reply(client, {"healthkit": body}, "OwnerHealthKitReceipt")

    def _owner_health_entry(self, request: Request, client: str, *, csv_import: bool) -> Response:
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._health_entry is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        schema = "OwnerHealthCSV" if csv_import else "OwnerHealthReading"
        validate(schema, body, "1.1")
        return self._health_entry_reply(client, body, schema + "Receipt", created=_added_health)

    def _household(self, request: Request, path: str, client: str) -> Response:
        """UC-065 / UC-066: read or change one owner workspace. Owner only; nothing is sent, bought or booked from here."""
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port, (name, contract) = self._household_port, HOUSEHOLD[path]
        if port is None:
            raise CoreError("not_found")
        if request.method not in {"GET", "POST"}:
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if request.method == "GET":
            return self._owner_reply(client, port.read(name), contract)
        body = self._json_body(request)
        validate(contract + "Change", body, "1.1")
        return self._owner_reply(client, port.change(name, body, lambda: self._active_local_owner(client)), contract)

    def _wellness_plan(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._health_entry is None:
            raise CoreError("not_found")
        if request.method not in {"GET", "POST"}:
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        draft = None
        if request.method == "POST":
            draft = self._json_body(request)
            validate("OwnerWellnessPlan", draft, "1.1")
        return self._health_entry_reply(client, {"wellness_plan": draft}, "OwnerWellnessPlan")

    def _health_goals(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method not in {"GET", "POST"}:
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = None
        if request.method == "POST":
            body = self._json_body(request)
            validate("HealthGoalsRequest", body, "1.1")
        return self._health_entry_reply(client, {"goals": body}, "HealthGoals")

    def _medication_log(self, request: Request, client: str, *, remove: bool) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._health_entry is None:
            raise CoreError("not_found")
        if request.method == "GET" and not remove:
            try:
                params = parse_qs(urlsplit(request.target).query, keep_blank_values=True, max_num_fields=2)
            except ValueError:
                raise CoreError("invalid_request") from None
            before = params.get("before", [])
            if params and (set(params) != {"before"} or len(before) != 1 or re.fullmatch(r"[A-Za-z0-9._-]{8,120}", before[0]) is None):
                raise CoreError("invalid_request")
            query = None if not before else {"before": before[0]}
            return self._restricted_entry_reply(client, HEALTH_DOMAIN, {"medication_log": query}, "OwnerMedicationLog", self._health_entry, read=True)
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        validate("OwnerMedicationRemoval" if remove else "OwnerMedicationEntry", body, "1.1")
        return self._health_entry_reply(client, {"medication_log": body}, "OwnerMedicationReceipt")

    def _health_entry_reply(self, client: str, body: dict[str, Any], contract: str, *, created: Callable[[dict[str, Any]], bool] | None = None) -> Response:
        return self._restricted_entry_reply(client, HEALTH_DOMAIN, body, contract, self._health_entry, created=created)

    def _restricted_entry_reply(
        self,
        client: str,
        domain: str,
        body: dict[str, Any],
        contract: str,
        operate: Callable[[dict[str, Any], str, Callable[[], bool]], dict[str, Any]] | None,
        read: bool = False,
        created: Callable[[dict[str, Any]], bool] | None = None,
    ) -> Response:
        """Both private records and writes stay within the original owner and exact source grant. `read` marks a route that only reads: it is logged. `created`
        tells whether the write added something new: that answers 201, while a replay or an update answers 200."""
        if operate is None:
            raise CoreError("not_found")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        grant = self._restricted_grant(domain)
        if grant is None:
            raise CoreError("source_denied")

        def owner_active() -> bool:
            return self._active_local_owner(client)

        result = operate(body, grant, owner_active)
        if read:
            self._audit_read(domain, contract, count_of(result))  # fail closed: a read that cannot be logged is not served
        reply = self._reply(201 if created is not None and created(result) else 200, result, contract, "1.1")
        if self._restricted_grant(domain) != grant:
            raise CoreError("source_denied")
        if not owner_active():
            raise CoreError("forbidden")

        def still_granted() -> bool:  # R10: a withdrawn grant or owner between serialization and the transport refuses the bytes
            return owner_active() and self._restricted_grant(domain) == grant

        reply.delivery_guard = lambda: self._check_current_read(still_granted)
        return reply

    def _host_pressure_report(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if self._host_pressure is None:
            raise CoreError("not_found")
        value = self._json_body(request)
        validate("HostPressure", value, "1.1")
        return self._reply(200, self._host_pressure(value["pressure"]), "HostPressure", "1.1")

    def _diagnostic_status(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._diagnostics is None:
            raise CoreError("not_found")
        return self._reply(200, self._diagnostics(), "DiagnosticChecks", "1.1")

    def _weather(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        body = {"status": "not_configured"} if self._weather_port is None else self._weather_port()
        return self._reply(200, body, "WeatherStatus", "1.1")

    def _sources(self, request: Request, client: str) -> Response:
        """GET /v1/sources: the owner, or the owner's enrolled unrevoked paired phone. A revoked or unknown client is refused."""
        if request.method != "GET":
            raise _method_error(request)
        if not self._owner_or_paired(client):
            raise CoreError("forbidden")
        if self._sources_status is None:
            raise CoreError("not_found")
        return self._reply(200, self._sources_status(), "SourcesList", "1.1")

    def _shopping_purchase_preview(self, request: Request, client: str) -> Response:
        return self._quote_preview(request, client, shopping=True)

    def _travel_booking_preview(self, request: Request, client: str) -> Response:
        return self._quote_preview(request, client, shopping=False)

    def _quote_preview(self, request: Request, client: str, *, shopping: bool) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        port = self._connectors
        if port is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("BookingPreviewRequest", body, "1.1")  # both read-only previews accept only a quote ID
        connector = "shopping" if shopping else "travel"
        contract = "PurchasePreview" if shopping else "BookingPreview"
        preview = port.shopping_purchase_preview if shopping else port.travel_booking_preview
        return self._linked_report(
            client,
            port,
            connector,
            contract,
            lambda: preview(body["quote_id"], self._clock),
            {"status": "unavailable"},
        )

    def _trip_compare(self, request: Request, client: str) -> Response:
        """Local quote math only. Nothing is retained, independently verified or booked."""
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._service.compare_trips(request.body), "TripCompareResponse", "1.1")

    def _wall_time(self, request: Request, client: str) -> Response:
        """A read-only local-time preview. A repeated minute never selects a default."""
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        body = self._json_body(request)
        validate("WallTimeRequest", body, "1.1")
        result = self._service.wall_time(body["local_minute"], body["time_zone"])
        return self._reply(200, result, "WallTimeResponse", "1.1")

    def _records(self, request: Request, domain: str, client: str) -> Response:
        if self._ops is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        owner = self._registry.is_owner(client)
        if domain in ("admin", "projects", "commitments", "groceries") and not owner:
            raise CoreError("forbidden")  # private correspondence or draft evidence
        try:
            query = parse_qs(urlsplit(request.target).query, keep_blank_values=True, max_num_fields=1)
        except ValueError:
            raise CoreError("invalid_request") from None
        if set(query) - {"cursor"}:
            raise CoreError("invalid_request")
        cursor = query["cursor"][0] if "cursor" in query else None
        listed = self._ops.records(domain, cursor)
        private_fields = {"inventory": INVENTORY_OWNER_FIELDS, "travel": TRAVEL_OWNER_FIELDS}.get(domain, ())
        if private_fields and not owner:
            for row in listed["records"]:
                for field in private_fields:
                    row["fields"].pop(field, None)
        return self._deliver_active_read(self._reply(200, listed, "RecordList", "1.1"), client)

    def _finance_month_evidence(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("FinanceMonthEvidenceRequest", body, "1.1")
        return self._restricted_summary(client, MONEY_DOMAIN, "FinanceMonthEvidence", lambda: self._service.finance_month_evidence(body))

    def _finance_archive(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("FinanceArchiveRequest", body, "1.1")
        return self._restricted_summary(client, MONEY_DOMAIN, "FinanceArchivePage", lambda: self._service.finance_archive(body))

    def _finance(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if not self._owner_or_paired(client):
            raise CoreError("forbidden")
        return self._restricted_summary(client, MONEY_DOMAIN, "FinanceSummary", self._service.finance_summary, paired=True)

    def _health(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if not self._owner_or_paired(client):
            raise CoreError("forbidden")
        query = urlsplit(request.target).query
        periods = {"": None, "days=7": 7, "days=30": 30, "days=90": 90}
        if query not in periods:
            raise CoreError("invalid_request")
        return self._restricted_summary(client, HEALTH_DOMAIN, "HealthSummary", lambda: self._service.health_summary(periods[query]), paired=True)

    def _health_history(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("HealthHistoryRequest", body, "1.1")
        return self._restricted_summary(client, HEALTH_DOMAIN, "HealthHistoryPage", lambda: self._service.health_history(body))

    def _health_original(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("HealthOriginalRequest", body, "1.1")
        return self._restricted_summary(client, HEALTH_DOMAIN, "HealthOriginal", lambda: self._service.health_original(body["record_id"]))

    def _audit_read(self, domain: str, route: str, count: int) -> None:
        """One line in the owner's access log for a Finance or Health read: domain, route label and item count, never a value."""
        if self._read_audit is not None:
            self._read_audit(domain, route, count)

    def _restricted_summary(self, client: str, domain: str, contract: str, load: Callable[[], dict[str, Any]], *, paired: bool = False) -> Response:
        if not self._owner_check(client, paired):
            raise CoreError("forbidden")
        grant = self._restricted_grant(domain)
        summary = load()
        self._audit_read(domain, contract, count_of(summary))  # fail closed: a read that cannot be logged is not served
        reply = self._reply(200, summary, contract, "1.1")
        status_only = summary == {"state": "denied"}  # a denied evidence lookup has no contents to withhold

        def recheck() -> None:
            if not status_only and (self._restricted_grant(domain) != grant or (grant is None and summary.get("state") != "denied")):
                raise CoreError("source_denied")
            if not self._owner_check(client, paired):
                raise CoreError("forbidden")

        recheck()
        reply.delivery_guard = recheck
        return reply

    def _web_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's allowed hosts and one public text page. Owner client only; the page comes back as untrusted data with its provenance."""
        web = self._web
        if web is None:
            raise CoreError("not_found")

        def owner_active() -> bool:
            return self._active_local_owner(client)

        if not owner_active():
            raise CoreError("forbidden")
        if path == "/v1/web/hosts":
            if request.method == "GET":
                return self._owner_reply(client, web.hosts(), "WebHosts")
            if request.method != "POST":
                raise _method_error(request)
            body = self._json_body(request)
            validate("WebHostRequest", body, "1.1")
            return self._owner_reply(client, web.add(body["host"], owner_active=owner_active), "WebHosts")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        if path == "/v1/web/hosts/remove":
            validate("WebHostRequest", body, "1.1")
            return self._owner_reply(client, web.remove(body["host"], owner_active=owner_active), "WebHosts")
        if path.startswith("/v1/web/wikipedia/"):
            return self._wikipedia(request, client, web, path, body)
        validate("WebReadRequest" if path == "/v1/web/feed" else "WebPageReadRequest", body, "1.1")
        generation = web.permission_generation()

        def current() -> bool:
            return owner_active() and web.permission_generation() == generation

        as_feed = path == "/v1/web/feed"
        result = web.read(body["url"], as_feed=as_feed, outline=body.get("include_form_outline", False), request_active=current)
        reply = self._reply(200, result, "NewsFilePreview" if as_feed else "ResearchResult", "1.1")
        reply.delivery_guard = lambda: self._check_current_read(current)
        reply.delivery_guard()
        return self._deliver_active_read(reply, client)

    def _wikipedia(self, request: Request, client: str, web: WebPort, path: str, body: dict[str, Any]) -> Response:
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        stopping = path == "/v1/web/wikipedia/stop"
        validate("WikipediaStopRequest" if stopping else "WikipediaSearchRequest", body, "1.1")
        if stopping:
            return self._owner_reply(client, web.stop_wikipedia(client, body["request_id"]), "WikipediaStopResult")
        generation = web.permission_generation()

        def authorized() -> bool:
            return self._active_local_owner(client) and web.permission_generation() == generation

        result, active = web.search_wikipedia(client, body["request_id"], body["query"], authorized)
        reply = self._reply(200, result, "ResearchResult", "1.1")
        reply.delivery_guard = lambda: self._check_current_read(active)
        reply.delivery_guard()
        return self._deliver_active_read(reply, client)

    @staticmethod
    def _check_current_read(current: Callable[[], bool]) -> None:
        if not current():
            raise CoreError("forbidden")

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
        if not self._owner_check(client, True):
            raise CoreError("forbidden")
        if self._connectors is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        return self._owner_reply(client, self._connectors.listing(), "ConnectorList", paired=True)

    def _first_offline_answer(self, request: Request, client: str) -> Response:
        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        port = self._offline_sample
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query or len(request.body) > MAX_OFFLINE_SAMPLE_BODY:
            raise CoreError("invalid_request")
        validate("OfflineSampleRequest", self._json_body(request), "1.1")
        reply = self._owner_reply(client, port(current), "OfflineSampleEvidence")
        reply.delivery_guard = lambda: self._check_current_read(current)
        reply.delivery_guard()
        return reply

    def _chat_plan_lookups(self, request: Request, client: str) -> Response:
        """CHAT-01: the local model's lookup plan for one Ask. The body names the permitted sources; no source content is accepted or read."""

        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        port = self._chat_plan
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query or len(request.body) > MAX_PICKED_TEXT_BODY:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("ChatPlanRequest", body, "1.1")
        reply = self._owner_reply(client, port(body["question"], tuple(body["sources"]), current), "ChatPlanResult")
        reply.delivery_guard = lambda: self._check_current_read(current)
        reply.delivery_guard()
        return reply

    def _picked_text_evidence(self, request: Request, client: str) -> Response:
        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        port = self._picked_text_answer
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query or len(request.body) > MAX_PICKED_TEXT_BODY:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("PickedTextQuestion", body, "1.1")
        earlier = body.get("follow_up_of")
        turns = () if earlier is None else self._service.conversation_turns(earlier, client)
        try:
            result = port(body["text"], body["original_sha256"], body["question"], current, **({"turns": turns} if turns else {}))
        except UnicodeError:
            raise CoreError("invalid_request") from None
        reply = self._owner_reply(client, result, "DirectMailEvidence")
        reply.delivery_guard = lambda: self._check_current_read(current)
        reply.delivery_guard()
        return reply

    def _restricted_domain_ask(self, request: Request, client: str) -> Response:
        def owner_current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(owner_current)
        port = self._restricted_domain_answer
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query or len(request.body) > MAX_RESTRICTED_DOMAIN_BODY:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("RestrictedDomainQuestion", body, "1.1")
        result, grant_current = port(body, owner_current)
        picked = body.get("record_ids")
        self._audit_read(body["domain"], "RestrictedDomainQuestion", len(picked) if picked is not None else len(body.get("lines", [])))

        def delivery_guard() -> None:
            self._check_current_read(owner_current)
            if not grant_current():
                raise CoreError("source_denied")
            self._check_current_read(owner_current)

        reply = self._owner_reply(client, result, "AnswerEnvelope")
        reply.delivery_guard = delivery_guard
        delivery_guard()
        return reply

    def _picked_domain_evidence(self, request: Request, client: str) -> Response:
        def owner_current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(owner_current)
        port = self._reviewed_domain_ask
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query or len(request.body) > MAX_PICKED_TEXT_BODY:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("PickedDomainQuestion", body, "1.1")
        try:
            result, exact_current = port(body, owner_current)
        except UnicodeError:
            raise CoreError("invalid_request") from None

        def delivery_guard() -> None:
            self._check_current_read(owner_current)
            if not exact_current():
                raise CoreError("source_denied")
            self._check_current_read(owner_current)

        reply = self._owner_reply(client, result, "PickedDomainEvidence")
        reply.delivery_guard = delivery_guard
        delivery_guard()
        return reply

    def _direct_mail_request(self, request: Request, provider: str, operation: str, client: str) -> Response:
        mail_type, attachment_type = load_rules().mail_index_source, load_rules().attachment_type
        reads_mail = operation in {"search", "preview", "ask", "compare", "ask-with-domain", "attachments"}
        mail_grant = self._restricted_grant(mail_type) if reads_mail else None
        if reads_mail and mail_grant is None:
            raise CoreError("source_denied")
        if operation == "attachments" and self._restricted_grant(attachment_type) is None:
            raise CoreError("source_denied")

        def current() -> bool:
            return self._active_local_owner(client) and (mail_grant is None or self._restricted_grant(mail_type) == mail_grant)

        self._check_current_read(current)
        port = self._direct_mail
        if port is None:
            raise CoreError("not_found")
        limit = 80_000 if operation in {"compare", "ask-with-domain"} else 3_072
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query or len(request.body) > limit:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        shape = {
            "search": "DirectMailSearch",
            "preview": "DirectMailPreview",
            "ask": "DirectMailQuestion",
            "compare": "DirectMailCompare",
            "ask-with-domain": "ProviderDomainQuestion",
            "attachments": "DirectMailAttachmentRequest",
        }
        req = shape.get(operation, "DirectMailEmpty")
        validate(req, body, "1.1")
        try:
            result, valid = port.request(client, provider, operation, body, current)
        except (OSError, ValueError, RecursionError) as error:
            self._check_current_read(current)
            reason = str(error)
            if reason == "invalid_mail_search":
                raise CoreError("invalid_request") from None
            if reason in {"mail_provider_unavailable", "mail_provider_result_unavailable"}:
                raise CoreError("network_unavailable") from None
            raise CoreError("conflict") from None
        schema = {
            "begin": "DirectMailAuthorization",
            "search": "DirectMailMatches",
            "preview": "DirectMailOriginal",
            "ask": "DirectMailEvidence",
            "compare": "DirectMailPairedEvidence",
            "ask-with-domain": "ProviderDomainEvidence",
            "attachments": "DirectMailAttachmentResult",
        }
        reply = self._owner_reply(client, result, schema.get(operation, "DirectMailState"))
        reply.delivery_guard = lambda: self._check_current_read(valid)
        reply.delivery_guard()
        return reply

    def _adapter_route(self, request: Request, path: str, client: str) -> Response:
        """CON-01: the adapter list, the declaration, and one step (verify, approve, install) of one declared adapter. Anything else is not found."""
        step = ADAPTER_STEP.fullmatch(path)
        if step is not None:
            return self._adapter_step(request, step.group(1), step.group(2), client)
        if path != ADAPTERS:
            raise CoreError("not_found")
        return self._adapter_list_or_declare(request, client)

    def _adapter_list_or_declare(self, request: Request, client: str) -> Response:
        """CON-01: the owner lists the registered MCP adapters or declares one. A model or a paired device cannot declare one: the owner check refuses it first."""
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._adapters
        if port is None:
            raise CoreError("not_found")
        if request.method == "GET":
            return self._owner_reply(client, port.listing(), "McpAdapterList")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        validate("McpAdapterDeclaration", body, "1.1")
        return self._owner_reply(client, port.declare(body), "McpAdapterState")

    def _adapter_step(self, request: Request, name: str, step: str, client: str) -> Response:
        """CON-01: verify one declared adapter (one tools/list probe, nothing stored), approve the exact checked digest, or install an approved one."""
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._adapters
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if step == "verify":
            body = self._json_body(request)
            validate("McpAdapterCheck", body, "1.1")
            return self._owner_reply(client, port.verify(name, body["address"], body["token"]), "McpAdapterVerdict")
        if step == "approve":
            body = self._json_body(request)
            validate("McpAdapterApproval", body, "1.1")
            return self._owner_reply(client, port.approve(name, body["digest"]), "McpAdapterState")
        return self._owner_reply(client, port.install(name), "McpAdapterState")

    def _connector_move(self, request: Request, connector_id: str, move: str, client: str) -> Response:
        """Connect, check or disconnect one integration. Credentials are never echoed or logged."""
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._connectors
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)

        def owner_active() -> bool:
            return self._active_local_owner(client)

        if move == "connect":
            body = self._json_body(request)
            validate("ConnectRequest", body, "1.1")
            done = port.link(connector_id, body["fields"], owner_active=owner_active, reads=body.get("permitted_reads"), writes=body.get("permitted_writes"))
        else:
            operation = port.check if move == "check" else port.unlink
            done = operation(connector_id, owner_active=owner_active)
        return self._owner_reply(client, done, "ConnectorState")

    def _connector_custody(self, request: Request, move: str, client: str) -> Response:
        """Owner-selected files only. The passphrase and token never become a response or journal entry."""

        def owner_active() -> bool:
            return self._active_local_owner(client)

        if not owner_active():
            raise CoreError("forbidden")
        port = self._connectors
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        request_contract = {
            "protect": "ProtectConnectionRequest",
            "inspect": "InspectProtectedConnectionRequest",
            "reconnect": "ReconnectProtectedConnectionRequest",
        }[move]
        validate(request_contract, body, "1.1")
        path = Path(body["path"])
        phrase = body["passphrase"]
        if move == "protect":
            saved = port.protect_connection(body["connector"], path, phrase, owner_active=owner_active)
            return self._owner_reply(client, saved, "ProtectedConnectionReceipt")
        if move == "inspect":
            preview = port.preview_protected_connection(path, phrase, owner_active=owner_active)
            response = self._owner_reply(client, preview, "ProtectedConnectionReceipt")
            response.delivery_guard = lambda: self._check_current_read(owner_active)
            return response
        reconnected = port.reconnect_protected_connection(path, phrase, body["review_sha256"], body["address"], owner_active=owner_active)
        return self._owner_reply(client, reconnected, "ConnectorState")

    def _reveal_file(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if self._reveal_source is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("RevealDocumentRequest", body, "1.1")
        path = self._reveal_source(body["task_id"], body["citation_index"], body["expected_version"])
        return self._deliver_active_read(self._reply(200, {"path": path}, "RevealDocumentResult", "1.1"), client)

    def _attention_original(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if self._attention_source is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("AttentionSourceRequest", body, "1.1")
        return self._owner_reply(client, self._attention_source(body["record_id"], body["key"]), "AttentionSourceResult")

    def _record_document_route(self, request: Request, client: str) -> Response:
        def owner_active() -> bool:
            return self._active_local_owner(client)

        if not owner_active():
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if self._record_document is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("RecordDocumentRequest", body, "1.1")
        return self._owner_reply(client, self._record_document(body, owner_active), "RecordDocumentResult")

    def _local_calendar_targets(self, request: Request, client: str) -> Response:
        def owner_active() -> bool:
            return self._active_local_owner(client)

        if not owner_active():
            raise CoreError("forbidden")
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query or request.body:
            raise CoreError("invalid_request")
        if self._native_calendar_targets is None:
            raise CoreError("not_found")
        cards = self._native_calendar_targets(owner_active)
        response = self._owner_reply(client, cards, "LocalCalendarTargets")
        response.delivery_guard = lambda: self._check_current_read(lambda: owner_active() and self._restricted_grant("calendar") == cards["grant"])
        return response

    def _calendar_windows(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if self._calendar_plan is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("CalendarWindowsRequest", body, "1.1")
        return self._deliver_active_read(self._reply(200, self._calendar_plan(body), "CalendarWindowsPreview", "1.1"), client)

    def _practice_route(self, request: Request, client: str) -> Response:
        """UC-064: one ephemeral owner practice, no durable tasks, source search or external action."""

        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        if request.method not in ("GET", "POST"):
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request) if request.method == "POST" else None
        if body is not None:
            validate("PracticeRequest", body, "1.1")
        result, valid = self._service.practice(client, body, current)
        reply = self._owner_reply(client, result, "PracticeState")
        reply.delivery_guard = lambda: self._check_current_read(lambda: current() and valid())
        reply.delivery_guard()
        return reply

    def _task_plan_route(self, request: Request, client: str) -> Response:
        """UC-061 / UC-062: the local model's checked plan for the owner's browser or desktop task."""

        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        if self._task_plan is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("OwnerTaskPlanRequest", body, "1.1")
        reply = self._owner_reply(client, self._task_plan(body), "OwnerTaskPlan")
        reply.delivery_guard = lambda: self._check_current_read(current)
        reply.delivery_guard()
        return reply

    def _goal_list(self, request: Request, client: str) -> Response:
        """UC-051: the owner's goals with their progress and evidence, read now under the current grants."""
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if self._goals is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        return self._owner_reply(client, self._goals.listing(_list_cursor(request)), "GoalList")

    def _goal_write(self, request: Request, client: str, *, change: bool) -> Response:
        """UC-051: save one goal, or make one change to its plan at the version the owner saw. Correcting, expiring and deleting the goal are the memory routes."""

        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        if self._goals is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("GoalChangeRequest" if change else "GoalSaveRequest", body, "1.1")
        if change:
            return self._owner_reply(client, self._goals.change(body, client, current), "Goal")
        return self._owner_reply(client, self._goals.create(body, current), "Goal", status=201)

    def _fact_proposal(self, request: Request, client: str, *, decide: bool) -> Response:
        """PRD-P05: propose one fact from the owner's feedback, or carry out the owner's decision on it. A proposal by itself saves nothing."""

        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        port = self._fact_proposals
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("FactProposalDecision" if decide else "FactProposalRequest", body, "1.1")
        if decide:
            return self._owner_reply(client, port.settle(client, body, current), "FactProposalOutcome")
        return self._owner_reply(client, port.propose(client, body, current), "FactProposal", status=201)

    def _learning_route(self, request: Request, client: str, *, feedback: bool) -> Response:
        """Continuous Intelligence: owner-only content-free outcome signals and aggregate workflow learning."""

        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        port = self._learning
        if port is None:
            raise CoreError("not_found")
        if feedback:
            if request.method != "POST" or urlsplit(request.target).query:
                raise _method_error(request) if request.method != "POST" else CoreError("invalid_request")
            body = self._json_body(request)
            validate("LearningFeedbackRequest", body, "1.1")
            result = port.observe(body["workflow"], body["strategy"], body["signal"], current)
            return self._owner_reply(client, result, "LearningFeedbackReceipt", status=201)
        if request.method != "GET":
            raise _method_error(request)
        query = parse_qs(urlsplit(request.target).query, keep_blank_values=True, strict_parsing=True)
        if set(query) - {"workflow"} or any(len(values) != 1 for values in query.values()):
            raise CoreError("invalid_request")
        workflow = query.get("workflow", [None])[0]
        return self._owner_reply(client, port.report(workflow), "LearningReport")

    def _learning_recommendation(self, request: Request, client: str) -> Response:
        """Return a confidence-qualified workflow recommendation without applying it."""
        self._check_current_read(lambda: self._active_local_owner(client))
        if self._learning is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        query = parse_qs(urlsplit(request.target).query, keep_blank_values=True, strict_parsing=True)
        if set(query) != {"workflow"} or len(query["workflow"]) != 1:
            raise CoreError("invalid_request")
        recommendation = self._learning.recommend(query["workflow"][0])
        return self._owner_reply(client, {"recommendation": recommendation}, "LearningRecommendationResult")

    def _goal_preview(self, request: Request, client: str) -> Response:
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if len(request.body) > _MAX_GOAL_PREVIEW_BYTES or urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("GoalPreviewRequest", body, "1.1")
        goal = body["goal"].strip()
        if not goal:
            raise CoreError("invalid_request")

        def current() -> bool:
            return self._active_local_owner(client)

        self._check_current_read(current)
        if too_vague(goal) and "document_text" not in body:
            # UC-004: ask one essential question before any source is read; nothing is planned or read
            reply = self._reply(
                200,
                {"category": "general", "status": "needs_clarification", "clarification": "outcome_needed", "steps": [], "sources": []},
                "GoalPreviewResult",
                "1.1",
            )
            reply.delivery_guard = lambda: self._check_current_read(current)
            reply.delivery_guard()
            return reply
        if "document_text" in body:
            photo = (body["photo_text"], body["photo_sha256"]) if "photo_text" in body else None
            result, valid = self._service.goal_preview_reviewed_file(
                goal,
                body["source_scope"],
                (body["document_text"], body["document_sha256"]),
                owner=client,
                still_owner=current,
                finance_grant_id=body.get("finance_grant_id"),
                reviewed_photo=photo,
            )
        else:
            result, valid = self._service.goal_preview(goal, body["source_scope"], owner=client, still_owner=current)
        reply = self._reply(200, result, "GoalPreviewResult", "1.1")
        reply.delivery_guard = lambda: self._check_current_read(valid)
        reply.delivery_guard()
        return reply

    def _space_items(self, request: Request, path: str, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._workspace is None:
            raise CoreError("not_found")
        query = urlsplit(request.target).query
        if request.method == "GET" and path == "/v1/spaces/items":
            try:
                params = parse_qs(query, keep_blank_values=True, max_num_fields=1, strict_parsing=True)
            except ValueError:
                raise CoreError("invalid_request") from None
            spaces = params.get("space", [])
            if set(params) != {"space"} or len(spaces) != 1:
                raise CoreError("invalid_request")
            result = self._workspace.list(spaces[0])
            return self._deliver_active_read(self._reply(200, result, "SpaceItems", "1.1"), client)
        if request.method != "POST":
            raise _method_error(request)
        if query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        if path == "/v1/spaces/items":
            validate("SpaceItemRequest", body, "1.1")
            return self._reply(200, self._workspace.save(body), "SpaceItemSaved", "1.1")
        if path == "/v1/spaces/record":
            validate("SpaceRecordRequest", body, "1.1")
            item = self._workspace.preview_record(body["space"], body["reference"], body["version"])
            return self._deliver_active_read(self._reply(200, item, "SpaceRecordPreview", "1.1"), client)
        validate("SpaceItemReference", body, "1.1")
        if path == "/v1/spaces/open":
            item = self._workspace.open(body["space"], body["item_id"])
            return self._deliver_active_read(self._reply(200, item, "SpaceItem", "1.1"), client)
        return self._reply(200, self._workspace.remove(body["space"], body["item_id"]), "SpaceItemRemoved", "1.1")

    def _github_issues(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        port = self._connectors
        if port is None:
            raise CoreError("not_found")
        return self._linked_report(
            client,
            port,
            "github_work",
            "GitHubIssueReport",
            port.github_issues,
            {"state": "unavailable", "repository": None, "issues": [], "more": False},
        )

    def _selected_mail_attachment_access(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        operation = self._mail_attachment_access
        if operation is None or self._selected_attachments is None:
            raise CoreError("not_found")
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if request.method == "GET" and not request.body:
            value = None
        elif request.method == "POST":
            body = self._json_body(request)
            validate("MailAttachmentAccessChange", body, "1.1")
            value = body["enabled"]
        elif request.method not in ("GET", "POST"):
            raise _method_error(request)
        else:
            raise CoreError("invalid_request")
        return self._owner_reply(client, operation(value, lambda: self._active_local_owner(client)), "MailAttachmentAccess")

    def _attachment_review(self, request: Request, path: str, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._selected_attachments
        if port is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        operation, request_contract, response_contract = ATTACHMENT_REVIEW[path]
        body = self._json_body(request)
        validate(request_contract, body, "1.1")
        result = port.request(operation, client, body, lambda: self._active_local_owner(client))
        response = self._reply(200, result, response_contract, "1.1")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if operation not in {"close", "mailbox_close"}:
            ticket = result.get("ticket") if operation in {"begin", "mailbox_begin"} else body.get("ticket")
            if not isinstance(ticket, str):
                raise CoreError("source_denied")

            def recheck() -> None:
                if not port.may_deliver(client, ticket):
                    raise CoreError("source_denied")

            recheck()
            response.delivery_guard = recheck
        return self._deliver_active_read(response, client)

    def _work_projects(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._connectors
        if port is None:
            raise CoreError("not_found")
        return self._linked_report(
            client,
            port,
            "work",
            "ConnectedWorkProjects",
            port.work_projects,
            {"state": "unavailable", "projects": [], "more": False},
        )

    def _home_schedule(self, request: Request, client: str, *, stop: bool = False) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        schedule = self._heating_schedule
        if schedule is None:
            raise CoreError("not_found")
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if request.method == "GET" and not stop and not request.body:
            value = schedule.status()
        elif request.method == "POST":
            body = self._json_body(request)
            validate("HeatingScheduleStop" if stop else "HeatingScheduleArm", body, "1.1")
            value = schedule.stop(body["program_id"], owner=client) if stop else schedule.arm(body, owner=client)
        elif request.method not in ("GET", "POST"):
            raise _method_error(request)
        else:
            raise CoreError("invalid_request")
        return self._owner_reply(client, value, "HeatingScheduleStatus")

    def _home_devices(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        port = self._connectors
        if port is None:
            raise CoreError("not_found")
        return self._linked_report(
            client,
            port,
            "home",
            "HomeDevicesResponse",
            port.home_device_state,
            {"state": "unavailable", "devices": []},
        )

    def _home_energy(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if not self._owner_check(client, True):
            raise CoreError("forbidden")
        port = self._connectors
        if port is None:
            raise CoreError("not_found")
        change_at = self._home_change_at(request.target)

        def load() -> dict[str, Any]:
            return port.home_energy() if change_at is None else port.home_energy(change_at)

        return self._linked_report(
            client,
            port,
            "home",
            "HomeEnergyResponse",
            load,
            {"status": "unavailable", "summary": None},
            paired=True,
        )

    def _linked_report(
        self,
        client: str,
        port: ConnectorsPort,
        connector: str,
        contract: str,
        load: Callable[[], dict[str, Any]],
        unavailable: dict[str, Any],
        *,
        paired: bool = False,
    ) -> Response:
        if not self._owner_check(client, paired):
            raise CoreError("forbidden")
        binding = port.watcher_binding(connector)
        result = load()
        reply = self._reply(200, result, contract, "1.1")
        current = port.watcher_binding(connector)
        if not self._owner_check(client, paired):
            raise CoreError("forbidden")
        positive = result.get("state") == "available" or result.get("status") in ("available", "reported_offer")
        if current != binding or (binding is None and positive):
            return self._reply(200, unavailable, contract, "1.1")

        def still_bound() -> bool:  # R10: a disconnect between serialization and the transport delivers the unavailable report, never the stale one
            return self._owner_check(client, paired) and port.watcher_binding(connector) == binding

        reply.delivery_guard = lambda: self._check_current_read(still_bound)
        reply.delivery_error = lambda _code: self._reply(200, unavailable, contract, "1.1")
        return reply

    def _home_change_at(self, target: str) -> datetime | None:
        query = urlsplit(target).query
        if not query:
            return None
        values = query.removeprefix("change_at=")
        if not query.startswith("change_at=") or not re.fullmatch(r"[0-9]{1,10}", values):
            raise CoreError("invalid_request")
        change_at = datetime.fromtimestamp(int(values), UTC)
        if change_at > self._clock():
            raise CoreError("invalid_request")
        return change_at

    def _capability_list(self, request: Request, client: str) -> Response:
        """What Atlas can do now, computed by the Core from its real parts (UC-032). Owner client only."""
        if self._capabilities is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        result = self._capabilities()
        port = self._selected_attachments
        if port is not None and port.available(lambda: self._active_local_owner(client)):
            review_features = [
                {"id": feature, "kind": "feature", "state": "available", "asks_first": False}
                for feature in ("selected_mail_attachment_review", "selected_mail_attachment_search", "mailbox_attachment_search")
            ]
            if port.answer_available():
                review_features.append({"id": "mailbox_attachment_ask", "kind": "feature", "state": "available", "asks_first": False})
            result = result | {"capabilities": [*result["capabilities"], *review_features]}
        reply = self._reply(200, result, "CapabilityList", "1.1")
        return self._deliver_active_read(reply, client)

    def _notification_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's kept notifications: list, read, dismiss or set category (UC-L25)."""
        port = self._notifications
        if port is None:
            raise CoreError("not_found")

        def owner_active() -> bool:
            return self._active_local_owner(client)

        if not owner_active():
            raise CoreError("forbidden")
        if path == "/v1/notifications":
            if request.method != "GET":
                raise _method_error(request)
            result = port.listing()
        elif request.method == "POST":
            result = self._change_kept_notification(request, path, port, owner_active)
        elif request.method not in ("GET", "POST"):
            raise _method_error(request)
        else:
            raise CoreError("invalid_request")
        reply = self._reply(200, result, "NotificationList", "1.1")
        still_visible = port.listing() == result
        if not owner_active():
            raise CoreError("forbidden")
        if not still_visible:
            raise CoreError("conflict")
        return reply

    def _change_kept_notification(
        self,
        request: Request,
        path: str,
        port: NotificationsPort,
        owner_active: Callable[[], bool],
    ) -> dict[str, Any]:
        body = self._json_body(request)
        if path == "/v1/notifications/preferences":
            validate("NotificationPreference", body, "1.1")
            return port.set_category(body["category"], body["on"], owner_active=owner_active)
        validate("NotificationRequest", body, "1.1")
        operation = port.read if path == "/v1/notifications/read" else port.dismiss
        return operation(body["notification_id"], owner_active=owner_active)

    def _changes_route(self, request: Request, path: str, client: str) -> Response:
        """Only the current owner can read or advance the exact reviewed changes snapshot (UC-005)."""
        port = self._changes
        if port is None:
            raise CoreError("not_found")
        if request.method != ("GET" if path == CHANGES else "POST"):
            raise _method_error(request)

        def owner_active() -> bool:
            return self._active_local_owner(client)

        if not owner_active():
            raise CoreError("forbidden")
        grants_current = port.authorization_snapshot()
        if path == CHANGES:
            reply = self._reply(200, port.summary(), "ChangeSummary", "1.1")
        else:
            body = self._json_body(request)
            if path == CHANGES_PAGE:
                validate("ChangePageRequest", body, "1.1")
                reply = self._reply(200, port.page(body["cursor"]), "ChangePage", "1.1")
            else:
                validate("ChangeSeenRequest", body, "1.1")
                result = port.seen(
                    body["through_seq"],
                    body["sources_digest"],
                    body.get("seen_receipt"),
                    owner_active=owner_active,
                    grants_current=grants_current,
                )
                reply = self._reply(200, result, "ChangeSummary", "1.1")
        if not grants_current():
            raise CoreError("conflict")
        if not owner_active():
            raise CoreError("forbidden")
        return reply

    def _review(self, request: Request, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if not self._owner_or_paired(client):
            raise CoreError("forbidden")
        result = self._service.review(None if self._ops is None else self._ops.attention, owner=client, still_owner=lambda: self._owner_or_paired(client))
        return self._deliver_active_read(self._reply(200, result, "ReviewResult", "1.1"), client)

    def _conversations(self, request: Request, path: str, client: str) -> Response:
        """The owner's conversation history: search (or list, with an empty query) and change one entry. An enrolled OWNER client only, refused before the store is read; the
        question text in a search is never logged or echoed in an error."""
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        body = self._json_body(request)
        if path == CONVERSATIONS_SEARCH:
            validate("ConversationSearch", body, "1.1")
            return self._reply(200, self._service.conversations(body["query"], body["view"]), "ConversationList", "1.1")
        validate("ConversationChange", body, "1.1")
        if body["change"] == "delete":
            return self._delete_conversation(client, body["task_id"], body.get("approval_id"))
        if "approval_id" in body:  # pin and archive never prompt, so they take no approval
            raise CoreError("invalid_request")
        return self._reply(200, self._service.change_conversation(body["task_id"], body["change"]), "ConversationChanged", "1.1")

    def _delete_conversation(self, client: str, task_id: str, approval: str | None) -> Response:
        """PRD 4.4 category 3: a deleted conversation cannot be restored. Without an approval_id the answer is needs_approval and nothing is deleted;
        with the owner's approval of exactly this task id it is deleted once, through the Action Gateway."""
        self._service.require_deletable(task_id)
        if self._ops is None:
            raise CoreError("not_found")  # no Action Gateway: nothing can be approved, so nothing is deleted
        key = f"convdel-{approval}" if approval is not None else f"convdel-{secrets.token_hex(16)}"
        outcome = self._ops.act("conversation.erase", {"task_id": task_id}, key, approval, owner_active=lambda: self._active_local_owner(client))
        if outcome["status"] == "done":
            return self._owner_reply(client, outcome["result"], "ConversationChanged")
        if outcome["status"] == "needs_approval":
            return self._owner_reply(client, outcome, "ActionOutcome")
        raise CoreError("conflict" if self._active_local_owner(client) else "forbidden")

    def _attention(self, request: Request, client: str) -> Response:
        if self._ops is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        try:
            query = parse_qs(urlsplit(request.target).query, keep_blank_values=True, max_num_fields=1)
            if set(query) - {"paperwork_zone"}:
                raise ValueError
            zone = query["paperwork_zone"][0] if "paperwork_zone" in query else None
            if zone is not None and (len(zone) > PAPERWORK_ZONE_MAX or not re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", zone)):
                raise ValueError
            today = self._clock().astimezone(ZoneInfo(zone)).date() if zone is not None else None
        except (ValueError, ZoneInfoNotFoundError):
            raise CoreError("invalid_request") from None
        result = self._ops.attention()
        if self._obligations is not None and (found := self._obligations()):
            combined = found + result["items"]
            result["items"] = combined[:ATTENTION_ITEMS]
            result["more"] = bool(result["more"]) or len(combined) > ATTENTION_ITEMS  # items past the bound are said so, as the operations branch does
        if today is not None and (counts := self._ops.paperwork_deadlines(today)) is not None:
            result["paperwork"] = counts
        return self._owner_reply(client, result, "AttentionList")

    def _access_history(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._consent is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        return self._reply(200, self._consent.recent_access_changes(), "SourceAccessHistory", "1.1")

    def _photo_timeline(self, request: Request, client: str) -> Response:
        if not self._owner_or_paired(client):
            raise CoreError("forbidden")
        if self._photo_timeline_port is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        try:
            params = parse_qs(urlsplit(request.target).query, keep_blank_values=True, max_num_fields=5, strict_parsing=True)
        except ValueError:
            raise CoreError("invalid_request") from None
        allowed = {
            "month": r"[0-9]{4}-(?:0[1-9]|1[0-2])",
            "kind": r"(?:photo|video)",
            "favourite": r"true",
            "at": r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",
            "item": r"p[0-9a-f]{24}",
            "cursor": r"(?:0|[1-9][0-9]{0,3}):[a-f0-9]{64}",
        }
        if {"item", "cursor"} <= set(params) or any(
            key not in allowed or len(values) != 1 or not re.fullmatch(allowed[key], values[0]) for key, values in params.items()
        ):
            raise CoreError("invalid_request")
        month = params.get("month", [""])[0]
        if month.startswith("0000-") or month == "9999-12":
            raise CoreError("invalid_request")
        stamp = params.get("at", [""])[0]
        if stamp:
            try:
                second = datetime.fromisoformat(stamp)
            except ValueError:
                raise CoreError("invalid_request") from None
            if "item" not in params or "cursor" in params or second.year == date.max.year or (month and month != stamp[:7]):
                raise CoreError("invalid_request")
        result = self._photo_timeline_port({key: values[0] for key, values in params.items()})
        return self._deliver_active_read(self._reply(200, result, "PhotoTimeline", "1.1"), client)

    def _queue_index_rebuild(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._index_rebuild is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        validate("IndexRebuildRequest", body, "1.1")
        return self._reply(200, self._index_rebuild(body["source_type"]), "IndexRebuildReceipt", "1.1")

    def _desktop_session(self, request: Request, client: str) -> Response:
        """DSK-01: the owner's bounded desktop session. GET shows its state; POST turns it on for chosen windows or stops it. Owner only."""
        if self._desktop is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method == "GET":
            return self._reply(200, self._desktop.status(), "DesktopSessionStatus", "1.1")
        if request.method != "POST":
            raise _method_error(request)
        value = self._json_body(request)
        validate("DesktopSessionRequest", value, "1.1")
        try:
            if value["action"] in ("stop", "pause", "resume"):
                if set(value) != {"action"}:
                    raise CoreError("invalid_request")
                state = getattr(self._desktop, value["action"])()
            else:
                if "windows" not in value or "ttl_seconds" not in value:
                    raise CoreError("invalid_request")
                state = self._desktop.enable(value["windows"], value["ttl_seconds"])
        except ValueError:
            raise CoreError("invalid_request") from None
        return self._reply(200, state, "DesktopSessionStatus", "1.1")

    def _desktop_windows(self, request: Request, client: str) -> Response:
        """DSK-01: the open app windows, titles only, for the owner to choose from. Read on request; nothing is kept. Owner only."""
        if self._desktop is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "GET":
            raise _method_error(request)
        return self._reply(200, self._desktop.open_windows(), "DesktopWindowList", "1.1")

    def _storage_status(self, request: Request, client: str) -> Response:
        """What Atlas holds by category, the free space, the pressure level and what Atlas does about it (UC-044, UC-L24). Owner client only."""
        if self._storage is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        return self._reply(200, self._storage(), "StorageStatus", "1.1")

    def _library(self, request: Request, client: str) -> Response:
        if request.method != "POST":
            raise _method_error(request)
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("LibrarySearchRequest", body, "1.1")
        if not self._registry.is_owner(client) and not self._service.device_may_ask(body["scope"]):
            raise CoreError("source_denied")  # the same device ceiling a question has, before the policy, the index or any source is touched
        scope = body["scope"]

        def withheld() -> Response:
            coverage = [{"source_type": name, "total": 0, "searched": 0, "complete": False} for name in sorted(set(scope))]
            return self._reply(200, {"state": "partial_no_results", "results": [], "coverage": coverage}, "LibraryResult", "1.1")

        return self._reply_under_sources(
            scope,
            client,
            lambda: self._reply(200, self._service.library_search(body["query"], scope), "LibraryResult", "1.1"),
            changed=withheld,
        )

    def _found(self, request: Request, task_id: str, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        self._task_access(client, task_id)  # the owner, or the device that asked it; anyone else is told it does not exist
        return self._reply_under_sources(
            self._service.get(task_id)["source_scope"], client, lambda: self._reply(200, self._service.search_only(task_id), "SearchOnlyResult", "1.1")
        )

    def _work(self, request: Request, task_id: str, client: str) -> Response:
        if request.method != "GET":
            raise _method_error(request)
        if not self._active_local_owner(client):  # it names the owner's own items, so a paired device is not told
            raise CoreError("not_found")
        return self._reply_under_sources(
            self._service.get(task_id)["source_scope"], client, lambda: self._reply(200, self._service.work(task_id), "TaskWork", "1.1")
        )

    def _handoff_device_reply(self, client: str, report: dict[str, Any], contract: str, current: Callable[[], bool]) -> Response:
        reply = self._reply(200, report, contract, "1.1")
        live = current()
        if self._closing.is_set() or not self._registry.is_active(client) or self._registry.is_owner(client):
            raise CoreError("not_found")
        if not live:
            if contract == "HandoffList":
                return self._reply(200, {"handoffs": [], "more": False}, contract, "1.1")
            raise CoreError("not_found")
        return reply

    def _handoff_route(self, request: Request, path: str, client: str) -> Response:
        administrative = path in (HANDOFF_SHARE, HANDOFF_REVOKE)
        if administrative != self._registry.is_owner(client) or self._closing.is_set():
            raise CoreError("forbidden" if administrative else "not_found")
        if path == HANDOFF_LIST:
            if request.method != "GET":
                raise _method_error(request)
            report, current = self._service.handoff_list(client)
            return self._handoff_device_reply(client, report, "HandoffList", current)
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        validate({HANDOFF_SHARE: "HandoffShare", HANDOFF_CONTROL: "HandoffControl"}.get(path, "HandoffTask"), body, "1.1")
        task_id = body["task_id"]
        if path == HANDOFF_CONTROL:
            return self._handoff_control(client, body)
        if path == HANDOFF_SHARE:
            return self._share_handoff(client, task_id, body["device_id"], control=body.get("control", False))
        if path == HANDOFF_REVOKE:
            result = self._service.revoke_handoff(task_id, owner_active=lambda: self._active_local_owner(client))
            return self._owner_reply(client, result, "HandoffRevoked")
        report, current = self._service.handoff_read(task_id, client)
        return self._handoff_device_reply(client, report, "HandoffRead", current)

    def _share_handoff(self, client: str, task_id: str, device: str, *, control: bool = False) -> Response:
        def authorized() -> bool:
            return self._active_local_owner(client) and self._registry.is_active(device) and not self._registry.is_owner(device)

        if not authorized():
            raise CoreError("not_found")
        creator = self._service.creator(task_id)
        if creator is not None and creator != client:
            raise CoreError("not_found")
        result = self._service.create_handoff(task_id, device, authorized=authorized, control=control)
        return self._owner_reply(client, result, "HandoffShared", status=201)

    def _handoff_control(self, client: str, body: dict[str, Any]) -> Response:
        """UC-033: stop, pause, resume and the exact approval workflow for the one task the owner shared with control. Every operation is
        checked against the live share (expiry, revocation, source grants, the owner and the device) before and at the effect. An approval is
        bound to the payload shown, granted once, and the step runs under the key it was planned with, so two clients can never run it twice."""
        task_id, operation = body["task_id"], body["operation"]
        owner, shared = self._service.handoff_controlled(task_id, client)

        def current() -> bool:
            return shared() and self._registry.is_active(client) and self._active_local_owner(owner)

        if not current():
            raise CoreError("not_found")
        extra: dict[str, Any] = {}
        if operation == "stop":
            if self._service.get(task_id)["state"] not in TERMINAL:
                self._service.cancel(task_id)
        elif operation in ("pause", "resume"):
            self._service.set_agent_paused(task_id, owner, paused=operation == "pause")
        elif operation != "status":
            extra = self._handoff_decision(task_id, operation, body, current)
        record, paused, steps = self._service.shared_progress(task_id)
        report = {"task_id": task_id, "state": record["state"], "paused": paused, "steps": steps, **extra}
        return self._handoff_device_reply(client, report, "HandoffControlResult", current)

    def _handoff_decision(self, task_id: str, operation: str, body: dict[str, Any], current: Callable[[], bool]) -> dict[str, Any]:
        _, _, steps = self._service.shared_progress(task_id)
        approval = body.get("approval_id")
        index = next((i for i, step in enumerate(steps) if step["state"] == "held" and step.get("approval_id") == approval), None)
        if self._ops is None or approval is None or index is None:
            raise CoreError("not_found")  # only a step of this task that is still waiting can be reviewed or decided
        review = self._ops.review_approval(approval)
        shown = [review["action"], review["outcome"].get("exact_payload")]
        digest = hashlib.sha256(json.dumps(shown, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if operation == "review":
            return {"review": review, "digest": digest}
        if body.get("digest") != digest:
            raise CoreError("conflict")  # decided on what was shown, or not at all
        if operation == "decline":
            return {"declined": bool(self._ops.decline(approval)["declined"])}
        if not self._ops.approve(approval, owner_active=current)["granted"]:
            return {"granted": False}
        key = f"{AGENT_PREFIX}{task_id}-{index}"
        outcome = self._ops.act(review["action"], review["outcome"]["exact_payload"], key, approval, owner_active=current)
        return {"granted": True, "outcome": outcome}

    def _pair(self, request: Request) -> Response:
        if self._devices is None:
            raise CoreError("not_found")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("PairRequest", body, "1.1")
        return self._reply(201, self._devices.pair(body), "PairResult", "1.1")

    def _device_route(self, request: Request, path: str, client: str) -> Response:
        if self._devices is None:
            raise CoreError("not_found")
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/devices":
            if request.method != "GET":
                raise _method_error(request)
            return self._reply(200, self._devices.listing(), "DeviceList", "1.1")
        if request.method != "POST":
            raise _method_error(request)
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
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/app/updates":
            if request.method != "GET":
                raise _method_error(request)
            return self._owner_reply(client, self._updates.status(), "UpdateStatus")
        if request.method != "POST":
            raise _method_error(request)
        try:
            if path == "/v1/app/updates/rollback":
                return self._owner_reply(client, self._updates.rollback(owner_active=lambda: self._active_local_owner(client)), "UpdateResult")
            try:
                body = json.loads(request.body)
            except ValueError:
                raise CoreError("invalid_request") from None
            if path == "/v1/app/updates/locate":
                validate("UpdateLocateRequest", body, "1.1")
                return self._owner_reply(client, self._updates.verify_selected_app(body["version"]), "UpdateResult")
            validate("UpdateInstallRequest", body, "1.1")
            result = self._updates.install_from(Path(body["folder"]), owner_active=lambda: self._active_local_owner(client))
            return self._owner_reply(client, result, "UpdateResult")
        except UpdateError as e:  # Keep a refusal or uncertain commit in the typed result.
            return self._owner_reply(client, {"installed": None, "restart_needed": False, "refused": e.code}, "UpdateResult")

    def _backup_route(self, request: Request, path: str, client: str) -> Response:
        """Backups: their status, the owner's destination, schedule and retention, and a backup or verification now. An enrolled OWNER client only; every answer is the status (a refused
        destination carries its code and changes nothing)."""
        if self._backups is None:
            raise CoreError("not_found")

        def owner_active() -> bool:
            return self._active_local_owner(client)

        if not owner_active():
            raise CoreError("forbidden")
        if path == "/v1/backup":
            if request.method != "GET":
                raise _method_error(request)
            return self._owner_reply(client, self._backups.status(), "BackupStatus")
        if request.method != "POST":
            raise _method_error(request)
        if path == "/v1/backup/settings":
            try:
                body = json.loads(request.body)
            except ValueError:
                raise CoreError("invalid_request") from None
            validate("BackupSettingsRequest", body, "1.1")
            settings = self._backups.configure(body, owner_active=owner_active)
            return self._owner_reply(client, settings, "BackupStatus")
        run = self._backups.backup_now if path == "/v1/backup/run" else self._backups.verify_now
        return self._owner_reply(client, run(owner_active=owner_active), "BackupStatus")

    def _briefing_route(self, request: Request, path: str, client: str) -> Response:
        """Read the latest briefing or set the current owner's local schedule."""
        briefing = self._briefing
        if briefing is None:
            raise CoreError("not_found")

        def owner_active() -> bool:
            return self._owner_or_paired(client)

        if not owner_active():
            raise CoreError("forbidden")
        current = self._briefing_authority()
        if path == "/v1/briefing":
            if request.method != "GET":
                raise _method_error(request)
            result, contract = briefing.view(), "Briefing"
        elif request.method == "POST":
            body = self._json_body(request)
            if path == "/v1/briefing/priority-mail":
                if self._briefing_mail_mark is None:
                    raise CoreError("not_found")
                validate("BriefingPriorityMailRequest", body, "1.1")
                if not owner_active():
                    raise CoreError("forbidden")
                result, contract = self._briefing_mail_mark(body["source_id"], body["include"], owner_active), "BriefingPriorityMailResult"
            else:
                validate("BriefingScheduleRequest", body, "1.1")
                result, contract = briefing.set_schedule(body, owner_active=owner_active), "Briefing"
        else:
            raise _method_error(request) if request.method not in ("GET", "POST") else CoreError("invalid_request")
        reply = self._reply(200, result, contract, "1.1")
        still_authorized = current()
        if not owner_active():
            raise CoreError("forbidden")
        if not still_authorized:
            raise CoreError("conflict")
        reply.delivery_guard = lambda: self._check_current_read(lambda: owner_active() and current())  # R10: no briefing after withdrawal
        return reply

    def _watcher_route(self, request: Request, path: str, client: str) -> Response:
        """The source watchers (UC-038): each one's state, cadence, budget and changes seen (GET), or pausing, resuming and setting one (POST). Owner client only."""
        if self._watchers is None:
            raise CoreError("not_found")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/watchers":
            if request.method != "GET":
                raise _method_error(request)
            return self._owner_reply(client, self._watchers.listing(), "WatcherList")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        validate("WatcherSettings", body, "1.1")
        result = self._watchers.configure(body, owner_active=lambda: self._active_local_owner(client))
        return self._owner_reply(client, result, "WatcherList")

    def _invoice_monitor_route(self, request: Request, client: str) -> Response:
        """Owner-reviewed plan settings and current receipt on the signed local Core."""
        port = self._invoice_monitor
        if port is None:
            raise CoreError("not_found")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.target == "/v1/invoice-monitor/settings" and request.method == "POST":
            body = self._json_body(request)
            validate("InvoiceMonitorSettings", body, "1.1")
            port.configure(body, client, lambda: self._active_local_owner(client))
        elif request.method != "GET":
            raise _method_error(request)
        elif request.target != "/v1/invoice-monitor":
            raise CoreError("invalid_request")
        data, current = port.view()
        reply = self._owner_reply(client, data, "InvoiceMonitorView")
        reply.delivery_guard = lambda: self._check_current_read(lambda: self._active_local_owner(client) and current())
        reply.delivery_guard()
        return reply

    def _place_route(self, request: Request, path: str, client: str) -> Response:
        """UC-037: the place reminders (GET), one owner change, or one browser position (POST). Owner client only; no position is kept."""
        if self._places is None or self._place_fix is None:
            raise CoreError("not_found")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != ("GET" if path == "/v1/location-triggers" else "POST"):
            raise _method_error(request)
        if path.endswith("/settings"):
            body = self._json_body(request)
            validate("LocationTriggerSettings", body, "1.1")
            self._places.configure(body, owner_active=lambda: self._active_local_owner(client))
        elif path.endswith("/fix"):
            body = self._json_body(request)
            validate("LocationFix", body, "1.1")
            self._place_fix(body)
        return self._owner_reply(client, self._places.status(), "LocationTriggerList")

    def _standalone_public_search(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        validate("StandaloneResearchRequest", body, "1.1")
        same_provider = self._service.public_search_binding()

        def current() -> bool:
            return self._active_local_owner(client) and same_provider()

        result = self._service.public_only_search(body["query"], request_active=current)
        response = self._reply(200, result, "ResearchResult", "1.1")
        response.delivery_guard = lambda: self._check_current_read(current)
        response.delivery_guard()
        return self._deliver_active_read(response, client)

    def _active_local_owner(self, client: str) -> bool:
        return not self._closing.is_set() and self._registry.is_owner(client)

    def _owner_or_paired(self, client: str) -> bool:
        """PAIR-OWNER (27 Dec 2026): the owner's own enrolled, unrevoked paired device acts as the owner on the routes that opt in. An unknown or revoked client is refused."""
        return self._active_local_owner(client) or (not self._closing.is_set() and self._devices is not None and self._devices.is_paired_owner_device(client))

    def _owner_check(self, client: str, paired: bool) -> bool:
        """The owner check of a route: the owner's client, or with `paired`, the owner's paired device too (see `_owner_or_paired`)."""
        return self._owner_or_paired(client) if paired else self._active_local_owner(client)

    def _owner_reply(self, client: str, result: dict[str, Any], contract: str, *, status: int = 200, paired: bool = False) -> Response:
        reply = self._reply(status, result, contract, "1.1")
        if not self._owner_check(client, paired):
            raise CoreError("forbidden")
        # R10: the owner is checked again at the transport, after serialization, so a revocation before the bytes are sent refuses them.
        reply.delivery_guard = lambda: self._check_current_read(lambda: self._owner_check(client, paired))
        return reply

    def _research_settings(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method == "GET" and self._research_settings_port is not None:
            return self._reply(200, self._research_settings_port(), "PublicResearchSettings", "1.1")
        if request.method == "POST" and self._set_research_settings_port is not None and self._research_settings_port is not None:
            body = self._json_body(request)
            validate("SetPublicResearchSettings", body, "1.1")
            if "chat_internet" in body:  # the chat switch only: the public-search template is left as it is
                if self._set_chat_internet_port is None:
                    raise CoreError("not_found")
                self._set_chat_internet_port(body["chat_internet"])
                if "template" not in body:
                    return self._reply(200, self._research_settings_port(), "PublicResearchSettings", "1.1")
            return self._reply(200, self._set_research_settings_port(body["template"]), "PublicResearchSettings", "1.1")
        raise CoreError("not_found")

    def _account_review(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        port = self._account_review_port
        if port is None:
            raise CoreError("not_found")
        hold = None
        if request.method == "POST":
            body = self._json_body(request)
            validate("AccountReviewRequest", body, "1.1")
            hold = body["hold"]
        elif request.method != "GET":
            raise _method_error(request)
        return self._reply(200, port(hold), "AccountReviewState", "1.1")

    def _memory_privacy_preview(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if self._memory is None:
            raise CoreError("not_found")
        body = self._json_body(request)
        validate("MemoryPrivacyPreviewRequest", body, "1.1")
        return self._owner_reply(client, self._memory.privacy_matches(body["source_id"]), "MemoryPrivacyPreview")

    def _read_memory_search(self, memory: MemoryPort, body: dict[str, Any], client: str) -> Response:
        if "task_id" in body:
            return self._task_memory_context(memory, body, client)
        if body.get("current_only") and not body["query"].strip():
            raise CoreError("invalid_request")
        return self._owner_reply(client, _memory_search(memory, body), "MemoryList")

    def _task_memory_context(self, memory: MemoryPort, body: dict[str, Any], client: str) -> Response:
        if (
            not body.get("current_only")
            or not body.get("context_preview")
            or body.get("exact_topic")
            or body["query"]
            or "source_id" in body
            or "category" in body
            or body.get("settings_page")
            or "cursor" in body
        ):
            raise CoreError("invalid_request")
        task = body["task_id"]
        empty: dict[str, Any] = {"items": [], "truncated": False}
        objective = self._service.context_objective(task)
        found = memory.context_preview(objective, accepted_task=True) if objective and not self._service.is_temporary(body["task_id"]) else empty
        # The task and the memory have independent authorization; do not retain or attach the lookup to the task.
        if objective is not None and objective != self._service.context_objective(task):
            found = empty
        return self._owner_reply(client, found, "MemoryList")

    def _occasion_route(self, request: Request, path: str, client: str) -> Response:
        """UC-024: the owner records dates and preferences, lists open commitments and drafts, reschedules, discards drafts and closes one-offs.
        Owner only; the rules are in occasions.py behind the port. Nothing here sends a message."""
        port = self._occasions
        if port is None:
            raise CoreError("not_found")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        scoped = getattr(port, "for_owner", None)  # R10 (UC-024): each write is checked against the owner when it is made
        if scoped is not None:
            port = scoped(lambda: self._active_local_owner(client))
        if request.method == "GET":
            return self._occasion_read(request, path, client, port)
        if request.method != "POST":
            raise _method_error(request)
        return self._occasion_write(self._json_body(request), path, client, port)

    def _occasion_read(self, request: Request, path: str, client: str, port: OccasionPort) -> Response:
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        if path == OCCASIONS:
            return self._owner_reply(client, port.listing(), "OccasionList")
        if path == OCCASION_DRAFTS:
            return self._owner_reply(client, port.drafts(), "OccasionDraftList")
        if path == OCCASION_PREFERENCES:
            return self._owner_reply(client, port.preferences(), "OccasionPreferenceList")
        raise CoreError("invalid_request")

    def _occasion_write(self, body: dict[str, Any], path: str, client: str, port: OccasionPort) -> Response:
        if path == OCCASION_HELD_REPAIR:
            return self._occasion_held_repair(body, client, port)
        if path in (OCCASION_DATE, OCCASION_PREFERENCE, OCCASION_DONE, OCCASION_RESCHEDULE):
            return self._occasion_record_write(body, path, client, port)
        return self._occasion_draft_write(body, path, client, port)

    def _occasion_held_repair(self, body: dict[str, Any], client: str, port: OccasionPort) -> Response:
        """R14: the owner repairs a held occasion record in place. The port must offer repair_held; one that does not answers not_found, never a 500."""
        self._occasion_owner_before_write(client)
        validate("OccasionHeldRepairRequest", body, "1.1")
        if not isinstance(port, HeldRepairPort):
            raise CoreError("not_found")
        repaired = port.repair_held(
            body["memory_id"], body["expected_version"], body["person"], body["kind"], _iso_date(body["on"]), yearly=body.get("yearly", True)
        )
        return self._owner_reply(client, repaired, "OccasionRescheduled")

    def _occasion_owner_before_write(self, client: str) -> None:
        """Owner authority is checked again immediately before each occasion write, so a revocation during the request
        refuses the write (R10 finding: a revoked request could save a birthday before its 403)."""
        if not self._active_local_owner(client):
            raise CoreError("forbidden")

    def _occasion_record_write(self, body: dict[str, Any], path: str, client: str, port: OccasionPort) -> Response:
        self._occasion_owner_before_write(client)
        if path == OCCASION_DATE:
            validate("OccasionDateRequest", body, "1.1")
            on = _iso_date(body["on"])
            made = port.remember_date(body["person"], body["kind"], on, yearly=body.get("yearly", True))
            return self._owner_reply(client, made, "MemoryRecord", status=201)
        if path == OCCASION_PREFERENCE:
            validate("OccasionPreferenceRequest", body, "1.1")
            return self._owner_reply(client, port.remember_preference(body["person"], body["preference"]), "MemoryRecord", status=201)
        if path == OCCASION_RESCHEDULE:
            validate("OccasionRescheduleRequest", body, "1.1")
            return self._owner_reply(client, port.reschedule(body["memory_id"], _iso_date(body["on"]), body["expected_version"]), "OccasionRescheduled")
        validate("OccasionDoneRequest", _without_approval(body), "1.1")
        memory_id = body["memory_id"]
        if port.erases_on_done(memory_id):  # PRD-4-09: a one-off's memory is erased
            return self._occasion_erasure(body, client, memory_id, lambda result: {"memory_id": memory_id, "closed": True}, "OccasionDone")
        return self._owner_reply(client, port.mark_done(memory_id), "OccasionDone")

    def _occasion_erasure(self, body: dict[str, Any], client: str, memory_id: str, finish: Callable[[dict[str, Any]], dict[str, Any]], schema: str) -> Response:
        """An occasion that erases memory goes through the memory.erase gate, like a memory delete: held without an approval_id."""
        return self._erase_through_gate(client, [memory_id], None, body.get("approval_id"), "occ", finish, schema)

    def _occasion_draft_write(self, body: dict[str, Any], path: str, client: str, port: OccasionPort) -> Response:
        self._occasion_owner_before_write(client)
        if path == OCCASION_DRAFT:
            validate("OccasionDraftRequest", body, "1.1")
            made = port.prepare_draft(body["memory_id"], body["to"], body["subject"], body["body"])
            return self._owner_reply(client, made, "OccasionDraft", status=201)
        if path == OCCASION_DRAFT_EDIT:
            validate("OccasionDraftEditRequest", body, "1.1")
            return self._owner_reply(client, port.edit_draft(body["draft_id"], body["to"], body["subject"], body["body"]), "OccasionDraftDetail")
        if path == OCCASION_DRAFT_OPEN:
            validate("OccasionDraftOpenRequest", body, "1.1")
            return self._owner_reply(client, port.open_draft(body["draft_id"]), "OccasionDraftDetail")
        if path == OCCASION_DISCARD:
            validate("OccasionDraftDiscardRequest", body, "1.1")
            return self._owner_reply(client, port.discard_draft(body["draft_id"]), "OccasionDraftDiscard")
        if path == OCCASION_HELD_DISCARD:
            validate("OccasionHeldDiscardRequest", _without_approval(body), "1.1")
            memory_id = body["memory_id"]
            if port.erases_on_discard(memory_id):  # PRD-4-09: a held record's memory is erased
                finish = lambda result: {"memory_id": memory_id, "discarded": memory_id in result.get("deleted", [])}  # noqa: E731
                return self._occasion_erasure(body, client, memory_id, finish, "OccasionHeldDiscard")
            return self._owner_reply(client, port.discard_held(memory_id), "OccasionHeldDiscard")
        raise CoreError("invalid_request")

    def _memory_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's governed memory (UC-006, UC-028, UC-L20): remember, search, correct, set expiry, delete and the deletion audit. An enrolled OWNER client only, refused
        before the body or the store is read (a paired member device is never told what Atlas remembers). Memory text is never logged or echoed in an error."""
        memory = self._memory
        if memory is None:
            raise CoreError("not_found")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if path == "/v1/memory/deletions":
            if request.method != "GET":
                raise _method_error(request)
            return self._owner_reply(client, memory.deletions(_list_cursor(request)), "MemoryDeletionList")
        if request.method != "POST":
            raise _method_error(request)
        body = self._json_body(request)
        if path == "/v1/memory/search":
            validate("MemorySearchRequest", body, "1.1")
            return self._read_memory_search(memory, body, client)
        if path == "/v1/memory/delete":
            validate("MemoryDeleteRequest", body, "1.1")
            return self._owner_memory_delete(body, client)
        if path == "/v1/memory/remember":
            validate("MemoryRememberRequest", body, "1.1")
            source, cited = self._memory_remember_source(body)
            made = memory.remember(
                body["text"],
                confidence=body.get("confidence", "confirmed"),
                source=source,
                cited=cited,
                expires_at=body.get("expires_at"),
                topic=body.get("topic"),
                category=body.get("category"),
            )
            return self._owner_reply(client, made, "MemoryRecord", status=201)
        if path == "/v1/memory/correct":
            validate("MemoryCorrectRequest", body, "1.1")
            return self._owner_reply(client, memory.correct(body["memory_id"], body["expected_version"], body["text"]), "MemoryRecord")
        validate("MemoryExpiryRequest", body, "1.1")
        result = memory.set_expiry(body["memory_id"], body["expected_version"], body["expires_at"], reviewed=body.get("reviewed_expiry"))
        return self._owner_reply(client, result, "MemoryRecord")

    def _owner_memory_delete(self, body: dict[str, Any], client: str) -> Response:
        """PRD 4.4 category 3: deleting memories is the gateway action memory.erase (irreversible). Without an approval_id the answer is needs_approval and
        nothing is deleted; with the approval, the deletion runs once, bound to the exact memory ids and review. The owner check stays at the route."""
        return self._erase_through_gate(
            client, body["memory_ids"], body.get("review"), body.get("approval_id"), "memdel", lambda result: result, "MemoryDeletionResult"
        )

    def _erase_through_gate(
        self,
        client: str,
        memory_ids: list[str],
        review: dict[str, Any] | None,
        approval: str | None,
        key_prefix: str,
        finish: Callable[[dict[str, Any]], dict[str, Any]],
        schema: str,
    ) -> Response:
        """The one memory.erase gate (PRD 4.4 category 3). Without an approval the answer is needs_approval and nothing is erased; with the
        approval the erase runs once, bound to the exact ids and review, and `finish` shapes the approved receipt for the route."""
        if self._ops is None or self._memory_erase_fault is None:
            raise CoreError("not_found")  # the Action Gateway is set up with the edits store; without it no deletion can be approved
        payload: dict[str, Any] = {"memory_ids": memory_ids}
        if review is not None:
            payload["review"] = review
        # A held request gets a fresh key, so a later request without an approval is never answered from an earlier outcome.
        key = f"{key_prefix}-{approval}" if approval is not None else f"{key_prefix}-{secrets.token_hex(16)}"
        self._memory_erase_fault()  # discard any refusal code left on this thread
        if approval is not None and self._memory is not None:
            # UC-028: the approval is for the facts as they were when held; a fact corrected since then is not erased.
            held = self._erase_versions.get(approval, {})
            if any(held.get(key, version) != version for key, version in self._memory.versions(memory_ids).items()):
                raise CoreError("conflict")
        outcome = self._ops.act("memory.erase", payload, key, approval, owner_active=lambda: self._active_local_owner(client))
        if outcome["status"] == "done":
            return self._owner_reply(client, finish(outcome["result"]), schema)
        if outcome["status"] == "needs_approval":
            if self._memory is not None:
                self._erase_versions[outcome["approval_id"]] = self._memory.versions(memory_ids)
            return self._owner_reply(client, outcome, "ActionOutcome")
        raise CoreError(self._memory_erase_fault() or "conflict")  # the handler's own refusal code keeps its HTTP status

    def _inspect_memory_source(self, request: Request, client: str) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if self._memory is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("MemorySourceRequest", body, "1.1")
        key, version = body["memory_id"], body["version"]
        evidence = self._memory.source_evidence(key, version)
        result = self._service.saved_memory_source(evidence)
        if self._memory.source_evidence(key, version) != evidence:
            raise CoreError("source_denied")
        return self._owner_reply(client, result, "MemorySourcePreview")

    def _memory_remember_source(self, body: dict[str, Any]) -> tuple[dict[str, str] | None, tuple[dict[str, Any], str] | None]:
        reference = body.get("citation")
        if reference is None:
            return body.get("source"), None
        passage, grant = self._service.memory_citation(reference["task_id"], reference["citation_index"], reference["expected_version"])
        evidence = passage["evidence"]
        where = format_passage_location(passage["location"])
        # Keep the exact locator/span even if the display label does not fit the memory contract.
        source = {"source_id": evidence["source_id"]}
        if len(where) <= MAX_MEMORY_LOCATION:
            source["location"] = where
        return source, (evidence, grant)

    def _reversible_policy(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if self._ops is None:
            raise CoreError("not_found")
        if request.method == "GET":
            return self._reply(200, self._ops.reversible_policy(), "ReversibleWritePolicy", "1.1")
        if request.method == "POST":
            body = self._json_body(request)
            validate("ReversibleWritePolicy", body, "1.1")
            return self._reply(200, self._ops.reversible_policy(body["allow_reversible_writes"]), "ReversibleWritePolicy", "1.1")
        raise _method_error(request)

    def _trip_packing_import(self, request: Request, client: str) -> Response:
        """Owner-selected local migration preview; no source is enabled and no record is changed."""
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("TripPackingImportRequest", body, "1.1")
        result = self._service.preview_legacy_packing(body)
        return self._owner_reply(client, result, "TripPackingImportPreview")

    def _travel_workflow(self, request: Request, client: str, *, apply: bool) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if self._ops is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("TravelWorkflowApply" if apply else "TravelWorkflowPreview", body, "1.1")
        result = self._ops.travel_workflow(body, apply=apply, owner_active=lambda: self._active_local_owner(client))
        return self._owner_reply(client, result, "TravelWorkflowResult")

    def _plan_route(self, request: Request, client: str, *, run: bool) -> Response:
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        if self._ops is None:
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if urlsplit(request.target).query:
            raise CoreError("invalid_request")
        body = self._json_body(request)
        validate("ActionPlanRun" if run else "ActionPlanRequest", body, "1.1")
        if not run:
            return self._owner_reply(client, self._ops.plan_preview(body), "ActionPlanPreview")
        result = self._ops.plan_run(body, owner_active=lambda: self._active_local_owner(client))
        return self._owner_reply(client, result, "ActionPlanResult")

    def _approval_queue_route(self, request: Request, client: str, path: str) -> Response:
        paired = path != APPROVAL_HISTORY  # PAIR-OWNER: the pending list and its review; the decision history stays owner-only
        if not self._owner_check(client, paired):
            raise CoreError("forbidden")
        if self._ops is None:
            raise CoreError("not_found")
        listing = path == PENDING_APPROVALS and request.method == "GET" and not request.body
        if urlsplit(request.target).query and not listing:
            raise CoreError("invalid_request")
        if path == APPROVAL_HISTORY and request.method == "POST":
            body = self._json_body(request)
            validate("ApprovalHistoryRequest", body, "1.1")
            return self._owner_reply(client, self._ops.approval_history(body["query"], body.get("cursor")), "ApprovalHistoryPage")
        if path == REVIEW_PENDING_APPROVAL and request.method == "POST":
            body = self._json_body(request)
            validate("PendingApprovalRequest", body, "1.1")
            return self._owner_reply(client, self._ops.review_approval(body["approval_id"]), "PendingApprovalReview", paired=True)
        if listing:
            return self._owner_reply(client, self._ops.pending_approvals(_list_cursor(request)), "PendingApprovalList", paired=True)
        if request.method != ("GET" if path == PENDING_APPROVALS else "POST"):
            raise _method_error(request)
        raise CoreError("invalid_request")

    def _receipt_page(self, request: Request, client: str) -> Response:
        if self._ops is None:
            raise CoreError("not_found")
        if request.method != "GET":
            raise _method_error(request)
        if request.body:
            raise CoreError("invalid_request")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        try:
            query = parse_qs(urlsplit(request.target).query, keep_blank_values=True, max_num_fields=1)
        except ValueError:
            raise CoreError("invalid_request") from None
        if set(query) - {"cursor", "action_id"}:
            raise CoreError("invalid_request")
        cursor = query["cursor"][0] if "cursor" in query else None
        action_id = query["action_id"][0] if "action_id" in query else None
        if action_id is not None and not re.fullmatch(r"[a-f0-9]{16}", action_id):
            raise CoreError("invalid_request")
        return self._owner_reply(client, self._ops.receipt_page(cursor=cursor, action_id=action_id), "ActionReceiptPage")

    def _ops_route(self, request: Request, path: str, client: str) -> Response:
        """The owner's actions (propose, approve, undo, receipts: an enrolled OWNER client only; the origin is always the owner's own request) and a device's sync (any enrolled client; the device is the authenticated client)."""
        if self._ops is None:
            raise CoreError("not_found")
        if path == "/v1/actions/receipts":  # what was done and what can be undone, rebuilt from durable state after a restart
            if request.method != "GET":
                raise _method_error(request)
            if not self._active_local_owner(client):
                raise CoreError("forbidden")
            return self._owner_reply(client, self._ops.receipts(), "ActionReceiptList")
        if request.method != "POST":
            raise _method_error(request)
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        if path == "/v1/sync":
            validate("SyncRequest", body, "1.1")
            return self._reply(200, self._ops.sync(client, body["ops"]), "SyncResult", "1.1")
        approve = path == "/v1/actions/approve"  # PAIR-OWNER: a paired owner device may approve; every other action stays with the owner's client
        if not self._owner_check(client, approve):
            raise CoreError("forbidden")
        if path == "/v1/actions":
            return self._signed_action_request(body, client)
        if approve:
            return self._approval_decision(client, body)
        if path.startswith(("/v1/actions/bulk/", "/v1/actions/workflow/")):
            return self._bulk_route(path, body, client)
        validate("UndoRequest", body, "1.1")
        result = self._ops.undo(body["action_id"], owner_active=lambda: self._active_local_owner(client))
        return self._owner_reply(client, result, "ActionOutcome")

    def _signed_action_request(self, body: dict[str, Any], client: str) -> Response:
        if not (self._ops is not None):
            raise RuntimeError("invariant violated")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        validate("ActionRequest", body, "1.1")
        action, payload = body["action"], body["payload"]
        approval = body.get("approval_id")
        if action == "projects.import_legacy":
            raise CoreError("not_found")  # only the archive-verified entry point can execute this audited action
        if action in {"projects.copy_legacy_review", "projects.copy_legacy_case_review"}:
            if approval is not None:
                raise CoreError("invalid_request")
            copied = self._ops.copy_legacy_project_group(
                payload,
                body["idempotency_key"],
                owner_active=lambda: self._active_local_owner(client),
                library_case=action == "projects.copy_legacy_case_review",
            )
            return self._owner_reply(client, copied, "ActionOutcome")
        if not self._active_local_owner(client):
            raise CoreError("forbidden")
        result = self._ops.act(action, payload, body["idempotency_key"], approval, owner_active=lambda: self._active_local_owner(client))
        return self._owner_reply(client, result, "ActionOutcome")

    def _approval_decision(self, client: str, body: dict[str, Any]) -> Response:
        if not (self._ops is not None):
            raise RuntimeError("invariant violated")
        validate("ApprovalRequest", body, "1.1")
        if body.get("decision") == "decline":
            if not self._active_local_owner(client):
                raise CoreError("forbidden")
            result = self._ops.decline(body["approval_id"])
        else:
            result = self._ops.approve(body["approval_id"], owner_active=lambda: self._owner_or_paired(client))
        return self._owner_reply(client, result, "ApprovalResult", paired=True)

    def _bulk_route(self, path: str, body: Any, client: str) -> Response:
        """Local owner-only preparation and bulk record workflows."""
        if not (self._ops is not None):
            raise RuntimeError("invariant violated")

        def active() -> bool:
            return self._active_local_owner(client)

        if path == "/v1/actions/workflow/preparation/stop":
            validate("PreparationWorkflowStopRequest", body, "1.1")
            return self._owner_reply(client, self._ops.stop_preparation(body["request_key"], owner_active=active), "PreparationWorkflowStopResult")
        if path == "/v1/actions/workflow/preparation":
            validate("PreparationWorkflowRequest", body, "1.1")
            result = self._ops.save_preparation(body, owner_active=active)
            return self._owner_reply(client, result, "PreparationWorkflowResult")
        if path == "/v1/actions/bulk/preview":
            validate("BulkPreviewRequest", body, "1.1")
            return self._owner_reply(client, self._ops.bulk_preview(body, owner=client), "BulkPreview")
        if path == "/v1/actions/bulk/execute":
            validate("BulkExecuteRequest", body, "1.1")
            result = self._ops.bulk_execute(body["preview_id"], body["set_digest"], body["count"], owner=client, owner_active=active)
            return self._owner_reply(client, result, "BulkResult")
        if path == "/v1/actions/bulk/status":
            validate("BulkStatusRequest", body, "1.1")
            return self._owner_reply(client, self._ops.bulk_status(body["bulk_id"]), "BulkStatusResult")
        validate("BulkUndoRequest", body, "1.1")
        return self._owner_reply(client, self._ops.bulk_undo(body["bulk_id"], owner_active=active), "BulkUndoResult")

    def _research(self, request: Request, task_id: str, client: str, version: str) -> Response:
        """Retain the API 1.1 request and refusal shape for older clients; production task research is disabled."""
        if version != "1.1":
            raise CoreError("not_found")
        if request.method != "POST":
            raise _method_error(request)
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        try:
            body = json.loads(request.body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("ResearchRequest", body, "1.1")
        if body["task_id"] != task_id:
            raise CoreError("invalid_request")
        result = self._service.research(task_id, body["query"], request_active=lambda: self._active_local_owner(client))
        return self._owner_reply(client, result, "ResearchResult")

    def _passage(self, method: str, task_id: str, index: int, version: str, *, context: bool = False) -> Response:
        """`/citations/{index}`: API 1.1 only."""
        if version != "1.1":
            raise CoreError("not_found")
        if method != "GET":
            raise CoreError("method_not_allowed")
        return self._reply(200, self._service.passage(task_id, index, context=context), "PassageText", version)

    def _specialist_ask(self, request: Request, client: str) -> Response:
        if not self._registry.is_owner(client):
            raise CoreError("forbidden")
        if request.method != "POST":
            raise _method_error(request)
        return self._create(request.body, "1.1", client, specialists=True)

    def _create(self, body: bytes, version: str, client: str, *, specialists: bool = False) -> Response:
        try:
            request = json.loads(body)
        except ValueError:
            raise CoreError("invalid_request") from None
        validate("TaskRequest", request, version)
        mail_type, attachment_type = load_rules().mail_index_source, load_rules().attachment_type
        sent = request["source_scope"]  # the reply names exactly this: a client refuses a task whose scope is not what it asked for
        if attachment_type in sent and mail_type not in sent:
            if len(sent) == 1:
                raise CoreError("invalid_request")
            request["source_scope"] = [source for source in sent if source != attachment_type]  # attachments are only ever read with their mail
        if (
            self._registry.is_owner(client)
            and mail_type in request["source_scope"]
            and self._mail_attachment_granted is not None
            and self._mail_attachment_granted()
            and attachment_type not in request["source_scope"]
        ):
            request["source_scope"] = sorted([*request["source_scope"], attachment_type])
        if request["idempotency_key"].startswith("highlights-"):
            raise CoreError("invalid_request")  # trusted optional jobs use a separate queue namespace
        if not self._registry.is_owner(client) and not self._service.device_may_ask(request["source_scope"]):
            raise CoreError("source_denied")  # before the policy, the index or any source is touched
        if version == "1.1" and request["idempotency_key"].startswith(AGENT_PREFIX):  # UC-030: an agent run, for the owner only
            if not self._registry.is_owner(client):
                raise CoreError("forbidden")
            specialists = True
        if specialists:
            request["_specialist"] = True  # injected only by the owner-only signed route, after strict validation
        record, created = self._service.submit(request, client)
        outcome = task_outcome_record(record, version)
        if request["source_scope"] != sent:
            outcome = outcome | {"source_scope": sent}
        return self._reply(201 if created else 200, outcome, "TaskRecord", version)

    def _reply(self, status: int, value: dict[str, Any], contract: str, version: str = "1.0") -> Response:
        if self._check:
            validate(contract, value, version)
        return _json(status, value)

    def _events(self, task_id: str, query: dict[str, list[str]], correlation: str, version: str, client: str) -> Response:
        try:
            after = int(query.get("after", ["0"])[0])
        except ValueError:
            raise CoreError("invalid_request") from None
        if after < 0:
            raise CoreError("invalid_request")  # a sequence number is never negative (audit 21 Dec: a negative cursor was accepted)
        follow = query.get("follow", ["1"])[0] if version == "1.1" else "1"
        if follow not in ("0", "1"):
            raise CoreError("invalid_request")
        task = self._service.get(task_id)  # 404 before the stream opens
        self._log.emit("stream.opened", "stream", correlation, count=after)
        headers = {"content-type": SSE, "cache-control": "no-store"}
        if follow == "1":
            return Response(200, headers, stream=self._follow(task_id, after, version, client))

        # follow=0: the events written so far as one complete body, so it is answered at once and a paired device can verify its signature.
        def current() -> Response:
            return Response(200, headers, b"".join(self._follow(task_id, after, version, client, wait=False)))

        return self._reply_under_sources(task["source_scope"], client, current)

    def begin_shutdown(self) -> None:
        """The Core is closing: every open stream ends at its next step (the client resumes with ?after=) so that no handler is reading a store that is about to close."""
        self._closing.set()

    def _bound_event_stream(self, frames: Iterator[bytes], verified: VerifiedClient) -> Iterator[bytes]:
        for_frame = iter(frames)
        while True:
            try:
                with self._registry.bind_request(verified):
                    frame = next(for_frame)
                    if not self._registry.is_active(verified.id):
                        return
            except (StopIteration, CoreError):
                return
            yield frame

    def _follow(self, task_id: str, after: int, version: str, client: str | None = None, *, wait: bool = True) -> Iterator[bytes]:
        """Follow a task's events. Before each event leaves, the stream is still wanted (the Core is not closing; a paired device is still active and still within the device source ceiling) and the event is
        checked once more against the grants as they are now, so a revocation or a withdrawal during an open stream stops delivery at the very next event."""
        deadline = time.monotonic() + FOLLOW_SECONDS
        while not self._closing.is_set():
            if not self._still_entitled(task_id, client):
                return  # on every poll, even when there is nothing to send: an idle stream of a revoked device does not linger until its deadline
            for queued in self._service.events_after(task_id, after, version):
                data = self._stream_frame(task_id, queued)
                if self._closing.is_set() or not self._still_entitled(task_id, client):
                    return
                after = queued["seq"]
                yield data
            if not wait:
                return
            if self._service.get(task_id)["state"] in TERMINAL and not self._service.events_after(task_id, after, version):
                return
            if time.monotonic() > deadline:
                return
            time.sleep(FOLLOW_POLL)

    def _stream_frame(self, task_id: str, queued: dict[str, Any]) -> bytes:
        if queued["type"] not in ("final", "partial_answer"):
            return f"id: {queued['seq']}\ndata: {json.dumps(queued)}\n\n".encode()
        scope = self._service.get(task_id)["source_scope"]
        before = self._service.source_read_stamp(scope)
        event = self._service.guard_delivery(task_id, queued)  # the final answer's source check; draft text is gated by events_after
        data = json.dumps(event)
        if self._service.source_read_stamp(scope) != before:
            safe_event = {"seq": queued["seq"], "task_id": task_id, "type": "error", "error": user_error("source_denied", task_id)}
            data = json.dumps(safe_event)
        return f"id: {queued['seq']}\ndata: {data}\n\n".encode()

    def _still_entitled(self, task_id: str, client: str | None) -> bool:
        """Whether the client that opened the stream may still receive it: unchanged for an owner; for a paired device, only while it is active and the task's sources are still within the device ceiling."""
        if client is None or self._registry.is_owner(client):
            return True
        if not self._registry.is_active(client):
            return False
        allowed = self._service.device_may_ask(self._service.get(task_id)["source_scope"])
        return allowed and self._registry.is_active(client)
