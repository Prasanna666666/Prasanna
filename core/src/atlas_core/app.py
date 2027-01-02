"""The composition root: the one place that builds a running Core from its parts and connects them (WP3 hardening).

It adds no behaviour of its own. It wires what the other modules already guarantee: the owner's designation gates every index and the policy; a revocation purges the index AND
everything the task store derived from it; the model is reached only through the gateway behind the policy gate; coverage comes from the indexes; the API is served on the owner-only
socket. Everything platform-specific is injected (the secure-storage anchor, the OS-permission provider, the real mailbox adapter, the MLX runtime, the Keychain-backed keys), so
this file is verified on Linux with the deterministic fakes and the Mac pieces plug into the same seams.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import hmac
import inspect
import json
import logging
import os
import secrets
import shutil
import stat
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from functools import partial
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import apple_sources, day_glance, occasions, trip_weather
from .access import OSPermissionProvider, SourceAccess
from .actions import (
    APPROVAL_SCHEMA_VERSION,
    GENESIS,
    ActionGateway,
    ActionNotPerformed,
    ActionSpec,
    ApprovalFile,
    AuditEntry,
    AuditFile,
    IdempotencyFile,
    anchored,
)
from .api import CoreApi
from .apple_actions import AppleDriver, register_apple_actions
from .asked_photo import AskedPhotos
from .attachment_answer import (
    answer_offline_sample,
    answer_picked_text,
    answer_provider_message_with_attachments,
    compare_provider_and_picked_text,
    plan_lookups,
)
from .attachment_review import AttachmentRefused, bind_review_authority
from .backup import drill_passed
from .backup_schedule import BackupEngine, BackupSchedule
from .bank_statement import import_statement
from .briefing import BriefingService, BriefingSources, upcoming_sections
from .briefing_inputs import Obligations, PriorityBriefingMail, connected_travel, connected_weather
from .briefing_inputs import unavailable as briefing_unavailable
from .calendar_plan import Window as CalendarWindow
from .calendar_plan import selection as calendar_selection
from .calendar_plan import suggestions as calendar_suggestions
from .capabilities import CoreState, asks_first, registry
from .changes import ChangeLog
from .chat_internet import SWITCH_FILE, ChatInternetSwitch
from .connected_portfolio import summarize as connected_portfolio_summary
from .connector_transport import request as connector_request
from .connectors import Adapter, ConnectorHub, SecretStore, catalogue
from .consent import ConsentService, IndexingChoice
from .designation import SCHEMA_VERSION as designation_schema
from .designation import DesignationError, DesignationStore, OnboardingDecision, RollbackAnchor
from .desktop_actions import DesktopDriver, register_desktop_actions
from .desktop_bridge import DesktopPort, DesktopSession, mac_windows
from .device_backup import PUBLIC_CORE
from .devices import CoreIdentity, DeviceDirectory
from .documents import ARRIVAL_BATCH, BackgroundYield, DocumentIndex, OCRWorker
from .documents import SCHEMA_VERSION as documents_schema
from .domain_answer import answer_domain_question, stored_lines
from .egress import EgressGateway
from .energy_rooms import EnergyRooms
from .errors import CoreError
from .events import SafeLog
from .evidence import StoredSource
from .fact_proposals import FactProposals
from .finance_calc import MONEY_DOMAIN, CalcError, Tx, currently_confirmed_bills, transactions, unusual
from .finance_entry import owner_finance_entry
from .finance_review import (
    MAX_PAPERS,
    MAX_TRAVEL_PAPERS,
    PAPER_WORDS,
    TRAVEL_PAPER_WORDS,
    Papers,
    decide,
    original_lines,
    read_paper,
    read_papers,
    review,
    travel_evidence,
)
from .folder_lock import take as take_folder_lock
from .follow_up import GoalStep
from .gmail_sign_in import GmailSignIn
from .goals import MAX_GOALS, GoalBook
from .health import status_payload
from .health_calc import HEALTH_DOMAIN
from .health_entry import (
    import_healthkit_samples,
    import_owner_health_csv,
    import_owner_health_export,
    owner_health_goals,
    owner_medication_log,
    owner_wellness_plan,
    save_owner_health_reading,
)
from .health_export import health_original as open_health_original
from .heating_schedule import HeatingSchedule
from .household import Household, owner_goals, owner_preferences
from .identity import BootstrapGate, ClientRegistry, write_durably
from .intelligence import Gateway, ModelRuntime, ModelUnavailable, Router, RuntimeFailure, Signals
from .invoice_monitor_control import InvoiceMonitorControl
from .learning import LearningStore
from .ledger import Ledger, MirrorSource
from .live_home import LiveHome
from .live_mail_evidence import LiveMailEvidence
from .location_triggers import LocationTriggers
from .mail import SCHEMA_VERSION as mail_schema
from .mail import Mailbox, MailError, MailIndex
from .mail_compose import DraftStore
from .mail_mirror import MIRROR_FILE, MailMirror, MirroredAndLive
from .mail_send import MailOutbox
from .mcp_connector import McpOwnerPort, McpServers
from .memory import SCHEMA_VERSION as memory_schema
from .memory import MemoryStore
from .models import EVERYDAY_ROLES, Manifest, ModelRejected, ModelStore, auto_roles
from .monitor_queue import build as build_monitor_queue
from .native_calendar_block import LocalCalendarPort, NativeCalendarBlocks
from .operations import DeviceOperations, Operations
from .photo_earlier import EarlierPhotos, earlier_photos
from .photo_index import PhotoIndex
from .photo_look import KINDS as PHOTO_KINDS
from .photo_look import Look, added
from .photo_look import marks as photo_marks
from .photo_timeline import MAX_INPUT as PHOTO_MAX_INPUT
from .photo_timeline import PhotoPageChanged
from .photo_timeline import timeline as photos_timeline
from .policy import PermissionRevoked, PolicyEngine, PolicyViolation
from .provider_mail_connect import DesktopMailPort, ProviderMailConnect
from .provider_mail_search import ProviderMailSearch
from .provider_mail_session import ProviderMailSession, SealedFileHistory
from .read_audit import ReadAuditFile
from .record_actions import register_conversation_erase, register_record_actions
from .records import DOCUMENT_REF, LOCAL_EDIT_DOMAINS, Record
from .recordstore import OWN_RECORD_SOURCES, RESTRICTED_ERASE_DOMAINS, OwnRecords, RecordStore, StoredRecords, StoreError, WithMonthFigures
from .recordstore import SCHEMA_VERSION as records_schema
from .research_settings import ResearchSettings
from .reviewed_domain_ask import ReviewedDocument, ReviewedDomainAsk, ReviewedDomainRequest
from .rules import load_rules
from .service import Deps, OccasionsAdapter, ResearchGate, TaskService
from .source_watch import EXTERNAL_PREFIX, MAX_PREPARED_ITEMS, SourceWatchers
from .sources_list import SourceFacts, build_sources
from .statement_reconcile import reconcile_statement
from .storage import StorageReport, cache_bytes, pressure_of, purge_retired
from .storage import report as storage_report
from .storage import status as storage_status
from .sync import SyncService
from .task_plan import plan_owner_task
from .tasks import SCHEMA_VERSION as tasks_schema
from .tasks import TaskStore
from .transport import PrivateSocketUnavailable, UnixServer, serve_unix
from .updater import UpdateOperations
from .watchers import Notification, NotificationCenter, approvals_waiting, bills_due, storage_pressure, trips_starting
from .weather import CONFIG_FILE, HTTP_OK, LOCATION_CACHE, OpenMeteoProvider, WeatherError, WeatherProvider, WeatherService
from .web import EngineFactory, WebReader
from .workspace import Workspace
from .x_timeline import TimelineSession

BILL_HOUR = 9  # the hour of the due day a planned bill counts as due
INDEX_SLICE = 20
MAX_FINANCE_SOURCE_PATH = 1024
PLACE_NAME_CACHE = 64  # the model's place names kept for the photos page (photo_timeline.place_groups)
LOW_DISK_INDEX_SLICE = 4
CLOSE_DRAIN_SECONDS = 10.0  # how long close() waits for requests in flight before it closes the stores
EARLIER_SLICE = 500  # photos looked up in an earlier index in one maintenance round
LOOK_SLICE = 100  # photos looked at in one maintenance round
READ_SLICE = 4  # new items the local model reads in one maintenance round
READ_AGAIN_SECONDS = 300.0
WATCH_SECONDS = 60  # how often the watchers look for what needs the owner's attention
DAY_DOMAINS = ("calendar", "travel", "admin", "projects", "commitments", "inventory")  # the records Today reads its schedule and deadlines from
RETRY_BASE_SECONDS = 0.05  # the pause between rounds of a worker loop, and the first retry wait after a failure
RETRY_CAP_SECONDS = 30.0  # a loop that keeps failing waits at most this long between attempts


TRIP_SOURCES = ("calendar", "travel")  # the Travel records are read under either grant


def _travel_trip_rows(edits: Any, access: Any) -> list[dict[str, Any]]:
    """The Travel records as the trip helpers read them. They are the owner's own records and stand under the calendar source (OWN_RECORD_SOURCES)."""
    if edits is None or all(access.grant_id(name) is None for name in TRIP_SOURCES):
        return []
    return [
        {
            "id": stored.record.record_id,
            "title": stored.record.title,
            "starts": stored.record.fields.get("starts"),
            "ends": stored.record.fields.get("ends"),
            "destination": stored.record.fields.get("destination"),
            "journey_status": stored.record.fields.get("journey_status", "planned"),
        }
        for stored in edits.in_domain("travel")
    ]


def _open_meteo_fetch(url: str) -> bytes:
    """GET one fixed Open-Meteo URL with the bounded, host-bound transport. Any non-200 answer is a provider error with no text."""
    status, body = connector_request("GET", url, {"Accept": "application/json"}, None, require_public=True)
    if status != HTTP_OK:
        raise WeatherError("provider_error")
    return body


def retry_delay(failures: int) -> float:
    """The wait after a round: the normal pause when the last round worked (failures == 0), otherwise exponential in the failures in a row, capped."""
    if failures <= 0:
        return RETRY_BASE_SECONDS
    return min(RETRY_CAP_SECONDS, RETRY_BASE_SECONDS * 2 ** min(failures, 32))


DUE_SOON = timedelta(days=3)  # UC-030: how far ahead a due date starts the run the owner turned on
SUBJECT_EXPORT_DIR = "exports"  # the owner's sealed subject exports (GDPR Art. 15 and 20), owner-only
SUBJECT_EXPORT_MAGIC = b"ATLSUB1\n"  # the first bytes of every sealed export; the nonce and ciphertext follow
SUBJECT_EXPORT_AUDIT_DOMAIN = "records"  # the access-log domain of one whole export (one line, domain and count only)
RECORD_RETENTION = "record_retention"  # the owner's retention setting for Finance and Health records, in the encrypted records store (absent = off)
MAX_RETENTION_DAYS = 3650
RETENTION_RECEIPTS = "record-retention-receipts.jsonl"  # content-free: one line per domain and run that erased something
MEMORY_ERASE = "memory.erase"  # owner memory deletion: PRD 4.4 category 3 (local_irreversible), approval bound to the exact ids and payload


def _valid_retention(days: object) -> bool:
    return isinstance(days, int) and not isinstance(days, bool) and 1 <= days <= MAX_RETENTION_DAYS


def _record_age_days(day: str, today: date, zone: tzinfo | None) -> int:
    """Whole days from a record's date to today. A calendar date is that day; a dated time counts in the owner's zone. A date that cannot be read is kept."""
    try:
        parsed = datetime.fromisoformat(day)
    except ValueError:
        return 0
    return (today - (parsed.date() if parsed.tzinfo is None else parsed.astimezone(zone).date())).days


def _append_receipt(path: Path, value: dict[str, Any]) -> None:
    """One content-free line, appended and fsynced, in an owner-only file."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as handle:
        handle.write(json.dumps(value, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _write_new_private(folder: Path, name: str, blob: bytes) -> None:
    """A new owner-only file in an owner-only folder. A link or a folder that is not ours is refused, and an existing file is never overwritten."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    status = os.lstat(folder)
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.getuid():
        raise OSError("export_folder_not_private")
    os.chmod(folder, 0o700)
    fd = os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(blob)
        handle.flush()
        os.fsync(handle.fileno())


@dataclass
class CoreConfig:
    """Everything that varies by machine. Keys are separate per store (a database key is never shared)."""

    data_dir: Path
    socket_path: Path
    task_key: str
    designation_key: str
    documents_key: str
    mail_key: str
    anchor: RollbackAnchor
    os_permissions: OSPermissionProvider
    manifest: Manifest
    model_record_key: bytes
    runtime: ModelRuntime
    bootstrap_code: str | None = (
        None  # the single-use first-run code, known only to the process that starts the Core; required while no owner client is enrolled
    )
    data_dir_lock: int | None = (
        None  # the data-folder lock already held by the starting process (taken BEFORE any key was provisioned or store opened); None: the Core takes it itself
    )
    open_bootstrap: bool = False  # DEVELOPMENT ONLY: accept the first owner with no code (what the first version did); never set it in a real run
    clients: ClientRegistry | None = None  # None: a durable registry in the data folder (the normal case); tests inject one
    documents: tuple[str, Path] | None = None  # (source type name from the policy rules, folder)
    documents_folder_file: Path | None = None  # the Settings file that names the folder; followed before each search
    photos: tuple[str, Path] | None = None  # (source type name, the photos folder: metadata index only)
    mailbox: tuple[str, Mailbox] | None = None  # (source type name, the read-only Mailbox adapter; Gmail stays at the provider)
    qualified_mail_attachment_review: bool = False  # the separately qualified exact-attachment review package
    photo_look: Look | None = None  # PHO-04: says what a photo shows, on this Mac; None where the computer has no image recognition
    photos_key: str | None = None  # the photos index key, derived from the documents key by the host
    drafts_key: bytes | None = None  # the occasion drafts key (32 bytes), derived from the memory key by the host
    gmail: GmailSignIn | None = None  # MAIL-09: the kept Gmail sign-in (Keychain); the morning copy and the Core's own sign-in share it
    automatic_document_ocr: OCRWorker | None = None  # optional qualified native adapter
    records: Mapping[str, tuple[Mailbox, str]] = field(
        default_factory=dict
    )  # Stage 5 domains: source type -> (read-only record source, that store's own key); one encrypted index per type
    understand: tuple[str, ...] = ()  # the sources whose items are read in full for the ledger (ledger.py)
    index_on_grant: bool = False  # chat is open on all the owner's data: a source is indexed as soon as it is allowed, without a second "Index now"
    search_own_records: bool = False  # a question may also be asked of the owner's own trips, events, promises, notes and projects (the edits store)
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    allowed_uids: Iterable[int] | None = None
    egress: EgressGateway | None = None  # public-web task research is off without an explicitly configured search service
    memory_key: str | None = None  # the key of the owner's governed memory store (UC-028); None means the Core keeps no memory and serves no memory routes
    edits_key: str | None = None  # the key of the owner's own edits store (Calendar, Contacts, Notes); None means the Core has no owner actions and no sync
    outbox: Callable[[dict[str, Any]], dict[str, Any]] | None = (
        None  # the platform sender for `calendar.send_invitation` (a real adapter is not built; None means the action does not exist)
    )
    erase: Callable[[str], None] | None = None  # the platform's irreversible removal behind the approval-gated `*.erase` actions (None: they do not exist)
    disk_usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage  # (total, used, free) of the data folder's disk; tests inject a nearly full one
    web_engine: EngineFactory | None = None  # injected experiment, not used by the shipping host
    web_public_pages: EgressGateway | None = None  # owner-entered URLs on explicitly allowed public sites only
    secrets: SecretStore | None = None  # where connector credentials live (the OS keychain); without it no connectors are offered
    mail_public_clients: Mapping[str, str] = field(default_factory=dict)  # signed desktop bundle public OAuth app IDs
    connector_adapters: Mapping[str, Adapter] | None = None  # vendor adapters that replace the bundled one, by integration id
    x_timeline: TimelineSession | None = None  # separately opted-in native setting; no startup, scheduled or implicit reads
    native_calendar: LocalCalendarPort | None = None
    apple_driver: AppleDriver | None = None  # APL-01: the Reminders and Notes driver (the host passes the Mac driver); None registers no Apple actions
    desktop_driver: DesktopDriver | None = None  # DSK-02: what clicks and types (the Mac driver when None)
    desktop_lister: Callable[[], list[dict[str, str]]] | None = None  # DSK-01: the open app windows, titles only (macOS when None)
    os_requester: Callable[[str], None] | None = None  # asks the operating system for a source's permission when the owner turns it on
    updates: UpdateOperations | None = None  # the app's own install, when the Core manages one (the update screen is hidden without it)
    backups: BackupEngine | None = (
        None  # makes and verifies backups of this data folder (it holds the keys and the recovery passphrase); None: no scheduled backups and no update installs
    )
    closers: tuple[Callable[[], None], ...] = ()  # what the host opened for the Core (its own stores): closed with the Core
    require_restore_drill: bool = False  # when True, Finance and Health cannot be designated until a restore drill has passed in the last 90 days (G-O05: restore is verified before sensitive-domain indexing)
    live_network: bool = False  # the explicit live-network gate: even with a gateway configured, no public search is made unless this is True (off by default)
    notify: Callable[[dict[str, str]], None] | None = (
        None  # the platform's notification centre: given only a content-free payload (a kind and a record id); None keeps notifications in the app only
    )
    timezone: tzinfo | None = None  # the owner's local time for the briefing schedule and the watchers' days; None: the Mac's own
    log: SafeLog = field(default_factory=SafeLog)


def current_schemas() -> dict[str, int]:
    """The formats this Core may write while running. Signed update and rollback targets must declare that they can read each format, even when a particular file has not yet been written."""
    return {
        "tasks": tasks_schema,
        "designation": designation_schema,
        "records": records_schema,
        "document_index": documents_schema,
        "mail_index": mail_schema,  # older installs hold this file, and a local mail adapter still writes it
        "memory": memory_schema,
        "approval_journal": APPROVAL_SCHEMA_VERSION,
    }


class CoreAlreadyRunning(RuntimeError):
    """Another Core already owns this data folder (its stores, its socket). The second one must not start, bind, or unlink anything."""


def _lock_data_dir(data_dir: Path) -> int:
    try:
        return take_folder_lock(data_dir, create=True)
    except OSError:
        raise CoreAlreadyRunning("the Atlas data folder cannot be locked safely") from None


def acquire_data_dir(data_dir: Path) -> int:
    """Create the data folder if needed and take its single-owner lock. The starting process calls this first, so that no Keychain key is provisioned and no store is opened by a second Core that would lose."""
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    return _lock_data_dir(data_dir)


REREAD_SECONDS = 2.0  # how long a question may wait for files that changed on disk (DOC-03)


class _Retriever:
    def __init__(self, indexes: dict[str, Any], yield_to: Callable[[], bool] | None = None, live: LiveHome | None = None) -> None:
        self._indexes, self._live = indexes, live
        self._live_mail: LiveMailEvidence | None = None
        self._yield_to = yield_to  # a queued foreground question asks the changed-file reread to stop between files
        self._arrivals_lock = threading.Lock()
        self._arrivals = 0  # every search that has started, so a question that arrives and is answered during a reread still stops it
        self._reread_gate = threading.Lock()  # one reread pass at a time; a question that finds it taken is answered from the index as it stands

    def set_live_mail(self, live_mail: LiveMailEvidence) -> None:
        """Attach the live provider reader after the host has built its OAuth session."""
        self._live_mail = live_mail

    def search(self, source_type: str, query: str) -> Iterable[dict[str, Any]]:
        """Search the index for one source type and yield the matching records."""
        if self._live_mail is not None and source_type in {load_rules().mail_index_source, load_rules().attachment_type}:
            return self._live_mail.search(source_type, query)
        index = self._indexes.get(source_type)
        if index is None:
            return []
        with self._arrivals_lock:
            self._arrivals += 1
            arrival = self._arrivals

        def preempted() -> bool:
            with self._arrivals_lock:
                newer_question = self._arrivals != arrival
            return newer_question or time.monotonic() >= until or (self._yield_to is not None and self._yield_to())

        found = index.search(source_type, query)
        until = time.monotonic() + REREAD_SECONDS  # the answer waits no longer than this; the files still unread stay pending for the background
        if isinstance(index, DocumentIndex) and self._reread_gate.acquire(blocking=False):
            try:
                if index.reread_withdrawn(yield_to=preempted):
                    found = index.search(source_type, query)  # DOC-03: a changed file is answered from its current text at once
            finally:
                self._reread_gate.release()
        return found if self._live is None else [*self._live.search(source_type, query), *found]

    def result_limit(self, source_type: str) -> int | None:
        """PRD-Q09: the most one search of this source returns, so the gate can report a search that hit it."""
        if self._live_mail is not None and source_type in {load_rules().mail_index_source, load_rules().attachment_type}:
            return 8
        return getattr(self._indexes.get(source_type), "result_limit", None)


class _Sources:
    """The evidence store: a source id belongs to exactly one index, and an index resolves only its own."""

    def __init__(self, indexes: dict[str, Any], *live: LiveHome | AskedPhotos) -> None:
        self._indexes, self._live = indexes, live
        self._live_mail: LiveMailEvidence | None = None

    def set_live_mail(self, live_mail: LiveMailEvidence) -> None:
        """Attach the same provider-backed evidence resolver used by chat retrieval."""
        self._live_mail = live_mail

    def get(self, source_id: str) -> StoredSource | None:
        """Return the stored source with a given ID from any index, or None if no index holds it."""
        for index in self._indexes.values():
            found = (
                index.stored_source(source_id) if hasattr(index, "stored_source") else index.get(source_id)
            )  # a photo's citable text is its stored_source (PHO-02)
            if found is not None:
                return found
        found = next((found for one in self._live if (found := one.get(source_id)) is not None), None)
        return found if found is not None or self._live_mail is None else self._live_mail.get(source_id)


class _Mode:
    """The owner's selected model mode, in memory only: it starts as `default` every time the Core starts (the deep tier is never on by accident)."""

    def __init__(self, ready: Callable[[str], bool] = lambda _mode: True) -> None:
        self._mode, self._lock, self._ready = "default", threading.Lock(), ready

    def get(self) -> str:
        """Return the current value of the stored setting, read under the lock."""
        with self._lock:
            return self._mode

    def set(self, mode: str) -> None:
        """Select a mode for the NEXT task (a task already asked keeps its own). A mode whose model is not imported and verified now is refused and nothing changes (UC-L09)."""
        if not self._ready(mode):
            raise CoreError("conflict")
        with self._lock:
            self._mode = mode


class _ModelChoice:
    """The owner's model choice for the next task: `auto`, or one local model that is eligible now (PRD-4-06). In memory only: it starts as `auto` every time the Core starts."""

    def __init__(self, eligible: Callable[[], list[dict[str, str]]]) -> None:
        self._choice, self._lock, self._eligible_now = "auto", threading.Lock(), eligible

    def get(self) -> str:
        """Return the current value of the stored setting, read under the lock."""
        with self._lock:
            return self._choice

    def eligible(self) -> list[dict[str, str]]:
        """Return the sources that are eligible for use right now, as name and label pairs."""
        return self._eligible_now()

    def set(self, choice: str) -> None:
        """Choose for the NEXT task (a task already asked keeps its own). A model that is not eligible now is refused and nothing changes; nothing is substituted."""
        if choice != "auto" and choice not in {item["model_id"] for item in self._eligible_now()}:
            raise CoreError("conflict")
        with self._lock:
            self._choice = choice


class Core:
    _weather_provider: WeatherProvider | None = None  # test seam; None uses the same Open-Meteo provider as the home weather
    _place_fetch: Callable[[str], bytes] | None = None  # test seam for the trip map geocoding; None uses the Open-Meteo fetch
    """Top-level application object that wires together the stores, indexes and services of Atlas."""

    def __init__(self, config: CoreConfig) -> None:
        c = config
        c.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._lock_fd = (
            c.data_dir_lock if c.data_dir_lock is not None else _lock_data_dir(c.data_dir)
        )  # one Core per data folder: taken before any store is opened, held until close() or the process ends
        try:
            self._build(c)
        except BaseException:
            self._close_partial(c)  # ATLAS-CORE-084: every store opened before the failure is closed, then the lock is released
            self._release_lock()
            raise

    def _close_partial(self, c: CoreConfig) -> None:
        """After a failed construction: close what was opened, newest first, each on its own (one failing close never keeps another open)."""
        opened = [*getattr(self, "indexes", {}).values()]
        opened += [getattr(self, name, None) for name in ("memory", "learning", "edits", "tasks", "designation")]
        for store in [s for s in opened if s is not None]:
            try:
                store.close()
            except Exception:  # noqa: BLE001,S112 - best effort: the construction already failed and is re-raised  # nosec B112 - best effort close after a failed start
                continue
        for closer in c.closers:
            try:
                closer()
            except Exception:  # noqa: BLE001,S112  # nosec B112 - best effort close after a failed start
                continue

    def apple_sync(self) -> dict[str, object]:
        """Copy the owner's Apple Calendar, Reminders and Notes into the documents folder, only while the Core's documents grant is current."""
        if self.config.documents is None:
            return {"error": "no_documents_folder"}
        _, root = self.config.documents
        source = load_rules().document_index_source
        return apple_sources.export(
            root,
            apple_sources.EventKitReminders(),
            apple_sources.AppleScriptNotes(),
            permitted=lambda: self.access.permitted(source),
            calendar=apple_sources.EventKitCalendar(),
        )

    def _build_indexes(self, c: CoreConfig) -> dict[str, Any]:
        """One encrypted, guarded index per configured local source type: documents, optional legacy Mail adapters, and the Stage 5 domains (one store and one key per type)."""
        indexes: dict[str, Any] = {}
        try:
            if c.documents is not None:
                name, root = c.documents
                indexes[name] = DocumentIndex(
                    c.data_dir / "documents.db",
                    c.documents_key,
                    root,
                    name,
                    access=self.access,
                    automatic_ocr=c.automatic_document_ocr,
                    folder_file=c.documents_folder_file,
                )
            if c.photos is not None and c.photos_key is not None:
                name, folder = c.photos
                indexes[name] = PhotoIndex(c.data_dir / "photos.db", c.photos_key, folder, name, access=self.access)
            if c.mailbox is not None:
                name, mailbox = c.mailbox
                # The connector may expose a separate attachment reader. It is used only
                # while the distinct mail_attachment grant is current; the ordinary Mail
                # index still stores only the message's permitted understood facts/body.
                if hasattr(mailbox, "attachments_allowed"):
                    setattr(mailbox, "attachments_allowed", lambda: self.access.permitted(load_rules().attachment_type))  # noqa: B010 - optional connector hook
                indexes[name] = MailIndex(c.data_dir / f"{name}.db", c.mail_key, mailbox, name, access=self.access)
            for name, (source, key) in c.records.items():
                readable = WithMonthFigures(source) if name == MONEY_DOMAIN and inspect.getattr_static(source, "records", None) is not None else source
                indexes[name] = MailIndex(c.data_dir / f"{name}.db", key, readable, name, access=self.access)
            for name in OWN_RECORD_SOURCES if c.search_own_records else ():
                if name not in indexes and c.edits_key is not None:
                    key = hmac.new(c.edits_key.encode(), f"atlas own {name} index v1".encode(), hashlib.sha256).hexdigest()  # its own derived key
                    indexes[name] = MailIndex(
                        c.data_dir / f"own-{name}.db", key, OwnRecords(lambda: getattr(self, "edits", None), name), name, access=self.access
                    )
        except BaseException:
            self.indexes = indexes  # the ones already open are closed by the constructor's failure path
            raise
        return indexes

    def _build_ledger(self, c: CoreConfig) -> Ledger | None:
        """The encrypted ledger over the sources the model reads; its key is derived from the documents key, so there is no new Keychain item."""
        read = {name: self.indexes[name] for name in c.understand if name in self.indexes}
        if not read and "gmail" not in c.mail_public_clients:
            return None
        key = hmac.new(c.documents_key.encode(), b"atlas item ledger v1", hashlib.sha256).hexdigest()
        return Ledger(c.data_dir / "ledger.db", key, read, access=self.access)

    def _build(self, c: CoreConfig) -> None:
        self._build_local_sources(c)
        self._build_task_services(c)
        self._build_host_services(c)
        self._initialize_runtime_locks()

    def _build_local_sources(self, c: CoreConfig) -> None:
        self.read_audit = ReadAuditFile(c.data_dir / "read-audit.jsonl")  # GDPR Art. 30: one content-free line per Finance or Health read
        self.mode = _Mode(self._mode_ready)
        self.model_choice = _ModelChoice(self._eligible_choices)
        self.egress = c.egress
        self.config, self.clock = c, c.clock
        self.designation = DesignationStore(c.data_dir / "designation.db", c.designation_key, c.clock, anchor=c.anchor)
        self.designation.verify()
        provider_sources = (
            {source for source in (load_rules().mail_index_source, load_rules().attachment_type) if load_rules().is_provider_backed(source)}
            if c.mail_public_clients
            else set()
        )
        self.access = SourceAccess(self.designation, c.os_permissions, c.clock, provider_backed=provider_sources)
        self.indexes = self._build_indexes(c)
        self.ledger = self._build_ledger(c)
        self._purge_retired_mail(c)
        configured = set(self.indexes)
        if c.mail_public_clients:
            configured.update({load_rules().mail_index_source, load_rules().attachment_type})
        self.designation.allow_configured_sources(configured)
        # PRD-Q05: documents and photos wait for the owner's "Index now", unless the host was set to index each source once it is allowed (DECISIONS, 28 Dec 2026).
        files_and_photos = [source[0] for source in (c.documents, c.photos) if source is not None and not c.index_on_grant]
        self.indexing = IndexingChoice(c.data_dir / "indexing.json", files_and_photos, self.access.grant_id)
        self._refresh_adapter_types()
        self.tasks = TaskStore(c.data_dir / "tasks.db", c.task_key)
        self._host_pressure = "normal"

    def _build_task_services(self, c: CoreConfig) -> None:
        models = ModelStore(c.data_dir / "models", c.manifest, c.model_record_key)
        self.models = models
        notification_key = hmac.new(c.designation_key.encode(), b"atlas notifications file v1", hashlib.sha256).digest()  # PRIV-P3: the state file is sealed
        self._subject_export_key = hmac.new(c.designation_key.encode(), b"atlas subject export v1", hashlib.sha256).digest()  # the export's own derived label
        self._retention_day: date | None = None  # the local day the retention tick last ran
        self.notifications = NotificationCenter(
            c.data_dir / "notifications.json",
            c.notify,
            lambda: c.clock().astimezone(c.timezone),
            self._notification_grant_current,
            key=notification_key,
        )
        self._home_weather = WeatherService(c.data_dir / CONFIG_FILE, OpenMeteoProvider(_open_meteo_fetch, c.data_dir / LOCATION_CACHE))
        self.places = LocationTriggers()  # UC-037: in memory only, so every start has all place reminders off
        self._external_watch_ids = tuple(sorted(catalogue())) if c.secrets is not None and c.edits_key is not None else ()
        watch_sources = [*self.indexes, *(EXTERNAL_PREFIX + name for name in self._external_watch_ids)]
        self.source_watch = SourceWatchers(
            c.data_dir,
            watch_sources,
            self._watcher_permitted,
            c.clock,
            self.notifications.offer,
            c.timezone,
            current_binding=self._watcher_binding,
            prepare_sources=frozenset({load_rules().document_index_source} & self.indexes.keys()),
            prepare_review=self._prepare_watch_review,
            on_change=self._background_event,
            resumed=self._look_again,
            kinds={} if c.photos is None or c.photo_look is None else {c.photos[0]: PHOTO_KINDS},
        )  # UC-038: one watcher per local source, its cadence and budget; a source that is not permitted is not looked at
        for source_type, index in self.indexes.items():
            if hasattr(index, "every"):  # photos are walked at the owner's frequency too
                index.every = partial(self.source_watch.every, source_type)
        self.obligations = Obligations(
            c.data_dir,
            lambda grant: (
                self.source_watch.preparing(load_rules().document_index_source, grant)
                or self.source_watch.runs_in_background(load_rules().document_index_source, grant)
            ),
            self._read_obligation_source,
            self._recorded_payments,
            lambda: c.clock().astimezone(c.timezone).date(),
        )
        document_index = self.indexes.get(load_rules().document_index_source)
        self.invoice_monitor = (
            None
            if document_index is None
            else InvoiceMonitorControl(
                c.data_dir,
                lambda: self.source_watch.preparation_binding(load_rules().document_index_source),
                self.source_watch.preparation_current,
                lambda owner: self.clients.is_owner(owner),  # noqa: PLW0108 - registry is constructed after task services
                document_index.fingerprints,
                document_index.get,
                c.clock,
                goals=self._goal_steps,  # UC-058: the owner's own dated goal steps, when the reviewed plan includes them
                # UC-058: the follow-up plan is the local model's choice from a closed list; a waiting owner request always goes first
                ask_model=lambda text, digest, question, current: answer_picked_text(text, digest, question, current, self.gateway, self.clock),
                payments=self._recorded_payments,  # read only under the current Finance grant, and only when the reviewed plan asks for it
            )
        )
        self.gateway = Gateway(
            models,
            Router(c.manifest.entries()),
            c.runtime,
            signals=lambda: Signals(mode=self.mode.get(), choice=self.model_choice.get()),
            log=c.log,
            foreground_waiting=self._foreground_requested,
            warm_background_only=True,
            max_parallel=1,  # the packaged runtime speaks one framed stream to one isolated worker
            names_kinds=True,  # AUTO-01: under Auto a local model names the kind of question, and the kind picks the model
        )
        self.public_research = ResearchSettings(
            c.data_dir / "public-research.json",
            ResearchGate(c.egress, c.live_network),
            budget=None if c.web_public_pages is None else c.web_public_pages.request_budget,
        )
        self.chat_internet = ChatInternetSwitch(c.data_dir / SWITCH_FILE)
        live_home = LiveHome(lambda: {} if (hub := getattr(self, "connectors", None)) is None else hub.home_energy(), self.access)
        asked_photos = AskedPhotos(self.access)
        self._retriever = _Retriever(self.indexes, yield_to=self._queued_foreground_question, live=live_home)
        self._sources = _Sources(self.indexes, live_home, asked_photos)
        self.service = TaskService(
            Deps(
                self.tasks,
                PolicyEngine(self.access),
                self._retriever,
                self.gateway,
                self._sources,
                c.log,
                clock=c.clock,
                coverage={t: index.coverage for t, index in self.indexes.items()} | (self._live_mail_coverage() if c.mail_public_clients else {}),
                retrieval_started=self._begin_live_reading if c.mail_public_clients else None,
                research_current=self.public_research.snapshot,
                finance_records=self._domain_records(c, MONEY_DOMAIN),
                finance_for_review=self._finance_for_review(c),
                health_records=self._domain_records(c, HEALTH_DOMAIN),
                health_original=self._health_original(c),
                scope=self._open_scope,
                mode=self.mode.get,
                model_choice=self.model_choice.get,
                ledger=self.ledger,
                model_eligible=self._model_eligible,
                personal_source_priority=self._personal_source_priority,
                asked_photo=asked_photos.passage,
                chat_internet=self.chat_internet,  # the owner's "Internet for answers" switch: web_lookup is offered only while it is on
                web_search=lambda query: self.service.public_only_search(query),  # noqa: PLW0108 - the service is made after this; the same public-only search and gates as the Search page
                owner_client_active=self._active_owner_client,
                paired_owner_active=lambda client: (port := getattr(self, "device_operations", None)) is not None and port.is_paired_owner_device(client),
                remember=self._remember_asked,
                memory_facts=self._memory_facts,
                memory_version=self._memory_version,
                watch_current=self.source_watch.preparation_current,
                watch_fingerprints=self._watch_fingerprints,
                commit_with_grants=self.designation.commit_if_grants_current,
                agent_actions=self._agent_actions,
                agent_act=self._agent_act,
                agent_approval=self._agent_approval,
                agent_windows=self._agent_windows,
                derived_read_versions={t: index.ocr_review_version for t, index in self.indexes.items() if isinstance(index, DocumentIndex)},
            )
        )

    def monitor_queue(self) -> dict[str, Any]:
        """PRD-4-03: one read-only queue across the source watchers and the reviewed invoice / follow-up plan, from their durable ledgers. Nothing is looked at."""
        plans = [] if self.invoice_monitor is None else self.invoice_monitor.queue_entries()
        return build_monitor_queue(self.source_watch.listing()["watchers"], plans)

    def _goal_steps(self) -> tuple[GoalStep, ...]:
        """UC-058: every current goal's own words and its steps (not set aside), with the exact version they were read at."""
        if self.memory is None:
            return ()
        steps = []
        for record in self.memory.search("", category="goal", limit=MAX_GOALS)["items"]:
            changed = datetime.fromisoformat(record["updated_at"]).date()
            entries = [(record["memory_id"], record["text"], None, True)]
            entries += [
                (f"{record['memory_id']}:{item['milestone_id']}", item["title"], item["due"], item["state"] == "open")
                for item in self.memory.goal_plan(record["memory_id"])[1].get("milestones", [])
                if item["state"] != "set_aside"
            ]
            for identity, title, due, unfinished in entries:
                version = hashlib.sha256(f"{record['version']}\n{title}\n{due}".encode()).hexdigest()
                steps.append(GoalStep(identity, title, None if due is None else date.fromisoformat(due), unfinished, version, changed))
        return tuple(steps)

    def _agent_actions(self) -> Mapping[str, Any]:
        return {} if self.action_gateway is None else {spec.name: spec for spec in self.action_gateway.specs()}

    def _agent_act(self, action: str, payload: dict[str, Any], key: str, owner_active: Callable[[], bool]) -> Mapping[str, Any]:
        """UC-030: one planned step, proposed exactly as an owner action is: a consequential one is held in the approval queue."""
        if self.operations is None:
            return {"status": "refused"}
        if action.startswith("desktop."):  # DSK-02: outside the owner's session nothing is even drafted for approval; the step log says why
            app, window = str(payload.get("app", "")), str(payload.get("window", ""))
            if not self.desktop.session.allows(app, window):
                self.desktop.session.record_step(action, app, window, "outside_desktop_session")
                return {"status": "refused"}
        return self.operations.act(action, payload, key, None, owner_active=owner_active)

    def _agent_windows(self) -> list[tuple[str, str]]:
        """DSK-02: the windows the planner may name: the owner's chosen ones, only while the session is on."""
        status = self.desktop.status()
        return [(row["app"], row["window"]) for row in status["chosen"]] if status["state"] == "on" else []

    def _agent_approval(self, approval_id: str) -> str | None:
        rows = [] if self.operations is None else self.operations.approval_history(approval_id)["items"]
        state = next((str(row["state"]) for row in rows if row["approval_id"] == approval_id), None)
        if state == "used" and self.action_gateway is not None:  # DSK-02: an approved step that then did not run is not shown as done
            results = [entry.outcome for entry in self.action_gateway.audit if entry.approval_id == approval_id and entry.outcome != "needs_approval"]
            if results and results[-1] == "failed":
                return "failed"
        return state

    def _build_host_services(self, c: CoreConfig) -> None:
        # DSK-01: off until the owner enables it through the owner routes. Built first: the desktop actions are bound to this one session.
        lister = c.desktop_lister or mac_windows
        self.desktop = DesktopPort(DesktopSession(lister), lister)
        for source_type, index in self.indexes.items():  # a revocation removes the index AND what tasks derived from it
            self.designation.register_purge(source_type, self._purger(source_type, index))
        self.consent = ConsentService(
            self.designation, self.access, self.indexes, c.os_requester, look_now=self.source_watch.look_now, indexing=self.indexing, progress=self._progress
        )
        self.clients = c.clients or ClientRegistry(path=c.data_dir / "clients.json")
        self.operations = self._build_operations(c)
        text_egress = c.web_public_pages
        self.web = (
            None
            if text_egress is None and (self.action_gateway is None or c.web_engine is None)
            else WebReader(c.data_dir, c.web_engine, self.action_gateway, clock=c.clock, text_egress=text_egress)
        )
        self.connectors = (
            None
            if (self.action_gateway is None or c.secrets is None)
            else ConnectorHub(
                self.action_gateway,
                c.secrets,
                c.connector_adapters,
                stop_watch=self.source_watch.disconnect_external,
                clock=c.clock,
                owner_is_active=self.clients.is_owner,
                on_link_written=self._record_bridge_switch,
                generation_path=c.data_dir / "connector-generations.json",
            )
        )
        # CON-01: the owner's MCP adapter registration (declare, verify, approve, install) is served only where the connector hub exists
        self.mcp_adapters = None if self.connectors is None else McpOwnerPort(McpServers(), self.connectors)
        # UC-027: the Core's own last-check time is sealed in the data folder, keyed from the mail index key (its own derived label)
        check_key = hmac.new(c.mail_key.encode(), b"atlas mail check history v1", hashlib.sha256).digest()
        mail_sessions = ProviderMailSession(ProviderMailSearch(), history=SealedFileHistory(c.data_dir / "core-mail-checks.sealed", check_key))
        self.direct_mail = DesktopMailPort(
            c.mail_public_clients,
            mail_sessions,
            ProviderMailConnect(mail_sessions, sign_in=c.gmail),
            answer=lambda text, snap, attachments, question, current: answer_provider_message_with_attachments(
                text, snap, attachments, question, current, self.gateway, self.clock
            ),
            compare=lambda mail, mail_sha, doc, doc_sha, question, current: compare_provider_and_picked_text(
                mail, mail_sha, doc, doc_sha, question, current, self.gateway, clock=self.clock
            ),
            domain=self._answer_mail_domain,
            attachment_authority=self._mail_attachment_authority,
        )
        self.mail_mirror, self.live_mail = self._build_mail_reading(c, mail_sessions)
        self._read_mail_into_ledger()
        self.mail_outbox = self._build_mail_outbox(c, mail_sessions)
        if c.mail_public_clients:
            self._follow_mail_links()
        if c.mail_public_clients:
            self._retriever.set_live_mail(self.live_mail)
            self._sources.set_live_mail(self.live_mail)
            self.consent.set_live_mail(self.live_mail)
        if self.action_gateway is not None:
            self.action_gateway.seal_registry()
        self.device_operations = self._build_devices(c)
        self._build_owner_services(c)
        self.heating_schedule = (
            HeatingSchedule(
                gateway=self.action_gateway,
                read=self.connectors.home_device_state,
                binding=lambda: self._watcher_binding(EXTERNAL_PREFIX + "home"),
                clock=c.clock,
                load=self.edits.read_heating_program,
                save=self.edits.write_heating_program,
                owner_is_active=self.clients.is_owner,
            )
            if self.action_gateway is not None and self.connectors is not None and self.edits is not None
            else None
        )
        self.api = self._build_api(c)
        self.api.mail_outbox, self.api.mail_mirror = self.mail_outbox, self.mail_mirror

    def _initialize_runtime_locks(self) -> None:
        self.server: UnixServer | None = None
        self._written: dict[str, int | None] = {}  # each own store's change count when it was last looked at
        self._read_again_at = 0.0  # when the reading agent may try again after the model could not be used
        self._reply_again_at = 0.0
        self._earlier_photos: EarlierPhotos | None = None  # open only while photos are being looked up in it
        self._own_change: set[str] = set()  # due only because the owner saved something in Atlas, so nothing outside it is read
        self._scanned: dict[str, datetime] = {}
        self._watched: float | None = None
        self._task_lock = threading.Lock()
        self._maintenance_lock = threading.Lock()
        self._interactive_running = threading.Event()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._lifecycle_lock = threading.RLock()
        self._listener: threading.Thread | None = None
        self._listener_stop: threading.Thread | None = None
        self._remaining_closers: list[Callable[[], None]] | None = None

    def _build_owner_services(self, c: CoreConfig) -> None:
        self.changes = None if self.edits is None else ChangeLog(self.edits, self.indexes, c.clock, self.access)
        # UC-029 priority marks name a message in a local mail index (ids and versions only). Gmail is read live and has no index, so it offers none.
        mail = self.indexes.get(c.mailbox[0]) if c.mailbox is not None else None
        self.priority_briefing_mail = (
            PriorityBriefingMail(self.edits, lambda: self.access.grant_id(mail.source_type), mail.priority_metadata, c.clock)
            if self.edits is not None and isinstance(mail, MailIndex)
            else None
        )
        self.briefing = BriefingService(c.data_dir, self._briefing_sources(c), c.clock, self.notifications.offer, c.timezone)
        self.backups = None if c.backups is None else BackupSchedule(c.data_dir, c.backups, c.clock, tz=c.timezone, storage_allows=self._backup_storage_allows)
        self.memory = None if c.memory_key is None else MemoryStore(c.data_dir / "memory.db", c.memory_key, c.clock, source_binding=self._memory_source_binding)
        self.learning = (
            None
            if c.memory_key is None
            else LearningStore(
                c.data_dir / "learning.db",
                hmac.new(c.memory_key.encode("utf-8"), b"atlas-learning-store-v1", hashlib.sha256).hexdigest(),
                c.clock,
            )
        )
        if c.updates is not None:
            c.updates.data_schemas = c.updates.data_schemas or current_schemas  # the rollback schema check
            c.updates.backup = (
                None if self.backups is None else self.backups.backup_for_update
            )  # the pre-update backup policy: an update is installed only after a verified backup

    def _answer_reviewed_domain(
        self,
        body: dict[str, Any],
        owner_current: Callable[[], bool],
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        request = ReviewedDomainRequest(body["text"], body["original_sha256"], body["question"], body["domain"], body["grant_id"])
        report, current = self._reviewed_domain(request.domain).answer(request, owner_current)
        index = self.indexes.get(request.domain)
        if index is None:
            return report, current
        seen = index.coverage()  # UC-001: what was searched, as counts only; the owner's reviewed text is one item, always read whole
        complete = bool(seen["complete"]) and not report.get("search_limit_reached")  # PRD-Q09: a search at its limit is never complete
        return report | {
            "coverage": [
                {"source_type": request.domain, "total": seen["total"], "searched": seen["searched"], "complete": complete},
                {"source_type": load_rules().document_index_source, "total": 1, "searched": 1, "complete": True},
            ]
        }, current

    def _answer_restricted_domain(
        self,
        body: dict[str, Any],
        owner_current: Callable[[], bool],
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        """G-021 / PRD-O02: the grant is read now and again at delivery; the owner check is the API's. A grant that changes in between refuses the answer."""
        domain = body["domain"]
        grant = self.access.grant_id(domain)
        picked = body.get("record_ids")
        lines = body["lines"] if picked is None else self._picked_record_lines(domain, picked)
        envelope = answer_domain_question(domain, lines, body["question"], self.access.grant_id, self.gateway, self.clock, numbered=picked is not None)

        def current() -> bool:
            if grant is None or self.access.grant_id(domain) != grant:
                return False
            if picked is None:
                return True
            try:
                return self._picked_record_lines(domain, picked) == lines  # a picked record that changed or was removed is not answered from
            except CoreError:
                return False

        return envelope, current

    def _picked_record_lines(self, domain: str, ids: list[str]) -> list[str]:
        """PRD-O02: exactly the stored records the owner picked, read only under this domain's grant AND the platform permission."""
        if PolicyEngine(self.access).decide([domain], self.clock())[1] is None:
            raise CoreError("source_denied")
        read = self._domain_records(self.config, domain)
        if read is None:
            raise CoreError("not_found")
        configured = self.config.records[domain][0]
        entries = configured.owner_medication_entries(ids) if domain == HEALTH_DOMAIN and isinstance(configured, StoredRecords) else []
        return stored_lines(ids, [record for record in read() if record.domain == domain], entries)

    def _build_mail_reading(self, c: CoreConfig, sessions: ProviderMailSession) -> tuple[MailMirror | None, Any]:
        """How chat, pages and citations read mail: Gmail from its encrypted local copy (kept by a background sync), Outlook live."""
        others = tuple(name for name in c.mail_public_clients if name != "gmail")
        live = LiveMailEvidence(self.direct_mail, self.clients, self.access, others)
        if "gmail" not in c.mail_public_clients:
            return None, live
        mirror = MailMirror(
            c.data_dir / MIRROR_FILE,
            hmac.new(c.mail_key.encode(), b"atlas mail mirror v1", hashlib.sha256).hexdigest(),
            clients=self.clients,
            access=self.access,
            link=self.direct_mail,
            sessions=sessions,
            transport=connector_request,
            yield_to=self._mail_sync_yields,
            every=lambda: self.source_watch.every(load_rules().mail_index_source),
        )
        return mirror, MirroredAndLive(mirror, live) if others else mirror

    def _build_mail_outbox(self, c: CoreConfig, sessions: ProviderMailSession) -> MailOutbox | None:
        """Gmail drafts and sending: the send action exists only here, behind the gateway's per-message approval."""
        if self.mail_mirror is None:
            return None
        outbox = MailOutbox(
            DraftStore(c.data_dir / "mail-drafts", hmac.new(c.mail_key.encode(), b"atlas mail drafts v1", hashlib.sha256).digest()),
            owner=self._mail_owner,
            sessions=sessions,
            link=self.direct_mail,
            transport=connector_request,
            reply_seed=self.mail_mirror.reply_seed,
            clock=c.clock,
        )
        if self.action_gateway is not None:
            outbox.register(self.action_gateway)
        return outbox

    def _follow_mail_links(self) -> None:
        """Owner rule: connecting mail is the consent to read it; disconnecting withdraws it and deletes the copy. Sending is approved per message."""
        rules = load_rules()
        self.designation.register_purge(rules.mail_index_source, partial(self._forget_mail, rules.mail_index_source))
        self.designation.register_purge(rules.attachment_type, partial(self._forget_mail, rules.attachment_type))
        self.direct_mail.on_link_change(self._allow_mail_reading, self._withdraw_mail_reading)

    def _read_mail_into_ledger(self) -> None:
        """The Gmail copy and its files are read in full like every other source."""
        if self.mail_mirror is None or self.ledger is None:
            return
        rules = load_rules()
        for source_type in (rules.mail_index_source, rules.attachment_type):
            self.ledger.add_source(source_type, MirrorSource(self.mail_mirror, source_type))

    def _forget_mail(self, source_type: str) -> None:
        """A withdrawn mail grant deletes the copy (or its files) and what was read from it."""
        if self.mail_mirror is not None:
            (self.mail_mirror.purge if source_type == load_rules().mail_index_source else self.mail_mirror.drop_files)()
        if self.ledger is not None:
            self.ledger.purge(source_type)

    def _allow_mail_reading(self, _provider: str, fresh: bool) -> None:
        """Grant the mail sources. After a restart (not fresh) only a source never decided is granted: a withdrawal stays withdrawn."""
        rules = load_rules()
        self.designation.run_pending_purges()
        wanted = {
            source
            for source in (rules.mail_index_source, rules.attachment_type)
            if self.designation.lifecycle(source) != "enabled" and (fresh or self.designation.lifecycle(source) == "not_configured")
        }
        if not wanted:
            return
        try:
            self.designation.apply(OnboardingDecision(enable=frozenset(wanted)), f"mail-{uuid.uuid4().hex}")
        except DesignationError as error:
            logging.getLogger(__name__).warning("mail consent was not recorded: %s", type(error).__name__)

    def _withdraw_mail_reading(self, owner: str, provider: str) -> None:
        if provider == "gmail" and self.mail_mirror is not None:
            self.mail_mirror.purge()
            if self.ledger is not None:  # the copy is gone, so nothing read from it stays
                for source_type in (load_rules().mail_index_source, load_rules().attachment_type):
                    self.ledger.purge(source_type)
        if any(self.direct_mail.linked(owner, other) for other in self.config.mail_public_clients if other != provider):
            return  # another connected account is still read under these grants
        rules = load_rules()
        for source in (rules.attachment_type, rules.mail_index_source):
            self.designation.withdraw(source, f"mail-{uuid.uuid4().hex}")

    def _mail_owner(self) -> str | None:
        owner = self.clients.active_owner()
        return owner if isinstance(owner, str) and self.clients.is_owner(owner) else None

    def _look_again(self, source_type: str) -> None:
        """The owner saved a source's update choice or pressed Update now: its files, and the mail copy, are looked at without waiting."""
        self.indexing.choose(source_type)
        index = self.indexes.get(source_type)
        if index is not None and hasattr(index, "request_scan"):
            index.request_scan()
        if source_type == load_rules().mail_index_source and self.mail_mirror is not None:
            self.mail_mirror.look_now()

    def _progress(self, source_type: str, report: Mapping[str, Any]) -> Mapping[str, Any]:
        """What the status bar counts: mail and its attachments as copied, and photos as looked at."""
        rules, index = load_rules(), self.indexes.get(source_type)
        mirror = getattr(self, "mail_mirror", None)
        if source_type == rules.mail_index_source and mirror is not None:
            parts = [mirror.coverage(kind) for kind in (source_type, rules.attachment_type)]
            return {
                **report,
                **{key: sum(part[key] for part in parts) for key in ("searched", "total", "pending", "failed")},
                "scan_complete": parts[0]["scan_complete"],
            }
        if self.config.photo_look is not None and isinstance(index, PhotoIndex):
            waiting = index.waiting()
            return {**report, "searched": report["total"] - waiting, "pending": waiting}
        return report

    def _mail_sync_yields(self) -> bool:
        """The mail copy waits while the owner's question runs or the computer is critically low on memory."""
        return self._host_pressure == "critical" or self._foreground_requested()

    def _live_mail_coverage(self) -> dict[str, Callable[[], dict[str, Any]]]:
        """Coverage for the live mail sources; the reader is built after the task service, so it is looked up when asked."""
        rules = load_rules()
        return {kind: partial(self._live_coverage_of, kind) for kind in (rules.mail_index_source, rules.attachment_type)}

    def _live_coverage_of(self, source_type: str) -> dict[str, Any]:
        return self.live_mail.coverage(source_type)

    def _begin_live_reading(self) -> None:
        self.live_mail.begin_reading()

    def _purge_retired_mail(self, c: CoreConfig) -> None:
        """Mail stays at the provider now: an upgraded installation still holds the removed mail index and attachment text, so they are deleted."""
        if load_rules().mail_index_source in self.indexes:  # a configured local mail adapter still owns these files
            return
        left = purge_retired(c.data_dir, files=("mail.db", "mail.db-wal", "mail.db-shm", "mail.db-journal"), directories=("mail-attachments",))
        if left:
            logging.getLogger(__name__).warning("retired mail data could not be removed: %d item(s)", len(left))

    def _mail_attachment_authority(self, owner: str, owner_current: Callable[[], bool]) -> Callable[[], bool] | None:
        """Bind a live attachment read to the same owner plus distinct Mail and Mail Attachments grant generations."""
        try:
            return bind_review_authority(
                load_rules().mail_index_source,
                load_rules().attachment_type,
                self.access.grant_id,
                self.access.retain_granted,
                lambda: owner_current() and self.clients.is_owner(owner),
            )
        except AttachmentRefused:
            return None

    def _answer_mail_domain(
        self,
        text: str,
        original: str,
        body: dict[str, Any],
        current: Callable[[], bool],
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        document = ReviewedDocument(body["document_text"], body["document_sha256"]) if "document_text" in body else None
        request = ReviewedDomainRequest(text, original, body["question"], body["domain"], body["grant_id"], document)
        result, valid = self._reviewed_domain(request.domain).answer(request, current, provider_message=True)
        return {key: value for key, value in result.items() if key != "file_quotes"} | {"mail_quotes": result["file_quotes"]}, valid

    def _reviewed_domain(self, domain: str) -> ReviewedDomainAsk:
        scoped = {kind: index for kind, index in self.indexes.items() if kind == domain and load_rules().is_restricted(kind)}
        return ReviewedDomainAsk(
            _Sources(scoped), PolicyEngine(self.access), _Retriever(scoped, yield_to=self._queued_foreground_question), self.gateway, self.clock
        )

    def _active_owner_client(self, client: str) -> bool:
        return self.clients.is_owner(client)

    def _personal_source_priority(self, question: str, eligible: frozenset[str]) -> tuple[str, ...]:
        return self.memory.context_source_priority(question, eligible) if self.memory is not None else ()

    def _remember_asked(self, fact: str, topic: str, client: str) -> str | None:
        """A fact the owner asked for in the chat, kept as the owner's own statement (a preference, so every later question is answered with it). Asked twice,
        it is kept once. Settings, Memory shows it and can change or delete it."""
        if self.memory is None:
            return None
        same = next((item for item in self.memory.search(fact)["items"] if item["text"] == fact), None)
        if same is not None:
            return str(same["memory_id"])
        try:
            made = self.memory.remember(fact, topic=topic or None, category="preference", owner_active=lambda: self.clients.is_owner(client))
        except CoreError:
            return None  # the answer then says nothing was saved
        return str(made["memory_id"])

    def _memory_facts(self, text: str) -> list[dict[str, Any]]:
        return self.memory.relevant_facts(text) if self.memory is not None else []

    def _memory_version(self, memory_id: str) -> int | None:
        if self.memory is None:
            return None
        try:
            return int(self.memory.get(memory_id)["version"])
        except CoreError:
            return None

    def _own_ordinary_task(self, task_id: str, client: str) -> tuple[str, str]:
        """UC-059: a goal or a proposed fact may rest only on the owner's own question in an ordinary chat, never on a temporary one. Returns that question's
        text and the time it was asked (UC-051: a question asked before the goal's current priority was set is stale)."""
        if self.tasks.creator(task_id) != client:
            raise CoreError("not_found")
        if self.service.is_temporary(task_id):
            raise CoreError("conflict", task_id)
        return self.tasks.objective(task_id), self.tasks.asked_at(task_id)

    def _facts_used_by(self, task_id: str, client: str) -> list[tuple[str, int]]:
        """PRD-P05: the saved facts the answer used, each with the version that answer used."""
        self._own_ordinary_task(task_id, client)
        used = self.service.answer_v11(task_id).get("used_context") or {"facts": []}
        return [(fact["memory_id"], fact["version"]) for fact in used["facts"]]

    def _goal_book(self, c: CoreConfig) -> GoalBook | None:
        """UC-051: goals and milestones over the memory store."""
        if self.memory is None:
            return None
        return GoalBook(
            self.memory,
            citation=self.service.memory_citation,
            binding=self._memory_source_binding,
            preview=self.service.saved_memory_source,
            own_task=self._own_ordinary_task,
            clock=self.clock,
            today=lambda: self.clock().astimezone(c.timezone).date(),
            focus_quotes=lambda text, digest, question, current: answer_picked_text(text, digest, question, current, self.gateway, self.clock),
        )

    def _fact_proposals(self) -> FactProposals | None:
        """PRD-P05: a fact proposed from the owner's feedback, chosen by the same exact-quote check as a question about one picked text."""
        if self.memory is None:
            return None
        return FactProposals(
            self.memory,
            quotes=lambda text, digest, question, current: answer_picked_text(text, digest, question, current, self.gateway, self.clock),
            used_facts=self._facts_used_by,
            clock=self.clock,
        )

    def _memory_source_binding(self, source_id: str) -> tuple[str, str] | None:
        for source_type, index in self.indexes.items():
            grant = self.access.grant_id(source_type)
            if grant is None:
                continue
            source = index.get(source_id)
            if source is not None and source_type in self.access.retain_granted({source_type: grant}):
                return grant, source.version_sha256
        return None

    def _bootstrap_gate(self, c: CoreConfig) -> BootstrapGate | None:
        if self.clients.has_owner():
            return None
        if c.bootstrap_code is None and not c.open_bootstrap:
            raise ValueError("no owner client is enrolled: start the Core with a one-time bootstrap code")
        return BootstrapGate(c.bootstrap_code) if c.bootstrap_code is not None else None

    def _public_read_api_ports(self) -> dict[str, Any]:
        return {
            "web": self.web,
            "research_settings": self._research_settings_with_chat,
            "set_research_settings": self.public_research.set,
            "set_chat_internet": self.chat_internet.set,
        }

    def _research_settings_with_chat(self) -> dict[str, Any]:
        """The public-search status plus the owner's "Internet for answers" switch (off by default)."""
        return {**self.public_research.status(), "chat_internet": self.chat_internet.get()}

    def _build_api(self, c: CoreConfig) -> CoreApi:
        """Wire the service ports and single-owner startup gate into the API edge."""
        hub = self.connectors  # bound once, so the lambda below keeps the not-None check the condition made
        self._energy_rooms = (
            EnergyRooms(
                self.edits,
                lambda: hub.link_identity("home"),
                hub.home_energy,
                lambda: self.clock().astimezone(c.timezone).date(),
            )
            if self.edits is not None and hub is not None
            else None
        )
        return CoreApi(
            self.service,
            self.clients,
            c.log,
            c.clock,
            consent=self.consent,
            bootstrap=self._bootstrap_gate(c),
            mode=self.mode,
            model_choice=self.model_choice,
            ops=self.operations,
            devices=self.device_operations,
            updates=c.updates,
            connectors=self.connectors,
            adapters=self.mcp_adapters,
            direct_mail=self.direct_mail,
            task_plan=lambda body: plan_owner_task(self.gateway, body, self.model_choice.get()),
            picked_text_answer=lambda text, snap, question, current, turns=(), extracts=False: answer_picked_text(
                text, snap, question, current, self.gateway, self.clock, choice=self.model_choice.get(), turns=turns, extracts=extracts
            ),  # PRD-4-06: the owner's choice is named in the reply
            offline_sample=lambda current: answer_offline_sample(current, self.gateway, self.clock),
            chat_plan=lambda question, sources, current: plan_lookups(question, sources, current, self.gateway, self.clock, choice=self.model_choice.get()),
            reviewed_domain_ask=self._answer_reviewed_domain,
            restricted_domain_answer=self._answer_restricted_domain,
            **self._public_read_api_ports(),
            storage=self._storage_status,
            index_rebuild=self._request_index_rebuild,
            photo_timeline=self._photo_timeline,
            photo_shown=self._photo_shown,
            photo_groups=self._photo_groups,
            finance_entry=self._finance_entry,
            finance_review=self._finance_review,
            travel_evidence=self._travel_evidence,
            trip_weather=self._trip_weather,
            trip_map=self._trip_map,
            trip_records=self._trip_record_rows,
            day=self._day,
            bank_statement_import=self._import_bank_statement,
            saved_portfolio=self._saved_portfolio,
            connected_portfolio=self._connected_portfolio,
            heating_schedule=self.heating_schedule,
            household=None
            if self.edits is None
            else Household(
                self.edits,
                lambda: self.clock().astimezone(c.timezone).date(),
                lambda: owner_preferences(self.memory),
                self._energy_rooms,
                meal_prepare=lambda text, digest, question, current: answer_picked_text(text, digest, question, current, self.gateway, self.clock),
                meal_goals=lambda: owner_goals(self.memory),
            ),
            health_entry=lambda body, grant, owner_active: self._add_health_reading(c, body, grant, owner_active),
            restricted_grant=self.access.grant_id,
            mail_attachment_granted=lambda: self.access.grant_id(load_rules().attachment_type) is not None,
            read_audit=self.read_audit.record,
            sources_status=lambda: build_sources(self._sources_facts(), load_rules().connectable_sources),
            weather=self._home_weather.status,
            subject_export=self._export_subject_records,
            x_timeline=c.x_timeline,
            calendar_plan=self._calendar_windows if self.edits is not None else None,
            native_calendar_targets=None if self.native_calendar_blocks is None else self.native_calendar_blocks.targets,
            reveal_source=self._reveal_document,
            attention_source=self._attention_document,
            record_document=self._record_document,
            diagnostics=lambda: status_payload(self, c.disk_usage),
            host_pressure=self._set_host_pressure,
            desktop=self.desktop,
            reconcile_statement=self._reconcile_statement,
            notifications=self.notifications,
            capabilities=self.capabilities,
            selected_attachments=None,
            mail_attachment_access=None,
            changes=self.changes,
            backups=self.backups,
            briefing=self.briefing,
            briefing_authority=self._briefing_reply_authority,
            briefing_mail_mark=None if self.priority_briefing_mail is None else self.priority_briefing_mail.mark,
            watchers=self.source_watch,
            invoice_monitor=self.invoice_monitor,
            obligations=self.obligations.items,
            places=self.places,
            place_fix=self._place_fix,
            memory=self.memory,
            memory_erase_fault=self._take_memory_erase_fault,
            goals=self._goal_book(c),
            fact_proposals=self._fact_proposals(),
            learning=self.learning,
            occasions=None
            if self.memory is None
            else OccasionsAdapter(
                self.memory,
                lambda: self.clock().astimezone(c.timezone).date(),
                None if c.drafts_key is None else DraftStore(c.data_dir / "drafts", c.drafts_key),
            ),
            workspace=Workspace(self.tasks, self.service, self.edits, lambda: self.clock().astimezone(c.timezone), self.access.grant_id),
        )

    def _reveal_document(self, task_id: str, index: int, expected_version: str) -> str:
        cited = self.service.passage(task_id, index)["evidence"]
        kind = load_rules().document_index_source
        source = self.indexes.get(kind)
        if cited["source_type"] != kind or not isinstance(source, DocumentIndex):
            raise CoreError("not_found")
        if cited["version_sha256"] != expected_version:
            raise CoreError("conflict")
        grant = self.access.grant_id(kind)
        if grant is None:
            raise CoreError("source_denied")
        path = source.reveal_path(cited["source_id"], expected_version)
        if path is None:
            raise CoreError("conflict")
        if kind not in self.access.retain_granted({kind: grant}):
            raise CoreError("source_denied")
        if self.service.passage(task_id, index)["evidence"] != cited or kind not in self.access.retain_granted({kind: grant}):
            raise CoreError("source_denied")
        return path

    def _record_document(self, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, str]:  # noqa: PLR0912 - one branch per domain and action
        """UC-057: the stored original of one Finance transaction or trip. Attaching takes the document behind a checked citation (never a
        typed path); opening it needs the record's own permission and the current Documents permission, at the version that was attached."""
        domain, record_id = body["domain"], body["record_id"]
        kind = load_rules().document_index_source
        if domain == MONEY_DOMAIN:
            configured, grant = self.config.records.get(MONEY_DOMAIN), self.access.grant_id(MONEY_DOMAIN)
            if configured is None or not isinstance(configured[0], StoredRecords):
                raise CoreError("not_found")
            if grant is None:
                raise CoreError("source_denied")
            money, can_commit = configured[0], self._money_commit(grant, owner_active)
            read, write = (lambda: money.document_ref(record_id)), (lambda ref: money.set_document_ref(record_id, ref, can_commit))
        else:
            edits = self.edits
            if edits is None:
                raise CoreError("not_found")

            def can_commit(commit: Callable[[], None]) -> bool:
                if not owner_active():
                    return False
                commit()
                return True

            read = lambda: edits.get(record_id, domain=domain).record.fields.get(DOCUMENT_REF, "")  # noqa: E731
            write = lambda ref: edits.set_document_ref(record_id, domain, ref, can_commit)  # noqa: E731
        try:
            if body["action"] == "attach":
                self._reveal_document(body["task_id"], body["citation_index"], body["expected_version"])  # permitted, current and on disk
                cited = self.service.passage(body["task_id"], body["citation_index"])["evidence"]
                write(f"{cited['source_id']}:{body['expected_version']}")
                return {"state": "attached"}
            if body["action"] == "remove":
                write("")
                return {"state": "removed"}
            source_id, _, version = read().partition(":")
        except StoreError as error:
            raise CoreError(error.code if error.code in ("source_denied", "not_found") else "conflict") from None
        if not source_id:
            return {"state": "none"}
        index, held = self.indexes.get(kind), self.access.grant_id(kind)
        if not isinstance(index, DocumentIndex):
            raise CoreError("not_found")
        if held is None:
            raise CoreError("source_denied")
        path = index.reveal_path(source_id, version)
        if path is None:
            raise CoreError("conflict")  # changed or removed since it was attached
        if kind not in self.access.retain_granted({kind: held}):
            raise CoreError("source_denied")
        return {"state": "open", "path": path, "version_sha256": version}

    def _attention_document(self, record_id: str, key: str) -> dict[str, str]:
        """The original of one listed invoice, by the Core's source id and version; a changed, removed or unlisted version is a conflict."""
        kind = load_rules().document_index_source
        source, grant = self.indexes.get(kind), self.access.grant_id(kind)
        if not isinstance(source, DocumentIndex):
            raise CoreError("not_found")
        if grant is None:
            raise CoreError("source_denied")
        version = self.obligations.version(record_id, key)
        path = None if version is None else source.original_path(record_id, version)
        if kind not in self.access.retain_granted({kind: grant}):
            raise CoreError("source_denied")
        if version is None or path is None:
            raise CoreError("conflict")
        return {"record_id": record_id, "path": path, "content_sha256": version}

    def _calendar_windows(self, request: dict[str, Any]) -> dict[str, Any]:
        if self.edits is None:
            raise CoreError("not_found")
        requested = calendar_selection(request, self.clock())
        own = [(row.record.fields.get("starts"), row.record.fields.get("ends")) for row in self.edits.in_domain("calendar")]
        if not requested.apple:
            return calendar_suggestions(requested, own, None)
        grant = self.access.grant_id("calendar")
        busy = self._native_calendar_windows(requested) if grant is not None else None
        body = calendar_suggestions(requested, own, busy)
        if grant is None or "calendar" not in self.access.retain_granted({"calendar": grant}):
            return calendar_suggestions(requested, own, None)
        return body

    def _native_calendar_windows(self, requested: CalendarWindow) -> list[tuple[str, str]] | None:
        target = self.config.records.get("calendar")
        native = getattr(target[0], "busy_snapshot", None) if target is not None else None
        if not callable(native):
            return None
        try:
            return native(requested.starts, requested.ends)
        except Exception:  # noqa: BLE001 - no provider error or event text is surfaced to the planner
            return None  # no native availability was established

    def _briefing_reply_authority(self) -> Callable[[], bool]:
        """Capture metadata only; rechecking never rereads a briefing's source records."""
        changes_current = self.changes.authorization_snapshot() if self.changes is not None else (lambda: True)

        def binding() -> tuple[str | None, ...]:
            hub = self.connectors
            return (
                self.access.grant_id(MONEY_DOMAIN),
                self.access.grant_id(load_rules().mail_index_source),
                None if hub is None else hub.watcher_binding("weather"),
                None if hub is None else hub.watcher_binding("travel"),
            )

        original = binding()
        return lambda: changes_current() and binding() == original

    def _briefing_sources(self, c: CoreConfig) -> BriefingSources:
        """What a briefing reads (UC-014, UC-029): the attention list, the owner's own calendar, notes and travel records, unusual expenses through the
        Finance summary (which checks the Finance grant itself) and the change log. Each is absent when this Core does not have it."""
        edits = self.edits

        def own_records() -> list[tuple[str, str, str, Mapping[str, Any]]]:
            if not (edits is not None):
                raise RuntimeError("invariant violated")
            return [
                (s.record.domain, s.record.record_id, s.record.title, dict(s.record.fields))
                for d in ("calendar", "notes", "travel", "inventory", "admin", "projects", "commitments")
                for s in edits.in_domain(d)
            ]

        return BriefingSources(
            attention=None if self.operations is None else self.operations.attention,
            records=None if edits is None else own_records,
            finance=self.service.finance_summary if MONEY_DOMAIN in c.records else None,
            changes=None if self.changes is None else self.changes.summary,
            bills=self._briefing_bills if MONEY_DOMAIN in c.records else None,
            finance_stamp=lambda: self.access.grant_id(MONEY_DOMAIN),
            optional_sections={
                "priority_mail": self.priority_briefing_mail.collect if self.priority_briefing_mail is not None else briefing_unavailable,
                "connected_weather": lambda: self._connected_briefing("weather"),
                "connected_travel_updates": lambda: self._connected_briefing("travel"),
            },
        )

    def _connected_portfolio(self, owner_active: Callable[[], bool]) -> tuple[dict[str, Any], Callable[[], bool]]:
        hub, grant = self.connectors, self.access.grant_id(MONEY_DOMAIN)
        if grant is None:
            return {"status": "not_permitted"}, owner_active
        binding = hub.watcher_binding("brokerage") if hub is not None else None
        if hub is None or binding is None:
            return {"status": "not_connected"}, owner_active

        def current() -> bool:
            return hub.watcher_binding("brokerage") == binding and MONEY_DOMAIN in self.access.retain_granted({MONEY_DOMAIN: grant}) and owner_active()

        if not current():
            return {"status": "not_permitted"}, current
        raw = hub.investment_report()
        if raw is None:
            return {"status": "unavailable"}, current
        result = connected_portfolio_summary(raw, self.clock())
        if not current():
            return {"status": "not_permitted"}, current
        return result, current

    def _connected_briefing(self, connector: str) -> dict[str, Any]:
        hub = self.connectors
        if hub is None:
            return briefing_unavailable()
        binding = hub.watcher_binding(connector)
        if binding is None:
            return briefing_unavailable()
        reply = hub.briefing_status(connector)
        now = self.clock()
        view = connected_weather(reply, now) if connector == "weather" else connected_travel(reply, now)
        return view if hub.watcher_binding(connector) == binding else briefing_unavailable("not_permitted")

    def _briefing_bills(self) -> dict[str, Any] | None:
        read = self._domain_records(self.config, MONEY_DOMAIN)
        if read is None:
            return None
        grant = self.access.grant_id(MONEY_DOMAIN)
        if grant is None:
            return {"state": "denied"}
        review = self._finance_for_review(self.config)
        records, links = review() if review is not None else (read(), {})
        confirmed: set[str] = set()
        if links:
            try:
                confirmed = currently_confirmed_bills(records, transactions(records), links)
            except CalcError:
                confirmed = set()  # do not hide a bill if the underlying payment evidence is inconsistent
        rows = [
            {"id": row.record_id, "date": row.date, "title": row.title}
            for row in records
            if row.domain == MONEY_DOMAIN and row.fields.get("kind") == "planned_bill" and row.record_id not in confirmed
        ]
        if MONEY_DOMAIN not in self.access.retain_granted({MONEY_DOMAIN: grant}):
            return {"state": "denied"}
        return {"state": "ready", "bills": rows}

    @staticmethod
    def _finance_for_review(config: CoreConfig) -> Callable[[], Any] | None:
        source = config.records.get(MONEY_DOMAIN)
        return source[0].finance_for_review if source is not None and isinstance(source[0], StoredRecords) else None

    def _saved_portfolio(
        self,
        expected: int | None,
        digest: str | None,
        document: bytes | None,
        grant: str,
        owner_active: Callable[[], bool],
    ) -> dict[str, Any]:
        configured = self.config.records.get(MONEY_DOMAIN)
        if configured is None or not isinstance(configured[0], StoredRecords):
            raise CoreError("not_found")
        source = configured[0]

        def current() -> bool:
            return MONEY_DOMAIN in self.access.retain_granted({MONEY_DOMAIN: grant}) and owner_active()

        def commit_if_current(commit: Callable[[], None]) -> bool:
            def active_commit() -> None:
                if not owner_active():
                    raise CoreError("forbidden")
                commit()

            return current() and self.designation.commit_if_current(MONEY_DOMAIN, grant, active_commit)

        today = self.clock().astimezone(self.config.timezone).date()
        if expected is None:
            revision, document = source.saved_portfolio()
            preview = None if document is None else self.service.portfolio_preview(document, today)
        else:
            if document is not None and hashlib.sha256(document).hexdigest() != digest:
                raise CoreError("conflict")
            preview = None if document is None else self.service.portfolio_preview(document, today)
            try:
                revision = source.change_saved_portfolio(expected, document, commit_if_current)
            except StoreError as error:
                raise CoreError(error.code if error.code == "source_denied" else "conflict") from None
        if not current():
            raise CoreError("source_denied")
        return {"revision": revision, "preview": preview}

    def _money_commit(self, grant: str, owner_active: Callable[[], bool]) -> Callable[[Callable[[], None]], bool]:
        """The Finance write gate: the owner is still active, the Finance grant is still held and the designation is current at commit."""

        def can_commit(commit: Callable[[], None]) -> bool:
            def active_commit() -> None:
                if not owner_active():
                    raise CoreError("forbidden")
                commit()

            return (
                owner_active()
                and MONEY_DOMAIN in self.access.retain_granted({MONEY_DOMAIN: grant})
                and self.designation.commit_if_current(MONEY_DOMAIN, grant, active_commit)
            )

        return can_commit

    def _import_bank_statement(self, body: dict[str, Any], grant: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """FIN-03: the owner's CSV or OFX statement becomes Finance records under the Finance grant. Only counts and line codes are returned."""
        source = self.config.records.get(MONEY_DOMAIN)
        if source is None or not isinstance(source[0], StoredRecords):
            raise CoreError("not_found")
        try:
            data = base64.b64decode(body["content_base64"], validate=True)
        except binascii.Error:
            raise CoreError("invalid_request") from None
        today = self.clock().astimezone(self.config.timezone).date()
        return import_statement(
            source[0],
            data,
            body["format"],
            account=body["account"],
            currency=body["currency"],
            today=today,
            commit_if_permitted=self._money_commit(grant, owner_active),
            date_order=body.get("date_order", "iso"),
        )

    def _finance_entry(self, body: dict[str, Any], grant: str, owner_active: Callable[[], bool]) -> dict[str, str]:
        source = self.config.records.get(MONEY_DOMAIN)
        if source is None or not isinstance(source[0], StoredRecords):
            raise CoreError("not_found")
        can_commit = self._money_commit(grant, owner_active)
        if "payment_review" in body:
            try:
                receipt = source[0].change_bill_payment(body, grant, can_commit)
            except StoreError as error:
                raise CoreError(error.code if error.code == "source_denied" else "conflict") from None
            if MONEY_DOMAIN not in self.access.retain_granted({MONEY_DOMAIN: grant}):
                raise CoreError("source_denied")
            return receipt
        today = self.clock().astimezone(self.config.timezone).date()
        return owner_finance_entry(source[0], body, today=today, commit_if_permitted=can_commit)

    def _sources_facts(self) -> SourceFacts:
        """The facts GET /v1/sources builds its rows from: current grants (policy ids only), the types this Core offers, deferred types, the owner's
        Gmail link state and whether weather is saved. The Gmail link belongs to the active owner, whichever client asks. No path or secret is read out."""
        rules = load_rules()
        types = list(rules.raw["source_types"])
        owner = self.clients.active_owner()
        gmail = "not_configured"
        if owner is not None:
            try:
                gmail = str(self.direct_mail.request(owner, "gmail", "status", {}, lambda: True)[0]["status"])
            except OSError:
                gmail = "unavailable"
        return SourceFacts(
            granted=frozenset(t for t in types if self.access.grant_id(t) is not None),
            offered=frozenset(self.designation.designable()),
            deferred=frozenset(t for t in types if rules.deferred_to(t) is not None),
            waiting_for_backup=frozenset(t for t in types if self._waits_for_backup(t)),
            trips_open=any(self.access.grant_id(t) is not None for t in TRIP_SOURCES),
            gmail=gmail,
            weather_configured=(self.config.data_dir / CONFIG_FILE).is_file(),
        )

    def _day(self, bills: list[dict[str, Any]]) -> dict[str, Any]:
        """Today at a glance: the weather at the saved place, and the owner's schedule, deadlines and coming dates from the records kept in this app.
        The records need the calendar grant; the weather needs only the place the owner saved. Nothing of the records is sent anywhere."""
        out: dict[str, Any] = {"weather": self._home_weather.day()}
        if self.edits is None or self.access.grant_id("calendar") is None:
            return out
        today = self.clock().astimezone(self.config.timezone).date()
        records = [(domain, row.record.title, row.record.fields) for domain in DAY_DOMAINS for row in self.edits.in_domain(domain)]
        if self.config.documents is not None and self.access.permitted(load_rules().document_index_source):
            records += apple_sources.day_records(self.config.documents[1])
        records += self._found_by_reading(today)
        people = [] if self.memory is None else occasions.commitments(self.memory, today)
        meals = (self.edits.household("week")[1] or {}).get("meals") or {}
        return out | {
            "schedule": day_glance.schedule(records, meals, today, self.config.timezone),
            "due": day_glance.due(records, bills, today),
            "soon": day_glance.soon(records, people, today),
        }

    def _trip_weather(self) -> list[dict[str, Any]]:
        """Weather at each upcoming trip's destination (Travel records with a destination and a date). Needs the calendar grant, a provider and the
        owner's provider key; otherwise []. The destination name is what the provider receives; the home city is never used here."""
        rows = _travel_trip_rows(self.edits, self.access)
        if not rows:
            return []
        provider = self._weather_provider or OpenMeteoProvider(_open_meteo_fetch, self.config.data_dir / LOCATION_CACHE)
        today = self.clock().astimezone(self.config.timezone).date()
        return trip_weather.weather_facts(rows, provider, self.config.data_dir / CONFIG_FILE, today)

    def _trip_record_rows(self) -> list[dict[str, Any]]:
        """The Travel records as trip rows for the Travel page's trip cards. Needs the calendar grant (checked by _travel_trip_rows); otherwise []."""
        return _travel_trip_rows(self.edits, self.access)

    def _trip_map(self, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Map pins for the Travel page: one per planned trip with a destination that geocodes. Needs the calendar grant (checked by _travel_trip_rows).
        Only the destination name is sent to the geocoding service; the coordinates are cached under the data folder by name. `facts` are the
        trip weather facts, used only for the pin detail."""
        rows = _travel_trip_rows(self.edits, self.access)
        if not rows:
            return []
        fetch = self._place_fetch or _open_meteo_fetch
        return trip_weather.map_pins(rows, facts, fetch, self.config.data_dir / trip_weather.PLACES_FILE)

    def _travel_evidence(self, body: dict[str, Any]) -> tuple[dict[str, Any], Callable[[], bool]]:
        """SCR-05: the owner's travel quotes and booking documents, read only under the current Documents grant."""
        sources, state, current = self._paper_sources(TRAVEL_PAPER_WORDS, MAX_TRAVEL_PAPERS)
        result = travel_evidence(sources, body["travellers"], body.get("cancel_on"))
        return {"state": state} | result, current

    def _paper_sources(self, words: tuple[str, ...], limit: int) -> tuple[list[tuple[str, str, str, str]], str, Callable[[], bool]]:
        """(documents holding any of these words, off/partial/ready, whether the grant and each version still stand)."""
        kind = load_rules().document_index_source
        index, grant = self.indexes.get(kind), self.access.grant_id(kind)
        if index is None or grant is None:
            return [], "off", lambda: True  # no document was read, so nothing here depends on that permission
        idents, more = index.with_words(words, limit)
        sources = [(ident, source.version_sha256, source.title or "", source.text) for ident in idents if (source := index.get(ident)) is not None]
        state = "ready" if not more and len(sources) == len(idents) and bool(index.coverage()["complete"]) else "partial"

        def current() -> bool:
            return (
                kind in self.access.retain_granted({kind: grant})
                and all((fresh := index.get(ident)) is not None and fresh.version_sha256 == version for ident, version, _, _ in sources)
                and kind in self.access.retain_granted({kind: grant})
            )

        if kind not in self.access.retain_granted({kind: grant}):
            return [], "off", lambda: True
        return sources, state, current

    def _money_papers(self) -> tuple[Papers, Callable[[], bool]]:
        """The owner's receipts, invoices and contracts, read only under the current Documents grant, and whether that grant still stands."""
        kind = load_rules().document_index_source
        index, grant = self.indexes.get(kind), self.access.grant_id(kind)
        if index is None or grant is None:
            return Papers(), lambda: True  # no document was read, so nothing here depends on that permission
        idents, more = index.with_words(PAPER_WORDS, MAX_PAPERS)
        sources = [(ident, source.version_sha256, source.title or "", source.text) for ident in idents if (source := index.get(ident)) is not None]
        papers = read_papers(sources, not more and len(sources) == len(idents) and bool(index.coverage()["complete"]))

        def current() -> bool:
            # Matching depends on every candidate paper already read. Recheck that exact bounded
            # snapshot before delivering it or committing a review, not a new scan of the folder.
            return (
                kind in self.access.retain_granted({kind: grant})
                and all((fresh := index.get(ident)) is not None and fresh.version_sha256 == version for ident, version, _, _ in sources)
                and kind in self.access.retain_granted({kind: grant})
            )

        if kind not in self.access.retain_granted({kind: grant}):
            return Papers(), lambda: True
        return papers, current

    def _finance_paper_original(self, body: dict[str, Any]) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Only the chosen finance paper, at its reviewed text version, while the original still matches."""
        kind = load_rules().document_index_source
        index, grant = self.indexes.get(kind), self.access.grant_id(kind)
        if not isinstance(index, DocumentIndex):
            raise CoreError("not_found")
        if grant is None:
            raise CoreError("source_denied")
        source_id, version = body["source_id"], body["version"]
        source = index.get(source_id)
        if source is None or source.version_sha256 != version:
            raise CoreError("conflict")
        path = index.reveal_path(source_id, version)
        if path is None:
            raise CoreError("conflict")
        paper = read_paper(source_id, version, source.title or "", source.text)
        if paper is None:
            raise CoreError("not_found")
        relative = Path(path).relative_to(index.scanner.root).as_posix()
        if not relative.isprintable() or len(relative) > MAX_FINANCE_SOURCE_PATH:
            raise CoreError("not_found")
        result = original_lines(paper, source.text, relative)

        def current() -> bool:
            return (
                kind in self.access.retain_granted({kind: grant})
                and index.reveal_path(source_id, version) == path
                and kind in self.access.retain_granted({kind: grant})
            )

        if not current():
            raise CoreError("conflict")
        return result, current

    def _finance_review(self, body: dict[str, Any], grant: str, owner_active: Callable[[], bool]) -> tuple[dict[str, Any], Callable[[], bool]]:
        """UC-017: the Finance review workspace, or one owner decision in it. Finance and Documents are each read under their own grant."""
        configured = self.config.records.get(MONEY_DOMAIN)
        if configured is None or not isinstance(configured[0], StoredRecords):
            raise CoreError("not_found")
        if "source_id" in body:
            return self._finance_paper_original(body)
        papers, papers_current = self._money_papers()
        today = self.clock().astimezone(self.config.timezone).date()
        if "decision" not in body:
            return review(configured[0], papers, body, grant, today), papers_current
        permitted = self._money_commit(grant, owner_active)
        return decide(configured[0], papers, body, grant, today, lambda commit: papers_current() and permitted(commit)), papers_current

    def _add_health_reading(self, config: CoreConfig, body: dict[str, Any], grant: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
        configured = config.records.get(HEALTH_DOMAIN)
        if configured is None or not isinstance(configured[0], StoredRecords):
            raise CoreError("not_found")

        def permitted() -> bool:
            return HEALTH_DOMAIN in self.access.retain_granted({HEALTH_DOMAIN: grant}) and owner_active()

        def commit_if_permitted(commit: Callable[[], None]) -> bool:
            def active_commit() -> None:
                if not owner_active():
                    raise CoreError("forbidden")
                commit()

            return permitted() and self.designation.commit_if_current(HEALTH_DOMAIN, grant, active_commit)

        if "goals" in body:
            return owner_health_goals(
                configured[0],
                body["goals"],
                today=config.clock().astimezone(UTC).date(),
                permitted=permitted,
                commit_if_permitted=commit_if_permitted,
                suggest=lambda facts: self.service.goal_suggestions(facts, self.model_choice.get()),
            )
        if "wellness_plan" in body:
            return owner_wellness_plan(configured[0], body["wellness_plan"], permitted=permitted, commit_if_permitted=commit_if_permitted)
        if "medication_log" in body:
            return owner_medication_log(
                configured[0], body["medication_log"], c_now=config.clock(), permitted=permitted, commit_if_permitted=commit_if_permitted
            )
        for key, importer in (("health_export", import_owner_health_export), ("healthkit", import_healthkit_samples)):
            if key in body:
                return importer(configured[0], body[key], c_now=config.clock(), permitted=permitted, commit_if_permitted=commit_if_permitted)
        if "csv" in body:
            return import_owner_health_csv(configured[0], body["csv"], c_now=config.clock(), permitted=permitted, commit_if_permitted=commit_if_permitted)
        return save_owner_health_reading(configured[0], body, c_now=config.clock(), permitted=permitted, commit_if_permitted=commit_if_permitted)

    @staticmethod
    def _reconcile_statement(document: bytes, today: date) -> dict[str, Any]:
        try:
            return reconcile_statement(document, today)
        except ValueError:
            raise CoreError("invalid_request") from None

    def _storage_report(self) -> StorageReport:
        paths = self.backups.usage_paths() if self.backups is not None else None
        return storage_report(self.config.data_dir, backup_paths=paths, usage=self.config.disk_usage)

    def _storage_status(self) -> dict[str, Any]:
        """The owner's storage view (UC-044, UC-L24): sizes by category, free space, pressure and what Atlas does about it. Nothing is deleted to make room."""
        report = storage_status(self._storage_report())
        report["index_rebuilds"] = [
            {"source_type": source_type, "state": self.indexes[source_type].rebuild_state(), "bytes": cache_bytes(self.config.data_dir, source_type)}
            for source_type in sorted(load_rules().cache_rebuild_sources)
            if source_type in self.indexes and self.access.permitted(source_type)
        ]
        return report

    def _request_index_rebuild(self, source_type: str) -> dict[str, Any]:
        index = self.indexes.get(source_type)
        if source_type not in load_rules().cache_rebuild_sources or index is None:
            raise CoreError("not_found")
        if not self.access.permitted(source_type):
            raise CoreError("source_denied")
        try:
            state = index.request_cache_rebuild()
        except PermissionRevoked:
            raise CoreError("source_denied") from None
        return {"source_type": source_type, "state": state}

    def _photo_shown(self) -> list[tuple[str, int]]:
        """What the owner's photos show most, for the Photos page, under the photos grant."""
        index = self.indexes.get(self.config.photos[0]) if self.config.photos else None
        return index.shown() if isinstance(index, PhotoIndex) and self.access.permitted(index.source_type) else []

    def _photo_groups(self) -> list[dict[str, Any]]:
        """The Photos page's groups by what the photos show, under the photos grant."""
        index = self.indexes.get(self.config.photos[0]) if self.config.photos else None
        return index.groups() if isinstance(index, PhotoIndex) else []

    def _photo_timeline(self, filters: dict[str, str]) -> dict[str, Any]:
        source = load_rules().photo_timeline_source
        entry = self.config.records.get(source)
        index = self.indexes.get(source)
        adapter = entry[0] if entry is not None else index if callable(getattr(index, "metadata_snapshot", None)) else None  # the photos folder index
        if adapter is None:
            raise CoreError("not_found")
        grant = self.access.grant_id(source)
        if grant is None:
            raise CoreError("source_denied")
        try:
            records, capped = self._read_photo_snapshot(adapter, source, filters)
            report = photos_timeline(records, source, self.clock(), filters, grant=grant, input_capped=capped, namer=self._place_namer(source))
        except PhotoPageChanged:
            if source not in self.access.retain_granted({source: grant}):
                raise CoreError("source_denied") from None
            raise CoreError("conflict") from None
        except PermissionError:
            raise CoreError("source_denied") from None
        except OSError:
            report = {"state": "unavailable"}
        if source not in self.access.retain_granted({source: grant}):
            raise CoreError("source_denied")
        return report

    def _place_namer(self, source: str) -> Callable[[list[str]], str]:
        """Names the photo place groups with the local model, under the photos grant. The facts carry only counts and dates, never coordinates;
        the answers are cached by their facts so an unchanged library asks the model once."""
        cache: dict[str, str] = self.__dict__.setdefault("_place_name_cache", {})

        def namer(facts: list[str]) -> str:
            key = "\n".join(facts)
            if key not in cache:
                if len(cache) >= PLACE_NAME_CACHE:  # bounded: the answers for the newest library shapes only
                    cache.clear()
                cache[key] = self.service.insight_wording(facts, [source])
            return cache[key]

        return namer

    def _read_photo_snapshot(self, adapter: Any, source: str, filters: dict[str, str]) -> tuple[list[Record], bool]:
        """The bounded photo snapshot and whether the cap left records out (PRD-Q09)."""
        filtered = getattr(adapter, "photo_metadata_snapshot", None)
        if callable(filtered):
            found = list(filtered(filters))
        else:
            snapshot = getattr(adapter, "metadata_snapshot", None) or self._domain_records(self.config, source)
            if not callable(snapshot):
                raise CoreError("not_found")
            found = list(snapshot())
        return found[:PHOTO_MAX_INPUT], len(found) > PHOTO_MAX_INPUT

    def _storage_alerts(self) -> list[Notification]:
        """A content-free attention item while the disk is low or critical on space (its kind and level only)."""
        total, _used, free = self.config.disk_usage(self.config.data_dir)
        return storage_pressure(pressure_of(free, total), self.clock())

    def capabilities(self) -> dict[str, Any]:
        """What this Core can do now (UC-032), computed from its real parts: each source's reader and grant, the owner's record store, each connector, the
        research and browser gates, each approved model and each registered action. Nothing that is not wired is listed as working."""
        c, rules = self.config, load_rules()
        readable = frozenset(self.indexes)
        listed = {} if self.connectors is None else {row["id"]: row["state"] for row in self.connectors.listing()["connectors"]}
        actions = [] if self.action_gateway is None else self.action_gateway.specs()
        granted = frozenset(t for t in readable if self.access.permitted(t))
        entries = c.manifest.entries()
        models = {e.model_id: self.models.is_available(e.model_id) for e in entries}
        features = self._feature_states(granted, listed)
        everyday = any(models[e.model_id] and e.role in EVERYDAY_ROLES and "text" in e.capabilities for e in entries)
        features["everyday_local_model"] = "available" if everyday else "not_installed"
        docs = self.indexes.get(rules.document_index_source)
        if isinstance(docs, DocumentIndex) and docs.ocr_drafts_available:
            features["automatic_document_ocr_drafts"] = "available"
        research = self.public_research.snapshot()
        state = CoreState(
            offered={name: rules.deferred_to(name) is not None for name in rules.raw["source_types"]},
            readable=readable,
            turned_on=granted,
            own_records=() if self.edits is None else tuple(sorted(LOCAL_EDIT_DOMAINS)),
            summaries={MONEY_DOMAIN: MONEY_DOMAIN in c.records, HEALTH_DOMAIN: HEALTH_DOMAIN in c.records},
            connectors=None if self.connectors is None else listed,
            catalogue=tuple(sorted(catalogue())),
            research_configured=research.gateway is not None,
            research_live=research.gateway is not None and research.enabled,
            browser=self.web is not None,
            models=models,
            actions=asks_first((spec.name, spec.category) for spec in actions),
            action_connector={spec.name: spec.connector for spec in actions if spec.connector is not None},
            features=features,
        )
        return registry(state)

    def _feature_states(self, granted: frozenset[str], connectors: Mapping[str, str]) -> dict[str, str]:
        features = dict.fromkeys(
            (
                "calculator",
                "travel_quote_comparison",
                "portfolio_snapshot_preview",
                "ingredient_label_check",
                "historical_cricket_lookup",
                "news_catalogue_briefing",
                "local_time_preview",
                "conversation_history",
            ),
            "available",
        )
        features["location_triggers"] = "available" if self.places.wants_location() else "off"
        features["governed_memory"] = "available" if self.memory is not None else "not_set_up"
        features["scheduled_backups"] = "available" if self.backups is not None else "not_set_up"
        features["phone_pairing"] = "available" if self.device_operations is not None else "not_set_up"
        health = self.config.records.get(HEALTH_DOMAIN)
        readable_health = health is not None and isinstance(health[0], StoredRecords) and HEALTH_DOMAIN in self.indexes
        features["local_health_csv"] = ("available" if HEALTH_DOMAIN in granted else "off") if readable_health else "not_set_up"
        home_state = connectors.get("home", "not_connected") if self.connectors is not None else "not_set_up"
        features["home_energy_report"] = "available" if home_state == "connected" else home_state
        return features

    def _place_fix(self, body: dict[str, Any]) -> None:
        """UC-037: a crossing becomes one content-free notification; it names no action and the position is not kept."""
        for n in self.places.fix(body["lat"], body["lon"], body["accuracy_m"]):
            self.notifications.offer(Notification("place_reminder", n.record_id, n.priority, n.dedupe_key, grant_id=n.grant_id))

    def watch(self) -> int:
        """One round of the watchers: what needs the owner's attention becomes a content-free notification, kept durably and offered once (quiet hours hold
        what is not urgent). Returns how many were delivered now."""
        delivered = self.notifications.release_held() + self.source_watch.retry_notifications()
        if self.operations is None:
            return delivered + self._watch_unusual_spending() + self._watch_bills()
        for item in self.operations.attention()["items"]:
            n = Notification(item["kind"], item["record_id"], item["priority"], item["key"])
            delivered += self.notifications.offer(n) == "delivered"
        for n in (*approvals_waiting(row["approval_id"] for row in self.operations.pending_approvals()["items"]), *self._trips_soon()):
            delivered += self.notifications.offer(n) == "delivered"
        return delivered + self._watch_unusual_spending() + self._watch_bills()

    def _trips_soon(self) -> list[Notification]:
        """NOT-01: the owner's own trips that start today or tomorrow."""
        if self.edits is None or not self.notifications.enabled("trip_starting"):
            return []
        trips = [("travel", s.record.record_id, s.record.title, s.record.fields) for s in self.edits.in_domain("travel")]
        return trips_starting(upcoming_sections(trips, self.clock(), "daily", self.config.timezone)["travel"]["items"])

    def _watch_bills(self) -> int:
        """NOT-01: a bill the owner planned, three days before it is due and on the day, under the Finance grant it was read with."""
        if not self.notifications.enabled("bill_due"):
            return 0
        grant, zone, dated = self.access.grant_id(MONEY_DOMAIN), self.config.timezone, []
        for row in (self._briefing_bills() or {}).get("bills", ()):
            with contextlib.suppress(ValueError):  # a bill without a usable date is never guessed
                due = datetime.fromisoformat(str(row["date"])[:10]).replace(hour=BILL_HOUR)
                due = due.replace(tzinfo=zone) if zone is not None else due.astimezone()
                dated.append((hashlib.sha256(str(row["id"]).encode()).hexdigest()[:32], due))
        found = bills_due(dated, self.clock()) if grant is not None else []
        return sum(self.notifications.offer(replace(n, grant_id=grant)) == "delivered" for n in found)

    def _notification_grant_current(self, kind: str, record: str, grant: str | None) -> bool:
        if kind == "place_reminder":
            return self.places.permits_notice(record, grant)
        if kind == "source_changed":
            return grant is not None and self._watcher_binding(record) == grant and self.source_watch.permits_notification(record)
        if kind == "approval_waiting":  # gone from the list as soon as it was decided or ran out
            return self.action_gateway is not None and self.action_gateway.pending_approval(record) is not None
        if kind in ("unusual_transaction", "bill_due"):
            return grant is not None and MONEY_DOMAIN in self.access.retain_granted({MONEY_DOMAIN: grant})
        if kind == "briefing_ready":
            return grant is None and self.briefing.permits_notice(record)
        return grant is None

    def _watch_unusual_spending(self) -> int:
        kind = "unusual_transaction"
        if not self.notifications.enabled(kind):
            return 0
        grant = self.access.grant_id(MONEY_DOMAIN)
        read = self._domain_records(self.config, MONEY_DOMAIN)
        if grant is None or read is None or not self._notification_grant_current(kind, "", grant):
            return 0
        try:
            found = unusual(transactions(read()))
        except (CalcError, OSError):
            return 0
        today = self.clock().astimezone(self.config.timezone).date()
        earliest, latest = (today - timedelta(days=1)).isoformat(), today.isoformat()
        recent = [row for row in found if earliest <= row.day <= latest][-10:]
        delivered = 0
        for row in recent:
            marker = hashlib.sha256(row.record_id.encode()).hexdigest()
            notice = Notification(kind, marker[:32], "normal", f"unusual:{marker}", grant_id=grant)
            delivered += self.notifications.offer(notice) == "delivered"
        return delivered

    @staticmethod
    def _health_original(c: CoreConfig) -> Callable[[str, Callable[[], bool]], dict[str, Any]] | None:
        """UC-018: the Health store's locators, read only after the grant check (see `_domain_records`)."""
        entry = c.records.get(HEALTH_DOMAIN)
        if entry is None or inspect.getattr_static(entry[0], "owner_record_origin", None) is None:
            return None
        return lambda record_id, permitted: open_health_original(entry[0], record_id, permitted)

    @staticmethod
    def _domain_records(c: CoreConfig, domain: str) -> Callable[[], list[Record]] | None:
        """Inspect the adapter without evaluating records. Only the returned read port may materialize records after consent."""
        entry = c.records.get(domain)
        if entry is None or inspect.getattr_static(entry[0], "records", None) is None:
            return None
        return lambda: list(entry[0].records.values())  # type: ignore[attr-defined]  # statically inspected above, read only on consent

    def _model_eligible(self, mode: str | None) -> bool:
        """Whether a local text model that a task in `mode` may use is imported and verifies right now (CHAT-01): the deep tier counts only in Research mode."""
        roles = auto_roles(mode or self.mode.get())
        for entry in self.config.manifest.entries():
            if entry.role not in roles or "text" not in entry.capabilities:
                continue
            try:
                self.models.verify_for_load(entry.model_id)
            except (ModelRejected, OSError):
                continue
            return True
        return False

    def _eligible_choices(self) -> list[dict[str, str]]:
        """PRD-4-06: the local models the owner may choose now: imported, verified against the signed manifest right now, able to write text; the deep tier only in Research mode.
        Nothing else is listed, so an unverified or cloud model cannot be selected."""
        research = self.mode.get() == "research"
        out: list[dict[str, str]] = []
        for entry in sorted(self.config.manifest.entries(), key=lambda e: e.model_id):
            if "text" not in entry.capabilities or (entry.role == "deep" and not research):
                continue
            try:
                self.models.verify_for_load(entry.model_id)
            except (ModelRejected, OSError):
                continue
            out.append({"model_id": entry.model_id, "role": entry.role, "runtime": entry.runtime})
        return out

    def _mode_ready(self, mode: str) -> bool:
        """Whether `mode` can be selected now (UC-L09): `default` always can (it is the primary and its fallbacks, checked again at every load); `research` starts on the
        verified primary (DECISIONS 8.3), so it is ready while an everyday text model of the signed manifest is imported and verifies right now. The deep tier is never required
        for it. An unverified model is never selected, and nothing falls back to the primary in silence."""
        if mode != "research":
            return True
        return self._model_eligible("research")

    def _open_scope(self) -> list[str]:
        """The source types a question may use right now: a current grant and the platform's permission, and never a restricted domain (Finance and Health have their own summaries)."""
        rules = load_rules()
        return [t for t in self.indexes if self.access.permitted(t) and not rules.is_restricted(t)]

    def _build_devices(self, c: CoreConfig) -> DeviceOperations:
        """Device pairing and revocation: the Core's own identity key (created once, mode 0600) and the directory of paired devices."""
        identity = CoreIdentity(c.data_dir / "identity.key")
        # A non-secret fingerprint can be archived; the live signing key never is.
        write_durably(c.data_dir / PUBLIC_CORE, identity.fingerprint)
        return DeviceOperations(DeviceDirectory(self.clients, identity, c.data_dir / "devices.json", c.clock), identity.public_key, identity.sign_reply)

    @staticmethod
    def _recover_action_audit(audit: AuditFile, edits: RecordStore) -> list[AuditEntry] | None:
        """Recover one interrupted anchor write before serving actions or anchor a verified legacy chain."""
        try:
            history, saved = audit.load(), edits.audit_anchor()
            if history is None or not anchored(history, saved):
                return None
            if saved is None and not history and edits.has_action_receipts():
                return None
            last = (history[-1].seq, history[-1].digest) if history else (0, GENESIS)
            if saved != last:
                edits.set_audit_anchor(*last)
        except Exception:  # noqa: BLE001  (an unreadable file or failed anchor write must leave the action routes unavailable)
            return None
        return history

    def _build_operations(self, c: CoreConfig) -> Operations | None:
        """The owner's own edits store, the Action Gateway over it and the sync service: present only when the Core was given a key for the store."""
        self.edits: RecordStore | None = None
        self.action_gateway: ActionGateway | None = None
        self._memory_erase_fault = threading.local()  # the refusal code a memory.erase handler raised, read back by the route on the same thread
        self.native_calendar_blocks: NativeCalendarBlocks | None = None
        if c.edits_key is None:
            return None
        self.edits = RecordStore(
            c.data_dir / "edits.db",
            c.edits_key,
            LOCAL_EDIT_DOMAINS,
            c.clock,
        )
        audit = AuditFile(c.data_dir / "actions-audit.jsonl")
        history = self._recover_action_audit(audit, self.edits)
        if history is None:
            c.log.emit(
                "actions.audit_failed", "service", "actions-audit", error_code="internal_error"
            )  # a history that does not verify: no actions are served until the owner looks at it
            self.edits.close()
            self.edits = None
            return None
        try:
            gateway = self._action_gateway_from_history(c, audit, history, self.edits)
        except (ValueError, OSError, StoreError) as error:  # damaged approval or intent state must not serve actions
            c.log.emit("actions.approvals_failed", "service", "actions-approvals", error_code="internal_error", exception=type(error).__name__)
            self.edits.close()
            self.edits = None
            return None
        self.action_gateway = gateway
        gateway.configure_reversible_policy(self.edits.reversible_writes, self.edits.set_reversible_writes)
        register_record_actions(gateway, self.edits, c.outbox, c.erase, erase_restricted=self._erase_restricted_record)
        # DSK-02: registered once, approval needed for each exact step, and refused unless the owner's session is on for that window
        register_desktop_actions(gateway, c.desktop_driver, self.desktop.lister, self.desktop.session)
        gateway.register(
            ActionSpec(MEMORY_ERASE, frozenset({"local_irreversible"}), self._memory_erase_action)
        )  # PRD 4.4 category 3: no delete without an approval
        register_conversation_erase(gateway, lambda task_id, authorized: self.service.change_conversation(task_id, "delete", authorized=authorized))
        if c.apple_driver is not None:
            register_apple_actions(gateway, c.apple_driver)  # create and edit reminders and notes: reversible, no approval prompt (PRD 4.4)
        if c.native_calendar is not None:
            self.native_calendar_blocks = NativeCalendarBlocks(c.native_calendar, lambda: self.access.grant_id("calendar"))
            self.native_calendar_blocks.install(gateway)
        edits = self.edits

        def version_of(record_id: str) -> int | None:
            try:
                return edits.get(record_id, include_deleted=True).version
            except StoreError:
                return None

        return Operations(
            gateway,
            SyncService(gateway, self.clients, version_of, c.data_dir / "sync-receipts.jsonl"),
            self.edits,
            self._storage_alerts,
            connector_binding=lambda connector: self._watcher_binding(EXTERNAL_PREFIX + connector),
            travel_quote=lambda quote_id: self.connectors.travel_booking_preview(quote_id, c.clock) if self.connectors else {"status": "unavailable"},
        )

    @staticmethod
    def _action_gateway_from_history(c: CoreConfig, audit: AuditFile, history: list[AuditEntry], edits: RecordStore) -> ActionGateway:
        return ActionGateway(
            c.clock,
            audit,
            history,
            IdempotencyFile(
                c.data_dir / "actions-idempotency.jsonl",
                read_anchor=edits.action_intent_anchor,
                save_anchor=edits.set_action_intent_anchor,
                prior_actions=edits.has_action_receipts() or any(entry.outcome == "done" or entry.code == "outcome_unknown" for entry in history),
            ),
            receipts=edits,
            approvals=ApprovalFile(
                c.data_dir / "actions-approvals.jsonl",
                read_anchor=edits.action_approval_anchor,
                save_anchor=edits.set_action_approval_anchor,
                prior_actions=any(entry.approval_id is not None for entry in history),
            ),
            anchor=edits.set_audit_anchor,
        )

    def _memory_erase_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        """The memory.erase handler: runs only inside an approved dispatch, so the owner check is the gateway's own (current_dispatch_authorized)."""
        memory, gateway = self.memory, self.action_gateway
        if memory is None or gateway is None:
            raise CoreError("not_found")
        try:
            if payload.get("review") is None:
                return memory.delete(payload["memory_ids"], owner_active=gateway.current_dispatch_authorized)
            return memory.delete_reviewed_source(payload["memory_ids"], payload["review"], owner_active=gateway.current_dispatch_authorized)
        except CoreError as refused:
            self._memory_erase_fault.code = refused.code  # the route re-raises this code, so the HTTP status is unchanged
            if refused.code == "timeout":
                raise  # the rows may already be gone: the outcome stays unknown, as for any external effect
            raise ActionNotPerformed(refused.code) from None  # a refusal before any change: nothing was deleted, so a retry is safe

    def record_retention(self) -> int | None:
        """The owner's retention for Finance and Health records, in days. None (the default) keeps everything."""
        if self.edits is None:
            return None
        _, state = self.edits.household(RECORD_RETENTION)
        days = state.get("days") if isinstance(state, dict) else None
        return days if _valid_retention(days) else None

    def set_record_retention(self, days: int | None, owner_active: Callable[[], bool]) -> int | None:
        """Set the retention for Finance and Health records to a whole number of days (1 to 3650), or None to switch it off. Anything else is refused."""
        if days is not None and not _valid_retention(days):
            raise CoreError("invalid_request")
        if self.edits is None:
            raise CoreError("not_found")
        revision, _ = self.edits.household(RECORD_RETENTION)
        if self.edits.save_household(RECORD_RETENTION, revision, {"days": days}, owner_active) is None:
            raise CoreError("conflict")
        return days

    def _apply_record_retention(self) -> None:
        """Once a local day, with a retention set: a Finance or Health record older than that many days leaves through the manual erasure path
        (`_erase_restricted_record`: the store rows and the derived index). Each domain that erased something writes one content-free receipt line.
        With no retention set (the default) nothing is erased."""
        now = self.clock().astimezone(self.config.timezone)
        if self.edits is None or self._retention_day == now.date():
            return
        days = self.record_retention()
        if days is None:
            self._retention_day = now.date()
            return
        for domain in sorted(RESTRICTED_ERASE_DOMAINS):
            configured = self.config.records.get(domain)
            if configured is None or not isinstance(configured[0], StoredRecords):
                continue
            due = [r.record_id for r in configured[0].records.values() if _record_age_days(r.date, now.date(), self.config.timezone) > days]
            erased = 0
            for record_id in due:
                try:
                    self._erase_restricted_record(domain, record_id)
                except StoreError:
                    continue  # changed or erased since it was listed: nothing of it is left to keep
                erased += 1
            if erased:
                _append_receipt(self.config.data_dir / RETENTION_RECEIPTS, {"at": now.isoformat(), "days": days, "domain": domain, "erased": erased})
        self._retention_day = now.date()  # marked only when every domain ran, so a receipt that could not be written is tried again (erasure is idempotent)

    def _export_subject_records(self, audit: Callable[[str, str, int], None]) -> dict[str, Any]:
        """GDPR Art. 15 and 20: every Health and Finance record the owner holds, as one plain JSON document sealed with AES-256-GCM in the owner's export folder.
        The access-log line is written first (`audit`); if it cannot be written this raises and no file is written. Only the name and the counts are returned."""
        rows: dict[str, list[dict[str, Any]]] = {}
        for domain in (HEALTH_DOMAIN, MONEY_DOMAIN):
            configured = self.config.records.get(domain)
            if configured is None or not isinstance(configured[0], StoredRecords):
                rows[domain] = []
                continue
            rows[domain] = [
                {"record_id": r.record_id, "domain": r.domain, "date": r.date, "title": r.title, "fields": dict(r.fields)}
                for r in sorted(configured[0].records.values(), key=lambda r: (r.date, r.record_id))
            ]
        audit(SUBJECT_EXPORT_AUDIT_DOMAIN, "OwnerRecordExport", sum(len(v) for v in rows.values()))
        now = self.clock().astimezone(UTC)
        name = f"subject-export-{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}.sealed"
        plain = json.dumps({"exported_at": now.isoformat(), "records": rows}, sort_keys=True, ensure_ascii=False).encode("utf-8")
        nonce = secrets.token_bytes(12)
        sealed = SUBJECT_EXPORT_MAGIC + nonce + AESGCM(self._subject_export_key).encrypt(nonce, plain, name.encode("ascii"))
        _write_new_private(self.config.data_dir / SUBJECT_EXPORT_DIR, name, sealed)
        return {"status": "written", "file": name, "records": {domain: len(items) for domain, items in rows.items()}}

    def _erase_restricted_record(self, domain: str, record_id: str) -> None:
        """GDPR Art. 17 for Finance and Health: the store's rows first (a receipt stays), then the derived index that answers from them."""
        configured = self.config.records.get(domain)
        if configured is None or not isinstance(configured[0], StoredRecords):
            raise StoreError("not_found")
        configured[0].erase_owner_record(record_id)
        index = self.indexes.get(domain)
        if index is not None:
            index.forget(record_id)

    def _take_memory_erase_fault(self) -> str | None:
        code = getattr(self._memory_erase_fault, "code", None)
        self._memory_erase_fault.code = None
        return code

    def _purger(self, source_type: str, index: Any) -> Callable[[], None]:
        def purge() -> None:
            self.source_watch.stop(source_type, "source_revoked")  # the watcher stops before anything else is read, and forgets its baseline
            self._scanned.pop(source_type, None)  # a new grant starts from an empty index and a fresh scan at once
            index.purge()
            if self.ledger is not None:
                self.ledger.purge(source_type)  # a revoked source takes what was read from it
            self.service.purge_source_type(source_type)

        return purge

    # -- running -------------------------------------------------------------------------------------------------------------------------------
    def _start_worker(self, target: Callable[[], None]) -> threading.Thread:
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        self._threads.append(thread)
        return thread

    def start(self) -> str:
        """Finish owed purges, recover interrupted tasks, and start one local listener."""
        with self._lifecycle_lock:
            if self._stop.is_set():
                raise PrivateSocketUnavailable("private_socket_unavailable")
            if self._listener is not None and self._listener.is_alive():
                return str(self.config.socket_path)
            if self.server is not None:
                raise PrivateSocketUnavailable("private_socket_unavailable")
            self.designation.run_pending_purges()
            self.service.recover()
            try:
                self.server = serve_unix(self.config.socket_path, self.api, self.config.allowed_uids)
                self._listener = self._start_worker(self.server.serve_forever)
                self._start_worker(self._work)
                self._start_worker(self._maintenance_loop)
                warm = getattr(self.gateway, "warm", None)
                if warm is not None and any(self.access.permitted(source) for source in self.indexes):
                    self._start_worker(warm)  # an owner who already uses Atlas does not wait for the model to load on the first question
                if self.mail_mirror is not None:
                    self._start_worker(partial(self.mail_mirror.run, self._stop))
                if self.connectors is not None:
                    self._start_worker(self.connectors.verify_all)
                    self._start_worker(self._external_watch_loop)
            except (OSError, RuntimeError):
                self.close()  # a bound listener may not have had a chance to start
                raise PrivateSocketUnavailable("private_socket_unavailable") from None
            return str(self.config.socket_path)

    def tick(self) -> None:
        """One explicit Core round, also used with a deterministic driver in tests."""
        self._task_round()
        self._maintenance_round()

    def _foreground_requested(self) -> bool:
        return self._interactive_running.is_set() or self.tasks.next_work(foreground_only=True) is not None

    def _queued_foreground_question(self) -> bool:
        """A foreground question waiting to run. The question being answered is running, not queued, so it never yields to itself."""
        return self.tasks.next_work(foreground_only=True) is not None

    def _task_round(self) -> None:
        if not self._task_lock.acquire(blocking=False):
            return
        try:
            self.service.expire_due()
            queued = self.tasks.next_work(foreground_only=self._host_pressure != "normal")
            if queued is not None:
                task_id, background = queued
                if not background:
                    self._interactive_running.set()
                try:
                    self.service.run(task_id)
                finally:
                    self._interactive_running.clear()
        finally:
            self._task_lock.release()

    def _maintenance_round(self) -> None:
        if self._foreground_requested() or not self._maintenance_lock.acquire(blocking=False):
            return
        try:
            self._maintain_without_foreground()
        finally:
            self._maintenance_lock.release()

    def _keep_model_ready(self) -> None:
        """The model stays loaded once a source is allowed, so no question waits for a load; only host memory pressure frees it."""
        if self._host_pressure != "normal":
            self.gateway.release_idle()
        elif (warm := getattr(self.gateway, "warm", None)) is not None and any(self.access.permitted(source) for source in self.indexes):
            warm()

    def _maintain_without_foreground(self) -> None:
        if self._foreground_requested():
            return
        if self._watched is None or time.monotonic() - self._watched >= WATCH_SECONDS:
            self._watched = time.monotonic()
            self._keep_model_ready()
            self.watch()
        self._refresh_adapter_types()
        if self._foreground_requested():
            return
        if self.backups is not None and self._host_pressure == "normal":
            with contextlib.suppress(OSError):
                self.backups.tick()
        if self._host_pressure == "normal":
            with contextlib.suppress(OSError):
                self._apply_record_retention()
        if self._foreground_requested():
            return
        if self._host_pressure == "normal":
            with contextlib.suppress(OSError):
                self.briefing.tick()
        if self.invoice_monitor is not None and self._host_pressure == "normal" and not self._foreground_requested():
            with contextlib.suppress(OSError):
                self.invoice_monitor.tick(self._foreground_requested)
        if self.heating_schedule is not None and self._host_pressure == "normal" and not self._foreground_requested():
            with contextlib.suppress(OSError):
                self.heating_schedule.tick()
        if self._host_pressure == "normal" and not self._foreground_requested():
            self._start_due_soon()
        if self.memory is not None:
            self.memory.purge_expired()
        if self.operations is not None:
            self.operations.sweep_approval_previews()
        self._index_slice()
        self._keep_photo_rows()
        self._read_new_items()
        self._prepare_replies()
        self._look_at_photos()

    def _keep_photo_rows(self) -> None:
        """The Photos page is answered from these rows, without reading the whole library while the owner waits."""
        for index in self.indexes.values():
            if isinstance(index, PhotoIndex) and self.access.permitted(index.source_type):
                index.refresh()

    def _read_new_items(self) -> None:
        """The reading agent: every item of the ledger's sources, newest first, one window per model call, a few calls per round. A question
        always comes first; what could not be read now stays waiting. The smaller installed model reads first; what it leaves doubtful is read
        again by the everyday primary (ledger.step)."""
        ledger = self.ledger
        if ledger is None or time.monotonic() < self._read_again_at:
            return
        try:
            for source_type in ledger.sources:
                if self._foreground_requested() or self._stop.is_set():
                    return
                ledger.sync(source_type)
            small, large = self._reading_models()
            choices = {"small": small, "large": large}

            def reader(source: str, window: str, tier: str) -> str:
                return self.service.read_window(source, window, choices[tier])

            for _ in range(READ_SLICE):
                if self._foreground_requested() or self._host_pressure != "normal" or self._stop.is_set():
                    return
                if not ledger.step(reader, small=small is not None):
                    return
        except (CoreError, MailError, ModelUnavailable, RuntimeFailure, PermissionRevoked, PolicyViolation) as error:
            self._read_again_at = time.monotonic() + READ_AGAIN_SECONDS
            self.config.log.emit("reading.waits", "service", "reading-agent", error_code="internal_error", exception=type(error).__name__)

    def _reading_models(self) -> tuple[str | None, str | None]:
        """(the smaller model that reads first, the primary that reads what it leaves doubtful): imported, verified, everyday (never the deep
        tier). (None, None) when there is no smaller one: the usual model then reads everything."""
        found = getattr(self, "_reader_models", None)
        if found is not None and time.monotonic() - found[0] < READ_AGAIN_SECONDS:
            return found[1]
        eligible = {item["model_id"] for item in self._eligible_choices() if item["role"] != "deep"}
        entries = sorted((e for e in self.config.manifest.entries() if e.model_id in eligible), key=lambda e: (e.resident_bytes, e.model_id))
        primary = next((e for e in entries if e.role == "primary"), None)
        pair = (entries[0].model_id, primary.model_id) if primary and entries[0].resident_bytes < primary.resident_bytes else (None, None)
        self._reader_models = (time.monotonic(), pair)
        return pair

    def _prepare_replies(self) -> None:
        """Write the next reply waiting mail needs, as an encrypted draft. The owner sends it, or not, from the Mail screen."""
        if self.mail_mirror is None or self.mail_outbox is None or time.monotonic() < self._reply_again_at:
            return
        if self._foreground_requested() or self._host_pressure != "normal" or self._stop.is_set():
            return
        try:
            found = self.mail_mirror.next_to_answer()
            if found is None:
                return
            source_id, mail = found
            if body := self.service.write_reply(mail):
                self.mail_outbox.save({"reply_to": source_id, "body": body[:20_000]})
            self.mail_mirror.mark("prepared", source_id)
        except (CoreError, MailError, ModelUnavailable, RuntimeFailure, PermissionRevoked, PolicyViolation) as error:
            self._reply_again_at = time.monotonic() + READ_AGAIN_SECONDS
            self.config.log.emit("reading.waits", "service", "reading-agent", error_code="internal_error", exception=type(error).__name__)

    def _look_at_photos(self) -> None:
        """The photo agent: first takes over what an earlier photo index already found, so it can be searched at once, then looks at
        the photos that index did not know, newest first."""
        index = self.indexes.get(self.config.photos[0]) if self.config.photos else None
        if not isinstance(index, PhotoIndex) or not self.access.permitted(index.source_type):
            return
        earlier = self._earlier_photos = self._earlier_photos or earlier_photos(index.folder)
        if earlier is not None:
            kept = " ".join(photo_marks(frozenset(self.source_watch.detects(index.source_type))))

            def taken_over(details: dict[str, str], _path: Path) -> dict[str, str] | None:
                known = earlier.look(details)
                return None if known is None else {**known, "looked": kept}  # read already: not looked at a second time

            if not self._photo_round(index, EARLIER_SLICE, taken_over, earlier.stamp):
                return  # it stays open until every photo has been looked up
            earlier.close()
            self._earlier_photos = None
        kinds = frozenset(self.source_watch.detects(index.source_type))
        if (look := self.config.photo_look) is not None and kinds:
            self._photo_round(index, LOOK_SLICE, lambda details, path: added(details, look(path, kinds)) if path.is_file() else None, kinds=kinds)

    def _photo_round(
        self,
        index: PhotoIndex,
        most: int,
        look: Callable[[dict[str, str], Path], dict[str, str] | None],
        earlier: str = "",
        kinds: frozenset[str] = frozenset(),
    ) -> bool:
        """One bounded round over the photos not looked at yet. True when none is left for `look`; it gives way to any question."""
        looked = photo_marks(kinds)
        for _ in range(most):
            if self._foreground_requested() or self._host_pressure != "normal" or self._stop.is_set() or not self.access.permitted(index.source_type):
                return False
            found = index.not_looked_at(earlier, looked) if looked else index.not_looked_at(earlier)
            if found is None:
                return True
            source_id, stat, details, path = found
            if not earlier and not path.is_file() and not index.folder.is_dir():
                return False  # the drive with the photos is not connected: they wait, and are not noted as looked at
            try:
                seen = look(details, path)
            except Exception as error:  # noqa: BLE001 - one photo that cannot be read never stops the others
                self.config.log.emit("photo.not_read", "service", "photo-agent", error_code="internal_error", exception=type(error).__name__)
                seen = None
            before = [mark for mark in details.get("looked", "").split() if mark not in looked]
            noted = {"earlier_index": earlier} if earlier else {"looked": " ".join([*before, *looked])}
            index.keep_seen(source_id, stat, {**(seen or {}), **noted})
        return False

    def _found_by_reading(self, today: date) -> list[tuple[str, str, dict[str, Any]]]:
        """The ledger's unpaid, coming entries as rows of the day view: soon under To do, later under Coming up."""
        if self.ledger is None:
            return []
        linked, _ = self.service.ledger_entries(frozenset(self.ledger.sources) | {MONEY_DOMAIN})
        found = []
        for entry in linked:
            about = entry.about or entry.party
            wanted = entry.due and entry.kind not in ("information", "moment") and (entry.due >= today.isoformat() or entry.status(today) == "overdue")
            if about and wanted and entry.paid_on is None:
                late = (date.fromisoformat(str(entry.due)) - today).days > day_glance.DUE_DAYS
                found.append(("read_later" if late else "read", about, {"due_on": entry.due}))
        return found

    def _prepare_watch_review(self, source: str, grant: str, rule: str, raw_refs: dict[str, str]) -> None:
        if source == load_rules().document_index_source:
            self.obligations.note(grant, raw_refs)
            if self.invoice_monitor is not None:
                self.invoice_monitor.note(grant, rule, raw_refs, left_out=len(raw_refs) >= MAX_PREPARED_ITEMS)
        day = self.clock().astimezone(self.config.timezone).strftime("%Y%m%d")
        self.service.enqueue_watch_review(source, grant, rule, raw_refs, day)

    def _background_event(self, source: str, grant: str, items: dict[str, str], new: bool) -> None:
        """UC-030: a watched source or connection the owner turned background runs on for starts one run a day. The event's words are
        fixed here; a file name or a message subject never reaches the planner."""
        if self._watcher_binding(source) != grant:
            return
        day = self.clock().astimezone(self.config.timezone).date()
        ident = f"{day:%Y%m%d}-{hashlib.sha256(source.encode()).hexdigest()[:24]}"
        if source.startswith(EXTERNAL_PREFIX):  # a connection is not a policy source: the run reads the permitted local ones only
            rules = load_rules()
            wanted = [name for name in (rules.document_index_source,) if name in self.indexes]
            title = f"{source.removeprefix(EXTERNAL_PREFIX).replace('_', ' ')} on {day.isoformat()}"
            self._start_event(ident, "connection_change", wanted, title, None)
        elif source in self.indexes:
            if source == load_rules().document_index_source:
                self.obligations.note(grant, items)  # so a stated due date can start its own run (due_soon)
            self._start_event(ident, "new_item" if new else "changed_item", [source], f"noticed on {day.isoformat()}", items)

    def _start_event(self, ident: str, kind: str, sources: list[str], title: str, items: dict[str, str] | None) -> None:
        owner = self.clients.active_owner()
        engine = PolicyEngine(self.access)
        permitted = frozenset(name for name in sources if engine.decide([name], self.clock())[1] is not None)
        if owner is None or not permitted:
            return
        event = {"id": ident, "kind": kind, "source": min(permitted), "title": title}
        try:
            self.service.start_background(event, owner, permitted, items)
        except CoreError:
            return  # this event already had its run, or the owner deleted it: the watcher's own notice still stands

    def _start_due_soon(self) -> None:
        """UC-030 due_soon: an unpaid invoice the documents watcher noted, due within DUE_SOON days or overdue, starts one run for that
        version of the document, where the owner turned background runs on for documents."""
        source = load_rules().document_index_source
        grant = self._watcher_binding(source)
        if grant is None or not self.source_watch.runs_in_background(source, grant):
            return
        limit = (self.clock().astimezone(self.config.timezone).date() + DUE_SOON).isoformat()
        prints = self._watch_fingerprints(source) or {}
        for item in self.obligations.items():
            ident, version = item["record_id"], prints.get(item["record_id"], (None, None))[0]
            if item["due_on"] <= limit and version is not None:
                key = f"due-{hashlib.sha256(item['key'].encode()).hexdigest()[:40]}"
                self._start_event(key, "due_soon", [source], f"due on {item['due_on']}", {ident: version})

    def _read_obligation_source(self, ident: str, sha: str) -> tuple[str, str] | None:
        index = self.indexes.get(load_rules().document_index_source)
        prints = None if index is None else index.fingerprints()
        if index is None or prints is None or prints.get(ident, ("", None))[0] != sha:
            return None
        source = index.get(ident)
        return None if source is None or not source.text else (source.title or ident, source.text)

    def _recorded_payments(self) -> list[Tx] | None:
        """The owner's recorded transactions under the Finance grant held before and after the read; None when they cannot be trusted."""
        grant = self.access.grant_id(MONEY_DOMAIN)
        read = self._domain_records(self.config, MONEY_DOMAIN)
        if grant is None or read is None or MONEY_DOMAIN not in self.access.retain_granted({MONEY_DOMAIN: grant}):
            return None
        try:
            found = transactions(read())
        except (CalcError, OSError):
            return None
        return found if MONEY_DOMAIN in self.access.retain_granted({MONEY_DOMAIN: grant}) else None

    def _watch_fingerprints(self, source: str) -> dict[str, tuple[str, str | None]] | None:
        index = self.indexes.get(source)
        return index.fingerprints() if index is not None else None

    def _watcher_permitted(self, source: str) -> bool:
        if not source.startswith(EXTERNAL_PREFIX):
            return self.access.permitted(source)
        return self.connectors is not None and self.connectors.may_watch(source.removeprefix(EXTERNAL_PREFIX))

    def _record_bridge_switch(self, connector_id: str) -> None:
        """UC-052: the owner's home bridge link changed; its room labels move to held history at once."""
        rooms = getattr(self, "_energy_rooms", None)
        if connector_id == "home" and rooms is not None:
            rooms.observe()

    def _watcher_binding(self, source: str) -> str | None:
        if not source.startswith(EXTERNAL_PREFIX):
            return self.access.grant_id(source) if source in self.indexes else None
        return self.connectors.watcher_binding(source.removeprefix(EXTERNAL_PREFIX)) if self.connectors is not None else None

    def _poll_external_watchers(self) -> None:
        if self.connectors is None or self._host_pressure != "normal" or self._disk_pressure(self.config.data_dir) == "critical":
            return
        if self._energy_rooms is not None:
            self._energy_rooms.observe()  # UC-052: a bridge switch is recorded on the watch round that sees it
        for connector_id in self._external_watch_ids:
            if self._stop.is_set() or self._foreground_requested():
                return
            watcher = EXTERNAL_PREFIX + connector_id
            now = self.clock()
            if self.source_watch.due(watcher, now):
                binding = self._watcher_binding(watcher)
                if binding is None:
                    continue
                stamp = self.connectors.watcher_revision(connector_id)
                if self._watcher_binding(watcher) != binding:
                    continue
                self.source_watch.polled(watcher, None if stamp is None else {connector_id: (stamp, None)}, stamp is not None, now, grant_id=binding)

    def _external_watch_loop(self) -> None:
        while not self._stop.wait(WATCH_SECONDS):
            try:
                self._poll_external_watchers()
            except Exception as error:  # noqa: BLE001 - malformed/unavailable optional providers do not stop the worker or leak error details
                self.config.log.emit("connector.failed", "service", "connector-watch", error_code="internal_error", exception=type(error).__name__)

    def _set_host_pressure(self, level: str) -> dict[str, Any]:
        self._host_pressure = level
        self.gateway.set_host_background_hold(level != "normal")
        return {"pressure": level}

    def _index_slice(self) -> None:
        pressure = self._disk_pressure(self.config.data_dir)
        batch = LOW_DISK_INDEX_SLICE if pressure == "low" or self._host_pressure == "warning" else INDEX_SLICE
        for source_type, index in self.indexes.items():
            if self._foreground_requested():
                return  # a question that arrived during maintenance gets the next round before any more indexing
            if not self.access.permitted(source_type):  # nothing is scanned or read without a current grant and platform permission
                self._scanned.pop(source_type, None)
                self.source_watch.stop(source_type, "not_permitted")
                continue
            if not self.indexing.chosen(source_type):
                continue  # PRD-Q05: the owner has not asked for this source to be indexed, so it is neither listed nor read
            if (
                pressure == "critical"
            ):  # the disk is nearly full: no new items are taken in (the pause is shown in coverage); nothing already stored is touched, and questions are still answered
                index.pause_growth("disk_pressure")
                continue
            if self._host_pressure == "critical":
                index.pause_growth("memory_pressure")
                continue
            self._notice_own_changes(source_type, index)
            now = self.clock()
            arrivals = hasattr(index, "watch_arrivals")  # UC-039: a designated folder's arrivals are journalled once and applied a bounded batch per round
            if self.source_watch.due(source_type, now) and not self._scan_source(source_type, index, now):
                return
            if arrivals:
                index.apply_arrivals(ARRIVAL_BATCH, yield_to=self._foreground_requested)
            if self._foreground_requested():
                return
            rebuildable = source_type in load_rules().cache_rebuild_sources
            if rebuildable and pressure == "ok" and self._host_pressure == "normal" and not self._foreground_requested():
                index.begin_cache_rebuild()
            index.run(batch, yield_to=lambda: self._foreground_requested() or self._host_pressure == "critical")
            if rebuildable and index.rebuild_state() == "rebuilding":
                index.finish_cache_rebuild(index.coverage()["pending"])

    def _notice_own_changes(self, source_type: str, index: DocumentIndex | MailIndex) -> None:
        """What the owner saves in Atlas itself (a note, a trip, an imported statement) is looked at once it is saved; nothing is read to find that out."""
        written = getattr(index, "written", None)
        if written is not None and (count := written()) != self._written.get(source_type):
            self._written[source_type] = count
            if self.source_watch.look_now(source_type):
                self._own_change.add(source_type)

    def _read_apple_notes(self, source_type: str) -> None:
        """Each update of notes also reads Apple Notes and Reminders on this Mac, and takes in only what that wrote: the rest of
        the documents folder still waits for the owner. On a machine without them, or without the owner's permission, nothing is written."""
        if source_type in self._own_change:
            self._own_change.discard(source_type)
            return
        rules = load_rules()
        documents = self.indexes.get(rules.document_index_source)
        if source_type != rules.raw["apple_notes_source"] or not isinstance(documents, DocumentIndex) or not self.access.permitted(documents.source_type):
            return
        with contextlib.suppress(OSError, BackgroundYield, PermissionRevoked):
            self.apple_sync()
            documents.detect_arrivals(yield_to=self._foreground_requested, only=apple_sources.SUBFOLDER)

    def _scan_source(self, source_type: str, index: DocumentIndex | MailIndex, now: datetime) -> bool:
        binding = self._watcher_binding(source_type)
        if binding is None:
            return True
        try:
            if isinstance(index, DocumentIndex):
                index.detect_arrivals(yield_to=self._foreground_requested)
            elif not index.scan(yield_to=self._foreground_requested):
                return False
        except BackgroundYield:
            return False  # an interrupted listing doesn't spend the watcher's cadence
        except MailError:
            pass  # the previous index stands; the source can retry on its normal cadence
        self._scanned[source_type] = now
        self._read_apple_notes(source_type)
        prints = index.fingerprints() if hasattr(index, "fingerprints") else None
        if self._watcher_binding(source_type) == binding:
            self.source_watch.polled(source_type, prints, bool(index.coverage()["complete"]), now, grant_id=binding)
        return True

    def _refresh_adapter_types(self) -> None:
        """The record domains the owner may designate: all of them, except that Finance and Health wait for a passed restore drill when the Core was told to require one."""
        c = self.config
        adapters = [
            *c.records,
            *(OWN_RECORD_SOURCES if c.search_own_records and c.edits_key is not None else ()),
            *([c.photos[0]] if c.photos is not None else []),
            *(["public_web"] if c.egress is not None else []),
        ]  # public web is offered only when a search service is configured
        self.designation.allow_adapter_types(name for name in adapters if not self._waits_for_backup(name))

    def _waits_for_backup(self, source_type: str) -> bool:
        """G-O05: Finance and Health open only after a backup was made and restored as a test."""
        c = self.config
        return c.require_restore_drill and load_rules().is_restricted(source_type) and not drill_passed(c.data_dir, c.clock)

    def _disk_pressure(self, path: Path) -> str:
        total, _used, free = self.config.disk_usage(path)
        return pressure_of(free, total)

    def _backup_storage_allows(self, destination: Path) -> bool:
        try:
            same_disk = destination.stat().st_dev == self.config.data_dir.stat().st_dev
            return self._disk_pressure(self.config.data_dir if same_disk else destination) == "ok"
        except OSError:
            return False  # a disappeared or unmeasurable disk never gets a new backup

    def _work(self) -> None:
        failures = 0
        while not self._stop.is_set():
            try:
                self._task_round()
                failures = 0
            except Exception as error:  # noqa: BLE001  (the task worker never dies; it logs the type only and backs off)
                failures += 1
                self.config.log.emit("worker.failed", "service", "worker-loop", error_code="internal_error", exception=type(error).__name__)
            self._stop.wait(retry_delay(failures))

    def _maintenance_loop(self) -> None:
        failures = 0
        while not self._stop.is_set():
            try:
                self._maintenance_round()
                failures = 0
            except Exception as error:  # noqa: BLE001  (indexing errors should not stop the task worker; the type only, then back off)
                failures += 1
                self.config.log.emit("maintenance.failed", "service", "maintenance-loop", error_code="internal_error", exception=type(error).__name__)
            self._stop.wait(retry_delay(failures))

    def _release_lock(self) -> None:
        fd, self._lock_fd = self._lock_fd, -1
        if fd >= 0:
            os.close(fd)

    def close(self, drain_seconds: float = CLOSE_DRAIN_SECONDS) -> bool:
        """Stop all work before touching stores. Keep the data-folder lock until cleanup is confirmed."""
        deadline = time.monotonic() + max(drain_seconds, 0.0)
        if not self._lifecycle_lock.acquire(timeout=max(deadline - time.monotonic(), 0.0)):
            return False
        try:
            if self._lock_fd < 0:
                return True
            return self._close_owned(deadline)
        finally:
            self._lifecycle_lock.release()

    def _close_owned(self, deadline: float) -> bool:
        self._stop.set()
        self.api.begin_shutdown()
        self.direct_mail.close()
        stalled = not self._stop_listener(deadline)
        for thread in self._threads:
            thread.join(max(deadline - time.monotonic(), 0.0))
            stalled = stalled or thread.is_alive()
        if stalled or not self._close_drained_stores():
            self.config.log.emit("shutdown.failed", "service", "shutdown", error_code="internal_error")
            return False
        self._release_lock()
        return True

    def _stop_listener(self, deadline: float) -> bool:
        if self.server is None:
            return True
        listener = self._listener
        # BaseServer.shutdown waits for serve_forever. Use a single helper so
        # an unresponsive listener cannot eat the entire shutdown indefinitely.
        if listener is not None and listener.is_alive():
            if self._listener_stop is None:
                stop = threading.Thread(target=self.server.shutdown, daemon=True)
                try:
                    stop.start()
                except RuntimeError:
                    return False
                self._listener_stop = stop
            self._listener_stop.join(max(deadline - time.monotonic(), 0.0))
            listener.join(max(deadline - time.monotonic(), 0.0))
            if self._listener_stop.is_alive() or listener.is_alive():
                return False
        self.server.server_close()
        return self.server.drain(max(deadline - time.monotonic(), 0.0))

    def _close_drained_stores(self) -> bool:
        if self._remaining_closers is None:
            internal = [
                self.tasks,
                self.edits,
                self.memory,
                self.learning,
                self.designation,
            ]
            self._remaining_closers = [
                *(index.close for index in self.indexes.values()),
                *([] if self.ledger is None else [self.ledger.close]),
                *([] if self.mail_mirror is None else [self.mail_mirror.close]),
                *self.config.closers,
                *(store.close for store in internal if store is not None),
            ]
        failed = []
        for close in self._remaining_closers:
            try:
                close()
            except Exception:  # noqa: BLE001 - attempt each resource; retry only failures, retaining the lock
                failed.append(close)
        self._remaining_closers = failed
        return not failed
