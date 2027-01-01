"""SCR-06: the website's signed link to the Core (API 1.1, over the Core's local Unix socket).

The website never opens the Health, Finance or Travel stores. It asks the Core, through this link, for exactly three paths: the health summary,
the finance summary and a travel comparison. Every other path is refused here before anything is sent. The request is signed with the owner's key
(read from a private file the owner created), and the Core applies the owner's grants. A failed or refused call returns None, which the screens show
as "not connected". The live connection needs an owner device enrolled with the Core (the outside step, not this module).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import sys
from pathlib import Path
from typing import Any

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src"), str(Path(__file__).resolve().parents[1] / "client")]
from atlas_client import AtlasClient, ClientError  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

WEBSITE_CLIENT = "atlas-website"
# MAIL-09 / PRD-Q05: the Core's own Gmail routes for one answer about one picked message. No other provider and no other operation is sent.
MAIL_OPERATIONS = frozenset({"status", "begin", "disconnect", "search", "preview", "ask"})
ADMIN_PAGE = re.compile(r"/v1/records/admin\?cursor=(?:0|[1-9][0-9]{0,8}):[0-9a-f]{20}")  # UC-025: a later page of the admin records
DUPLICATE_PAGE = re.compile(r"/v1/records/(?:calendar|contacts)\?cursor=(?:0|[1-9][0-9]{0,8}):[0-9a-f]{20}")  # UC-L25: a later page of a pair's records
CORE_PAGE = re.compile(r"/v1/pages/(?:today|money|health|photos|energy|travel|documents)")  # PAGE-01: one Core-built page per screen (read only)
TIMELINE_PAGE = re.compile(r"/v1/photos/timeline\?cursor=(?:0|[1-9][0-9]{0,3}):[a-f0-9]{64}")  # PHO-01: one page of the photo timeline, by its cursor
# Today: later pages of the owner's own commitment records, as the Core issues the cursor
RECORD_PAGE = re.compile(
    r"/v1/records/(?:calendar|travel|admin|projects|commitments|contacts|inventory|groceries|notes)\?cursor=(?:0|[1-9][0-9]{0,8}):[0-9a-f]{20}"
)
FETCH_PATHS = frozenset(
    {
        "/v1/connectors/adapters",  # CON-01: the owner's registered MCP adapters and their state
        "/v1/desktop/session",  # DSK-02: the visible session state and steps
        "/v1/desktop/windows",  # DSK-01: open window titles, on request
        "/v1/interests/news",  # UC-053: local catalogue; no feed fetched
        "/v1/model-choice",  # PRD-4-06: the owner's model choice and the eligible local models
        "/v1/learning/recommendation?workflow=chat",  # LEARN-01: the owner's evidence-qualified chat strategy
        "/v1/health/summary",
        "/v1/finance/summary",
        "/v1/finance/portfolio/saved",  # FIN-05: the saved portfolio snapshot
        "/v1/investments/connected",  # UC-054: connected brokerage holdings, read only, with capture and quote times
        "/v1/notifications",  # FIN-02, UC-L25: the watchers' content-free notices
        "/v1/briefing",  # UC-014 / UC-029: the schedule and the latest briefing
        "/v1/location-triggers",  # UC-037
        "/v1/invoice-monitor",  # UC-058 owner reviewed invoice deadline subset
        "/v1/sources",  # SRC-09: every source once, with its status and one action
        "/v1/watchers",  # UC-038: each watched source's state, cadence, budget and counts
        "/v1/consent",
        "/v1/backup",  # UC-L15: the backup status, read only
        "/v1/photos/timeline",
        "/v1/settings/public-research",
        "/v1/occasions",
        "/v1/occasions/drafts",
        "/v1/occasions/preferences",
        "/v1/index/status",  # UC-039 / UC-L04: index progress for the Home page
        "/v1/index/unreadable",  # UC-039 / UC-L04: each unreadable file and its reason code
        "/v1/health/medication-log",  # UC-018: the owner's own medication entries (owner grant applies in the Core)
        "/v1/health/goals",  # SCR-03: the owner's goals with progress computed by the Core
        "/v1/records/calendar",  # CAL-01: the owner's calendar records, first page
        "/v1/records/travel",  # Today: the owner's own trips, projects and commitments, first page (the owner's grants apply)
        "/v1/records/projects",
        "/v1/records/commitments",
        "/v1/records/notes",  # UC-063: the owner's own dismiss and snooze choices on Today
        "/v1/records/inventory",  # Home & Energy: warranty, return and repair dates, first page, read only
        "/v1/records/groceries",  # UC-066: the owner's own shopping items
        "/v1/records/contacts",  # UC-L25: the two contacts of a possible-duplicate notice
        "/v1/attention",  # UC-L25: which two records a possible-duplicate notice is about
        "/v1/storage",  # UC-L24, UC-L25: the storage view, read only
        "/v1/mail/drafts",  # the owner's saved drafts
        "/v1/actions/receipts",  # UC-015: what was done and what can be undone
        "/v1/actions/policy",  # UC-015: which actions are reversible and how
        "/v1/actions/pending",  # PRD-4-01: the approval queue (names and expiry only; each draft is read by review)
        "/v1/practice",  # UC-064 local ephemeral practice
        "/v1/goals",  # UC-051: goals, milestones, progress and the next step
        "/v1/memory/deletions",  # UC-028: the content-free audit of deleted facts
        "/v1/records/admin",  # UC-025: the owner's admin records, first page
        "/v1/work/projects",  # WRK-01: the signed, read-only project snapshot of the connected work service
        "/v1/capabilities",  # UC-032: what Atlas can do now
        "/v1/connectors",  # UC-027: each connected app, its state and scopes; credentials are never part of it
        "/v1/devices",  # UC-027: the enrolled devices and when each was revoked
        "/v1/home/devices",  # UC-019 / HOM-01: thermostat state from the connected home bridge
        "/v1/home/energy",  # UC-052 / HOM-01: the meter report, read on each visit
        "/v1/home/heating-schedule",  # UC-019: the armed heating program, if any
    }
)
FILE_ASK = "/v1/picked-text/ask"  # PRD-Q05: one question over the text of one file the owner chose; no index
DOMAIN_ASK = "/v1/picked-text/ask-with-domain"
CHAT_PLAN = "/v1/chat/plan"  # CHAT-01: the local model's checked lookup plan for one Ask
RESTRICTED_ASK = "/v1/domain/ask"  # PRD-O02: one Finance or Health question over lines the owner reviewed, under that grant
PROPOSE_FACT = "/v1/memory/propose"
MODEL_WAIT_SECONDS = 120.0  # the Core's local model writes during this one call
CONSENT_PATH = "/v1/consent"
ENABLEABLE = frozenset({"documents", "finance", "health", "photos", "calendar", "notes", "mail"})
NONCE = re.compile(r"[A-Za-z0-9_-]{8,64}")
DRAFT_WINDOW = 1.0  # seconds one page refresh waits for new answer text (partial_answer events) from the Core
POST_PATHS = frozenset(
    {
        "/v1/desktop/session",  # DSK-01: turn the desktop session on, pause, resume or stop it
        "/v1/backup/verify",  # UC-040: explicitly requested read-only integrity verification
        "/v1/interests/news-brief",  # UC-053: selected feed evidence, local quote selection
        "/v1/interests/news-file",  # UC-053: explicitly selected local feed preview
        "/v1/web/feed",  # UC-053: explicit owner-selected, permitted public feed read only
        "/v1/model-choice",  # PRD-4-06: choose Auto or one eligible local model for the next question
        "/v1/learning/feedback",  # LEARN-01: explicit owner outcome signal, no task content
        "/v1/travel/compare",
        "/v1/travel/research",
        "/v1/home/heating-schedule",  # UC-019: arm the program the owner filled in
        "/v1/home/heating-schedule/stop",  # UC-019: stop it
        "/v1/briefing/schedule",  # UC-014: the owner's cadence, time and areas
        "/v1/briefing/priority-mail",  # UC-029: mark or unmark one message for the briefing
        "/v1/library/search",  # UC-029: find the message to mark; read only, under current grants
        "/v1/notifications/read",  # UC-L25
        "/v1/notifications/dismiss",
        "/v1/notifications/preferences",
        "/v1/location-triggers/settings",  # UC-037
        "/v1/location-triggers/fix",
        "/v1/invoice-monitor/settings",  # UC-058 explicit enable/disable
        "/v1/watchers/settings",  # UC-038: pause, resume, cadence and daily budget
        "/v1/travel/booking-preview",  # TRV-02: read one quoted offer; no booking
        "/v1/finance/portfolio/preview",  # FIN-05: allocation of the owner's supplied snapshot, not retained
        "/v1/practice",  # UC-064 local ephemeral practice
        "/v1/goals/preview",  # UC-004: the read-only goal plan over the permitted sources
        "/v1/memory/search",  # UC-006 / UC-007: the owner's own saved facts, read, remember, correct and open the source
        "/v1/memory/remember",
        "/v1/memory/correct",
        "/v1/memory/source",
        "/v1/memory/propose",  # PRD-P05: a fact proposed from the owner's feedback; saves nothing
        "/v1/memory/propose/decide",  # PRD-P05: the owner accepts or declines it
        "/v1/goals/save",  # UC-051
        "/v1/goals/change",
        "/v1/memory/expiry",  # UC-028 / UC-051: set or clear when a fact expires
        "/v1/memory/delete",  # UC-028: held for the owner's approval; deletes only with that approval
        "/v1/actions/pending/review",  # UC-028: what one pending approval would do, checked before the owner's approval is sent
        "/v1/record-document",  # UC-057: attach, remove or open the stored original of a transaction or trip
        "/v1/evidence/attention-source",  # Today: the original behind one listed invoice, by the Core's source id and version
        "/v1/evidence/reveal-file",  # DOC-04: the cited document's path; the website shows only its file name
        "/v1/index/run",
        "/v1/storage/rebuild-index",  # UC-044: the owner asks for one source's search cache to be rebuilt; queued by the Core
        "/v1/index/documents-folder",
        "/v1/settings/public-research",
        "/v1/fetch",
        CHAT_PLAN,
        FILE_ASK,
        DOMAIN_ASK,  # SRC-07: one reviewed document compared with Finance, under the owner's existing Finance grant
        RESTRICTED_ASK,
        "/v1/tasks",
        "/v1/changes/page",  # UC-005: one page of what changed since the owner last looked
        "/v1/changes/seen",  # UC-005: the owner marks exactly that summary as seen
        "/v1/conversations/search",  # UC-031: the owner's past questions
        "/v1/conversations/change",  # UC-031: pin, archive, or delete one with the owner's approval
        "/v1/occasions/date",
        "/v1/occasions/preference",
        "/v1/occasions/done",
        "/v1/occasions/reschedule",
        "/v1/occasions/draft",
        "/v1/occasions/draft/open",
        "/v1/occasions/draft/discard",
        "/v1/occasions/held/discard",
        "/v1/occasions/held/repair",  # UC-024: owner repairs a held occasion record in place
        "/v1/library/scan-drafts",  # UC-L05: owner search of recognised document text (drafts only)
        "/v1/library/scan-drafts/review",  # UC-L05: owner confirms one draft bound to its text digest
        "/v1/compute",  # PRD-Q10: one exact calculation by code, no model, no source read
        "/v1/actions/decisions",  # PRD-4-01: the searchable approval decision history
        "/v1/actions/approve",  # UC-024: owner grants the approval a one-off close asked for, then the close is retried
        "/v1/occasions/draft/edit",
        "/v1/health/goals",  # SCR-03: set, remove or review the owner's goals
        "/v1/health/history",  # UC-018 / SCR-03: one measure's dated readings, read only
        "/v1/health/original",  # UC-018 / SCR-03: one imported reading's original, read only while its source still matches
        "/v1/health/import-csv",  # HLT-02: owner CSV import
        "/v1/health/import/apple-export",  # HLT-02: owner Apple Health export import
        "/v1/health/readings",  # HLT-02: owner-entered measurement
        "/v1/health/medication-log",  # UC-018: owner medication entry
        "/v1/health/medication-log/remove",  # UC-018: owner medication removal
        "/v1/finance/entry",  # FIN-02: owner entry (add, and the new half of a correction)
        "/v1/finance/entry/remove",  # FIN-02: owner removal (and the old half of a correction)
        "/v1/finance/month-evidence",  # UC-017: the records behind one month and currency line
        "/v1/finance/review",  # UC-017: exceptions, dates and currencies, one scenario; reads only
        "/v1/finance/review/decide",  # UC-017: one owner decision about one exception
        "/v1/finance/review/source",  # UC-017: selected current original finance paper lines only
        "/v1/travel/evidence",  # SCR-05: exact figures from the owner's own travel documents; reads only
        "/v1/finance/statement-reconcile",  # FIN-03: statement and ledger reconciliation
        "/v1/finance/bank-statement",  # FIN-03: owner CSV or OFX bank statement import (one consent-bound write)
        "/v1/actions/bulk/preview",  # UC-035: bulk preview, nothing written
        "/v1/actions/bulk/execute",  # UC-035: run exactly the previewed set
        "/v1/actions/bulk/status",  # UC-035: status of one bulk change
        "/v1/actions/bulk/undo",  # UC-035: undo one bulk change
    }
)
# MAIL-03 / PRD-O04: one selected message's attachments. The access switch and the four selected-message routes only; never a mailbox-wide attachment search.
ATTACHMENT_PATHS = frozenset(
    {
        "/v1/mail/list",  # the Mail screen: reads from the checked local copy
        "/v1/mail/open",
        "/v1/mail/dismiss",
        "/v1/mail/attachment",
        "/v1/mail/drafts",  # saved drafts; nothing here sends
        "/v1/mail/drafts/open",
        "/v1/mail/drafts/discard",
        "/v1/mail/attachments/access",
        "/v1/mail/attachments/review",
        "/v1/mail/attachments/preview",
        "/v1/mail/attachments/search-preview",
        "/v1/mail/attachments/close",
    }
)
PLAN_PREVIEW, PLAN_RUN = "/v1/actions/plan/preview", "/v1/actions/plan/run"  # UC-030
PLAN_ACTIONS = frozenset({"calendar.create", "notes.create"})  # UC-030: the only planned steps the website may send (local, reversible)
AGENT_RUN = re.compile(r"/v1/agent-runs/[A-Za-z0-9_-]{8,64}/(?:pause|resume|reply)")  # UC-030: the owner controls one agent run
TASK_CANCEL = re.compile(r"/v1/tasks/[A-Za-z0-9_-]{8,64}/cancel")  # UC-009: chat Stop asks the Core to stop one task
# FIN-05: saving the reviewed portfolio snapshot names the revision it replaces and the digest of the reviewed bytes
PORTFOLIO_SAVE = re.compile(r"/v1/finance/portfolio/saved\?revision=(?:0|[1-9][0-9]{0,8})&review=[a-f0-9]{64}")
CALENDAR_ACTIONS = frozenset({"calendar.create"})  # CAL-01: the only calendar change the website may run (local, reversible, no prompt)
RECEIPT_CURSOR = re.compile(r"(?:0|[1-9][0-9]{0,8}):[a-f0-9]{20}")  # the Core's receipt-page cursor, as the Core issues it
TASK_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
APPLE_ACTIONS = frozenset(
    {"apple_reminders.create", "apple_reminders.complete", "apple_notes.create", "apple_notes.append"}
)  # APL-01: the only gateway actions the website may run
ACTION_ID = re.compile(r"[0-9a-f]{16}")  # a task id from the Core; only this shape is ever put in a path
HOUSEHOLD_PATHS = frozenset({"/v1/household/week", "/v1/household/projects", "/v1/home/energy-rooms"})  # UC-052, UC-065, UC-066
# UC-066: the only record changes the household page may run (local, reversible)
HOUSEHOLD_ACTIONS = frozenset({"inventory.create", "inventory.edit", "groceries.create", "groceries.edit"})
HOUSEHOLD_KEY = re.compile(r"household-[0-9a-f]{24}")
HEATING_FIELDS = frozenset({"id", "version", "expected_tenths_c", "target_tenths_c"})
HEATING_KEY = re.compile(r"web-heat-[A-Za-z0-9_-]{16,64}")
SEED_BYTES = 32
CONNECTOR_ID = re.compile(r"[a-z_]{3,30}")  # UC-027: the two ids the website may revoke
CONNECTOR_SCOPE = re.compile(r"[a-z_]{3,40}")
DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
ADAPTER_NAME = re.compile(r"[a-z0-9][a-z0-9-]{2,39}")  # CON-01: one declared MCP adapter
ADAPTER_DIGEST = re.compile(r"[0-9a-f]{64}")
GRANT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
APPROVAL_ID = re.compile(r"[0-9a-f]{16}")


def draft_digest(review: dict[str, Any]) -> str:
    """PRD-4-01: the identity of the exact draft a page showed (action and payload), so a decision applies to that draft and no other."""
    shown = [review.get("action"), (review.get("outcome") or {}).get("exact_payload")]
    return hashlib.sha256(json.dumps(shown, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class LinkError(Exception):
    """The owner's key file cannot be used. The message names the fix and never shows key material."""


def load_owner_key(path: Path) -> Ed25519PrivateKey:
    """The owner's Ed25519 seed (32 raw bytes). Opened without following links, then checked on the open file itself: a regular file, owned by this user, private (no group or other access)."""
    refused = "The key file cannot be read, or it is not a private file (mode 600) that you own."
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise LinkError(refused) from None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise LinkError(refused)
        seed = handle.read(SEED_BYTES + 1)
    if len(seed) != SEED_BYTES:
        raise LinkError("The key file has the wrong length.")
    return Ed25519PrivateKey.from_private_bytes(seed)


MAX_CITATION = 9999
RECONNECT_TRIES = 5  # UC-033: failed reads shown as reconnecting before the link is called disconnected


class CoreLink:
    """The three website calls. Each returns the Core's JSON object, or None when the Core cannot answer or refuses."""

    def __init__(self, client: AtlasClient) -> None:
        self._client = client
        self._verified, self._lost = False, 0

    @property
    def connection(self) -> str:
        """UC-033: connected, reconnecting (a verified link was lost and reads are being tried again) or disconnected. It follows task reads."""
        if not self._verified or self._lost > RECONNECT_TRIES:
            return "disconnected"
        return "reconnecting" if self._lost else "connected"

    def task(self, task_id: str, part: str) -> dict[str, Any] | None:
        """The owner's own task: its record ("" part), its answer ("answer"), what was found without a model ("found") or an agent run's steps
        ("specialists"). Signed GET only."""
        if part not in ("", "answer", "found", "specialists", "receipt", "work") or not TASK_ID.fullmatch(task_id):
            return None
        try:
            value = self._client.get(f"/v1/tasks/{task_id}" + (f"/{part}" if part else ""))
        except ClientError as error:
            if error.code == "connection":
                self._lost += 1
            return None
        self._verified, self._lost = True, 0
        return value if isinstance(value, dict) else None

    def draft_events(self, task_id: str, after: int, window: float = DRAFT_WINDOW) -> list[dict[str, Any]]:
        """The owner's task events after `after` that the Core sends within a short window: the answer text as it is written (partial_answer). Signed GET only;
        an empty list when the Core has nothing new or cannot answer."""
        if not TASK_ID.fullmatch(task_id) or after < 0:
            return []
        try:
            return self._client.stream_window(task_id, after, window)
        except ClientError:
            return []

    def agent_pause(self, task_id: str, action: str) -> bool:
        """UC-004: pause or resume the owner's own agent run at its next step boundary. The route takes no body."""
        if action not in ("pause", "resume") or not TASK_ID.fullmatch(task_id):
            return False
        try:
            self._client.post_json(f"/v1/agent-runs/{task_id}/{action}", None)
        except ClientError:
            return False
        return True

    def citation(self, task_id: str, index: int) -> dict[str, Any] | None:
        """UC-007: one cited passage of the owner's own finished answer. Signed GET only."""
        if not TASK_ID.fullmatch(task_id) or not 0 <= index <= MAX_CITATION:
            return None
        try:
            value = self._client.get(f"/v1/tasks/{task_id}/citations/{index}")
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def public_lookup(self, query: str) -> dict[str, Any]:
        """UC-L07: one read-only public search of exactly the words the owner typed (POST /v1/web/search; the Core's gates decide). Returns
        {"result": the page} or {"code": the Core's error code, "message": its plain words}."""
        try:
            return {"result": self._client.public_only_search(query)}
        except ClientError as error:
            return {"code": error.code, "message": error.message}

    def attachment(self, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        """One selected-message attachment call (a GET when `body` is None). Returns {"result": ...} or {"code": the Core's error code},
        so the page can say why nothing was read. Only ATTACHMENT_PATHS are sent."""
        if path not in ATTACHMENT_PATHS:
            return {"code": "connection"}
        try:
            value = self._client.get(path) if body is None else self._client.post_json(path, body)
        except ClientError as error:
            return {"code": error.code}
        return {"result": value} if isinstance(value, dict) else {"code": "connection"}

    def household(self, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        """UC-065 / UC-066: read (`body` None) or change one household workspace. Returns {"result": ...} or {"code": the Core's error code}."""
        if path not in HOUSEHOLD_PATHS:
            return {"code": "connection"}
        try:
            value = self._client.get(path) if body is None else self._client.post_json(path, body)
        except ClientError as error:
            return {"code": error.code}
        return {"result": value} if isinstance(value, dict) else {"code": "connection"}

    def today_choice(self, name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        """UC-063: store one Today dismiss, snooze or restore. Only a notes record with a Today choice id is created or edited."""
        if name not in ("notes.create", "notes.edit") or not re.fullmatch(r"today-[0-9a-f]{32}", str(payload.get("id"))):
            return None
        try:
            value = self._client.post_json("/v1/actions", {"action": name, "payload": dict(payload), "idempotency_key": secrets.token_urlsafe(24)})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def household_act(self, name: str, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any] | None:
        """UC-066: one item or grocery change through the Core's Action Gateway. Only HOUSEHOLD_ACTIONS are sent."""
        if name not in HOUSEHOLD_ACTIONS or not HOUSEHOLD_KEY.fullmatch(idempotency_key):
            return None
        try:
            value = self._client.post_json("/v1/actions", {"action": name, "payload": dict(payload), "idempotency_key": idempotency_key})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def project_act(self, name: str, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any] | None:
        """UC-021: one owner-reviewed project record change through the existing Gateway."""
        if name not in ("projects.create", "projects.edit") or not re.fullmatch(r"project-[0-9a-f]{24}", idempotency_key):
            return None
        try:
            value = self._client.post_json("/v1/actions", {"action": name, "payload": dict(payload), "idempotency_key": idempotency_key})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def mail_send(self, payload: dict[str, Any], idempotency_key: str, approval_id: str = "") -> dict[str, Any] | None:
        """Ask to send, or send, one message through the Core's Action Gateway. The Core binds the owner's approval to this exact payload."""
        body = {"action": "mail.send", "payload": dict(payload), "idempotency_key": idempotency_key} | ({"approval_id": approval_id} if approval_id else {})
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def fetch(self, path: str) -> dict[str, Any] | None:
        """Fetch a read-only page from the Core if the path is allowed, otherwise return None."""
        if path not in FETCH_PATHS and not any(
            page.fullmatch(path) for page in (TIMELINE_PAGE, ADMIN_PAGE, DUPLICATE_PAGE, RECORD_PAGE, CORE_PAGE)
        ):  # PHO-01: a timeline page is reachable only by a valid cursor
            return None
        try:
            value = self._client.get(path)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def enable(self, source: str, nonce: str) -> dict[str, Any] | None:
        """Turn one source on for the owner. Only sources in ENABLEABLE, with a fresh single-use nonce."""
        return self.enable_group([source], nonce)

    def enable_group(self, sources: list[str], nonce: str) -> dict[str, Any] | None:
        """PRD-O01: the sources the owner ticked in one Get Started review, as one consent request under the same rules."""
        if not sources or any(source not in ENABLEABLE for source in sources) or not NONCE.fullmatch(nonce):
            return None
        try:
            value = self._client.enable_sources(sources, nonce)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def withdraw(self, source: str) -> bool:
        """UC-038: disconnect one source by withdrawing its current grant. It only ever reduces what the Core may read."""
        state = self.fetch(CONSENT_PATH)
        grants = state.get("grants") if state is not None else None
        ids = [
            str(grant.get("grant_id"))
            for grant in (grants if isinstance(grants, list) else [])
            if isinstance(grant, dict) and grant.get("source_type") == source and not grant.get("revoked")
        ]
        if not ids or not all(GRANT_ID.fullmatch(grant_id) for grant_id in ids):
            return False
        try:
            for grant_id in ids:
                self._client.withdraw(grant_id)
        except ClientError:
            return False
        return True

    def disconnect_connector(self, connector_id: str) -> dict[str, Any] | None:
        """UC-027: disconnect one app through the signed owner route. It only ever reduces what Atlas may do."""
        if not CONNECTOR_ID.fullmatch(connector_id):
            return None
        try:
            value = self._client.post_json(f"/v1/connectors/{connector_id}/disconnect", {})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def connect_connector(self, connector_id: str, address: str, token: str, reads: list[str], writes: list[str]) -> dict[str, Any] | None:
        """CON-01: connect one catalogue entry with exactly the scopes the owner ticked, through the signed owner route. The token goes to the
        Core's secret store only; it is never kept, logged or shown here."""
        scopes = [*reads, *writes]
        if not CONNECTOR_ID.fullmatch(connector_id) or not scopes or not all(CONNECTOR_SCOPE.fullmatch(s) for s in scopes):
            return None
        body = {"fields": {"address": address, "token": token}, "permitted_reads": reads, "permitted_writes": writes}
        try:
            value = self._client.post_json(f"/v1/connectors/{connector_id}/connect", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def check_connector(self, connector_id: str) -> dict[str, Any] | None:
        """UC-027: ask one connected service whether its sign-in still works. It reads none of the owner's data."""
        if not CONNECTOR_ID.fullmatch(connector_id):
            return None
        try:
            value = self._client.post_json(f"/v1/connectors/{connector_id}/check", {})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def declare_adapter(self, body: dict[str, Any]) -> dict[str, Any] | None:
        """CON-01: declare one MCP adapter for the owner's review, through the signed owner route. Declaring verifies, approves and installs nothing."""
        try:
            value = self._client.post_json("/v1/connectors/adapters", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def verify_adapter(self, name: str, address: str, token: str) -> dict[str, Any] | None:
        """CON-01: one tools/list check of a declared adapter. The address and token are sent once and never kept by the website."""
        if not ADAPTER_NAME.fullmatch(name):
            return None
        try:
            value = self._client.post_json(f"/v1/connectors/adapters/{name}/verify", {"address": address, "token": token})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def approve_adapter(self, name: str, digest: str) -> dict[str, Any] | None:
        """CON-01: the owner approves the exact declaration whose digest was verified."""
        if not ADAPTER_NAME.fullmatch(name) or not ADAPTER_DIGEST.fullmatch(digest):
            return None
        try:
            value = self._client.post_json(f"/v1/connectors/adapters/{name}/approve", {"digest": digest})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def install_adapter(self, name: str) -> dict[str, Any] | None:
        """CON-01: install an approved, verified adapter. The Core refuses anything else."""
        if not ADAPTER_NAME.fullmatch(name):
            return None
        try:
            value = self._client.post_json(f"/v1/connectors/adapters/{name}/install", {})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def pairing_offer(self) -> dict[str, Any] | None:
        """UC-027: open one pairing offer (single use, five minutes) for a device the owner has at hand. The Core keeps only its hash."""
        try:
            value = self._client.open_pairing_offer()
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def revoke_device(self, device_id: str) -> dict[str, Any] | None:
        """UC-027: revoke one enrolled device through the signed owner route. The Core refuses the last owner."""
        if not DEVICE_ID.fullmatch(device_id):
            return None
        try:
            value = self._client.post_json("/v1/devices/revoke", {"device_id": device_id})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def apple_action(self, name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Run one Apple Reminders or Notes change through the Core's Action Gateway (APL-01). Only the names in APPLE_ACTIONS are sent,
        each with a fresh idempotency key; every other action stays out of the website's reach."""
        if name not in APPLE_ACTIONS:
            return None
        body = {"action": name, "payload": dict(payload), "idempotency_key": secrets.token_urlsafe(24)}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def heating_set(self, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any] | None:
        """UC-019: the one home change the website may run, `home.set_heating_target` (reversible), with exactly the four previewed
        fields. The Core's gateway rechecks the device version and current target; the scheduler's own fields are never sent from here."""
        if set(payload) != HEATING_FIELDS or not HEATING_KEY.fullmatch(idempotency_key):
            return None
        body = {"action": "home.set_heating_target", "payload": dict(payload), "idempotency_key": idempotency_key}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def undo(self, action_id: str) -> dict[str, Any] | None:
        """Undo one action this site ran; the Core's gateway decides whether it can still be undone."""
        if not ACTION_ID.fullmatch(action_id):
            return None
        try:
            value = self._client.post_json("/v1/actions/undo", {"action_id": action_id})
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def calendar_act(self, name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Run one calendar change through the Core's Action Gateway (CAL-01). Only CALENDAR_ACTIONS are sent, each with a fresh idempotency key."""
        if name not in CALENDAR_ACTIONS:
            return None
        body = {"action": name, "payload": dict(payload), "idempotency_key": secrets.token_urlsafe(24)}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def admin_create(self, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any] | None:
        """UC-025: the one admin change the website may run, `admin.create` (local, reversible), after the owner confirms the proposed record."""
        body = {"action": "admin.create", "payload": dict(payload), "idempotency_key": idempotency_key}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def admin_edit(self, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any] | None:
        """UC-025: `admin.edit` (local, reversible), sent only when the owner confirms a renewal schedule for one saved record."""
        body = {"action": "admin.edit", "payload": dict(payload), "idempotency_key": idempotency_key}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def travel_create(self, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any] | None:
        """Ask the Core to create a travel record, using an idempotency key so a retry is safe."""
        body = {"action": "travel.create", "payload": dict(payload), "idempotency_key": idempotency_key}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def travel_edit(self, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any] | None:
        """Travel: `travel.edit` (local, reversible), sent only when the owner ticks one booking or packing item of a saved trip. The payload names the trip, its version and the changed field."""
        body = {"action": "travel.edit", "payload": dict(payload), "idempotency_key": idempotency_key}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def inventory_create(self, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any] | None:
        """UC-023: `inventory.create` (local, reversible), sent only when the owner saves the reviewed purchase dates."""
        body = {"action": "inventory.create", "payload": dict(payload), "idempotency_key": idempotency_key}
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def plan(self, steps: list[dict[str, Any]], plan_id: str | None = None) -> dict[str, Any] | None:
        """UC-030: preview the steps (no plan_id) or run exactly the previewed steps. Only PLAN_ACTIONS steps are ever sent; the Core checks the rest."""
        if not steps or any(step.get("action") not in PLAN_ACTIONS for step in steps):
            return None
        path, body = (PLAN_PREVIEW, {"steps": steps}) if plan_id is None else (PLAN_RUN, {"steps": steps, "plan_id": plan_id})
        try:
            value = self._client.post_json(path, body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def pending_draft(self, approval_id: str) -> dict[str, Any] | None:
        """PRD-4-01: the exact local draft of one pending approval, as the Core holds it. Reading it grants nothing."""
        if not APPROVAL_ID.fullmatch(approval_id):
            return None
        return self.post("/v1/actions/pending/review", {"approval_id": approval_id})

    def decide_pending(self, approval_id: str, digest: str, *, approve: bool) -> dict[str, Any] | None:
        """PRD-4-01 / PRD 4.4: the owner's decision on exactly the draft that was shown. The draft is read again and must be unchanged; an
        approval is granted through the signed approval route, then exactly that action and payload is proposed once with it (the Core binds
        the approval to the payload and consumes it). Nothing else can be run through here: without a matching pending draft nothing is sent.
        Returns None when nothing was decided, else {"approve": granted answer or None, "outcome": the action's outcome or None}."""
        review = self.pending_draft(approval_id)
        if review is None or draft_digest(review) != digest:
            return None
        if not approve:
            declined = self.post("/v1/actions/approve", {"approval_id": approval_id, "decision": "decline"})
            return None if not (declined or {}).get("declined") else {"declined": True}
        if not (self.post("/v1/actions/approve", {"approval_id": approval_id}) or {}).get("granted"):
            return None
        body = {
            "action": review["action"],
            "payload": review["outcome"]["exact_payload"],
            "idempotency_key": "web-approval-" + approval_id,
            "approval_id": approval_id,
        }
        try:
            value = self._client.post_json("/v1/actions", body)
        except ClientError:
            value = None
        return {"outcome": value if isinstance(value, dict) else None}

    def receipts_page(self, cursor: str = "", action_id: str = "") -> dict[str, Any] | None:
        """UC-015: one page of the owner's action receipts. The cursor must have the Core's shape, or the first page is read."""
        if (cursor and not RECEIPT_CURSOR.fullmatch(cursor)) or (action_id and not ACTION_ID.fullmatch(action_id)):
            return None
        target = "/v1/actions/receipts/page" + (f"?action_id={action_id}" if action_id else f"?cursor={cursor}" if cursor else "")
        try:
            value = self._client.get(target)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def bulk(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """UC-035: one bulk-change call (preview, execute, status or undo). Only the four bulk paths are sent."""
        if path not in POST_PATHS or not path.startswith("/v1/actions/bulk/"):
            return None
        return self.post(path, body)

    def mail(self, operation: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """One signed call of the Core's Gmail routes. Only the operations in MAIL_OPERATIONS are sent; a refusal or failure is None."""
        if operation not in MAIL_OPERATIONS:
            return None
        slow = operation in ("search", "preview", "ask") and hasattr(self._client, "with_timeout")
        client = self._client.with_timeout(MODEL_WAIT_SECONDS) if slow else self._client
        try:
            value = client.post_json("/v1/provider-mail/gmail/" + operation, body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """Send an allowed write to the Core and return its reply, or None when the path is refused."""
        if path not in POST_PATHS and not any(shape.fullmatch(path) for shape in (TASK_CANCEL, PORTFOLIO_SAVE, AGENT_RUN)):
            return None
        client = (
            self._client.with_timeout(MODEL_WAIT_SECONDS)
            if path in (CHAT_PLAN, FILE_ASK, DOMAIN_ASK, RESTRICTED_ASK, PROPOSE_FACT, "/v1/practice", "/v1/interests/news-brief", "/v1/travel/research")
            and hasattr(self._client, "with_timeout")
            else self._client
        )
        try:
            value = client.post_json(path, body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None

    def task_plan(self, body: dict[str, Any]) -> dict[str, Any] | None:
        """UC-061 / UC-062: the Core's checked plan from the installed local model (POST /v1/task-plan). None when the Core gives none."""
        client = self._client.with_timeout(MODEL_WAIT_SECONDS) if hasattr(self._client, "with_timeout") else self._client
        try:
            value = client.post_json("/v1/task-plan", body)
        except ClientError:
            return None
        return value if isinstance(value, dict) else None


def connect(socket_path: Path, key_file: Path) -> CoreLink:
    """A link to the Core at `socket_path`, signed with the owner's key from `key_file`."""
    key = load_owner_key(key_file)
    return CoreLink(AtlasClient(str(socket_path), key, WEBSITE_CLIENT))
