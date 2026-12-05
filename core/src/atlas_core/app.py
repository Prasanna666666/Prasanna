"""The composition root: the one place that builds a running Core from its parts and connects them (WP3 hardening).

It adds no behaviour of its own. It wires what the other modules already guarantee: the owner's designation gates every index and the policy; a revocation purges the index AND
everything the task store derived from it; the model is reached only through the gateway behind the policy gate; coverage comes from the indexes; the API is served on the owner-only
socket. Everything platform-specific is injected (the secure-storage anchor, the OS-permission provider, the real mailbox adapter, the MLX runtime, the Keychain-backed keys), so
this file is verified on Linux with the deterministic fakes and the Mac pieces plug into the same seams.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import shutil
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any

from .access import OSPermissionProvider, SourceAccess
from .actions import GENESIS, ActionGateway, ApprovalFile, AuditEntry, AuditFile, IdempotencyFile, anchored
from .api import CoreApi
from .backup import drill_passed
from .backup_schedule import BackupEngine, BackupSchedule
from .briefing import BriefingService, BriefingSources
from .capabilities import CoreState, asks_first, registry
from .changes import ChangeLog
from .connectors import Adapter, ConnectorHub, SecretStore, catalogue
from .consent import ConsentService
from .designation import SCHEMA_VERSION as designation_schema
from .designation import DesignationStore, RollbackAnchor
from .devices import CoreIdentity, DeviceDirectory
from .documents import ARRIVAL_BATCH, DocumentIndex
from .documents import SCHEMA_VERSION as documents_schema
from .egress import EgressGateway
from .errors import CoreError
from .events import SafeLog
from .evidence import StoredSource
from .finance_calc import MONEY_DOMAIN
from .health_calc import HEALTH_DOMAIN
from .identity import BootstrapGate, ClientRegistry
from .intelligence import Gateway, ModelRuntime, Router, Signals
from .mail import SCHEMA_VERSION as mail_schema
from .mail import Mailbox, MailError, MailIndex
from .memory import SCHEMA_VERSION as memory_schema
from .memory import MemoryStore
from .models import Manifest, ModelRejected, ModelStore
from .operations import DeviceOperations, Operations
from .policy import PolicyEngine
from .record_actions import register_record_actions
from .records import Record
from .recordstore import SCHEMA_VERSION as records_schema
from .recordstore import RecordStore, StoreError
from .rules import load_rules
from .service import Deps, ResearchGate, TaskService
from .source_watch import DEFAULT_CADENCE_MINUTES, SourceWatchers
from .storage import StorageReport, pressure_of
from .storage import report as storage_report
from .storage import status as storage_status
from .sync import SyncService
from .tasks import SCHEMA_VERSION as tasks_schema
from .tasks import TaskStore
from .transport import UnixServer, serve_unix
from .updater import UpdateOperations
from .watchers import Notification, NotificationCenter, storage_pressure
from .web import EngineFactory, WebReader

INDEX_SLICE = 20
CLOSE_DRAIN_SECONDS = 10.0  # how long close() waits for requests in flight before it closes the stores
RESCAN_SECONDS = DEFAULT_CADENCE_MINUTES * 60  # how often a permitted source is listed again to notice changes, by default (each watcher has its own cadence)
WATCH_SECONDS = 60  # how often the watchers look for what needs the owner's attention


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
    mailbox: tuple[str, Mailbox] | None = None  # (source type name, adapter)
    records: Mapping[str, tuple[Mailbox, str]] = field(
        default_factory=dict
    )  # Stage 5 domains: source type -> (read-only record source, that store's own key); one encrypted index per type
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    allowed_uids: Iterable[int] | None = None
    egress: EgressGateway | None = None  # public-web research; None (the default) means the Core makes no outbound request at all
    memory_key: str | None = None  # the key of the owner's governed memory store (UC-028); None means the Core keeps no memory and serves no memory routes
    edits_key: str | None = None  # the key of the owner's own edits store (Calendar, Contacts, Notes); None means the Core has no owner actions and no sync
    outbox: Callable[[dict[str, Any]], dict[str, Any]] | None = (
        None  # the platform sender for `calendar.send_invitation` (a real adapter is not built; None means the action does not exist)
    )
    erase: Callable[[str], None] | None = None  # the platform's irreversible removal behind the approval-gated `*.erase` actions (None: they do not exist)
    disk_usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage  # (total, used, free) of the data folder's disk; tests inject a nearly full one
    web_engine: EngineFactory | None = None  # makes an isolated browser for one allowed host; without it no web reading is offered
    secrets: SecretStore | None = None  # where connector credentials live (the Keychain on the Mac); without it no connectors are offered
    connector_adapters: Mapping[str, Adapter] | None = None  # vendor adapters that replace the bundled one, by integration id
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
    """The schema version of each of the Core's stores as THIS code writes it. Every store upgrades itself (additively) to this version when it is opened and refuses a newer one, so while this Core runs
    the data folder's stores are at exactly these versions (what a rollback target must understand)."""
    return {
        "tasks": tasks_schema,
        "designation": designation_schema,
        "records": records_schema,
        "document_index": documents_schema,
        "mail_index": mail_schema,
        "memory": memory_schema,
    }


class CoreAlreadyRunning(RuntimeError):
    """Another Core already owns this data folder (its stores, its socket). The second one must not start, bind, or unlink anything."""


def _lock_data_dir(data_dir: Path) -> int:
    fd = os.open(data_dir / "core.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # released by the OS if the holder dies, so a crash never leaves a stale lock
    except OSError:
        os.close(fd)
        raise CoreAlreadyRunning("another Core owns this data folder") from None
    return fd


def acquire_data_dir(data_dir: Path) -> int:
    """Create the data folder if needed and take its single-owner lock. The starting process calls this first, so that no Keychain key is provisioned and no store is opened by a second Core that would lose."""
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    return _lock_data_dir(data_dir)


class _Retriever:
    def __init__(self, indexes: dict[str, Any]) -> None:
        self._indexes = indexes

    def search(self, source_type: str, query: str) -> Iterable[dict[str, Any]]:
        index = self._indexes.get(source_type)
        return [] if index is None else index.search(source_type, query)


class _Sources:
    """The evidence store: a source id belongs to exactly one index, and an index resolves only its own."""

    def __init__(self, indexes: dict[str, Any]) -> None:
        self._indexes = indexes

    def get(self, source_id: str) -> StoredSource | None:
        for index in self._indexes.values():
            found = index.get(source_id)
            if found is not None:
                return found
        return None


class _Mode:
    """The owner's selected model mode, in memory only: it starts as `default` every time the Core starts (the deep tier is never on by accident)."""

    def __init__(self, ready: Callable[[str], bool] = lambda _mode: True) -> None:
        self._mode, self._lock, self._ready = "default", threading.Lock(), ready

    def get(self) -> str:
        with self._lock:
            return self._mode

    def set(self, mode: str) -> None:
        """Select a mode for the NEXT task (a task already asked keeps its own). A mode whose model is not imported and verified now is refused and nothing changes (UC-L09)."""
        if not self._ready(mode):
            raise CoreError("conflict")
        with self._lock:
            self._mode = mode


class Core:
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
        opened += [getattr(self, name, None) for name in ("memory", "edits", "tasks", "designation")]
        for store in [s for s in opened if s is not None]:
            try:
                store.close()
            except Exception:  # noqa: BLE001,S112 - best effort: the construction already failed and is re-raised
                continue
        for closer in c.closers:
            try:
                closer()
            except Exception:  # noqa: BLE001,S112
                continue

    def _build_indexes(self, c: CoreConfig) -> dict[str, Any]:
        """One encrypted, guarded index per configured source type: documents, Mail, and the Stage 5 domains (the same exact, purgeable index as Mail, one store and one key per type)."""
        indexes: dict[str, Any] = {}
        try:
            if c.documents is not None:
                name, root = c.documents
                indexes[name] = DocumentIndex(c.data_dir / "documents.db", c.documents_key, root, name, access=self.access)
            if c.mailbox is not None:
                name, adapter = c.mailbox
                indexes[name] = MailIndex(c.data_dir / "mail.db", c.mail_key, adapter, name, access=self.access)
            for name, (source, key) in c.records.items():
                indexes[name] = MailIndex(c.data_dir / f"{name}.db", key, source, name, access=self.access)
        except BaseException:
            self.indexes = indexes  # the ones already open are closed by the constructor's failure path
            raise
        return indexes

    def _build(self, c: CoreConfig) -> None:
        self.mode = _Mode(self._mode_ready)
        self.egress = c.egress
        self.config, self.clock = c, c.clock
        self.designation = DesignationStore(c.data_dir / "designation.db", c.designation_key, c.clock, anchor=c.anchor)
        self.designation.verify()
        self.access = SourceAccess(self.designation, c.os_permissions, c.clock)
        self.indexes = self._build_indexes(c)
        self._refresh_adapter_types()
        self.tasks = TaskStore(c.data_dir / "tasks.db", c.task_key)
        models = ModelStore(c.data_dir / "models", c.manifest, c.model_record_key)
        self.models = models
        self.notifications = NotificationCenter(c.data_dir / "notifications.json", c.notify, c.clock)
        self.source_watch = SourceWatchers(
            c.data_dir, self.indexes, self.access.permitted, c.clock, self.notifications.offer, c.timezone
        )  # UC-038: one watcher per local source, its cadence and budget; a source that is not permitted is not looked at
        self.gateway = Gateway(models, Router(c.manifest.entries()), c.runtime, signals=lambda: Signals(mode=self.mode.get()), log=c.log)
        self.service = TaskService(
            Deps(
                self.tasks,
                PolicyEngine(self.access),
                _Retriever(self.indexes),
                self.gateway,
                _Sources(self.indexes),
                c.log,
                clock=c.clock,
                coverage={t: index.coverage for t, index in self.indexes.items()},
                research=ResearchGate(c.egress, c.live_network),
                finance_records=self._domain_records(c, MONEY_DOMAIN),
                health_records=self._domain_records(c, HEALTH_DOMAIN),
                scope=self._open_scope,
                mode=self.mode.get,
            )
        )
        for source_type, index in self.indexes.items():  # a revocation removes the index AND what tasks derived from it
            self.designation.register_purge(source_type, self._purger(source_type, index))
        self.consent = ConsentService(self.designation, self.access, self.indexes, c.os_requester)
        self.clients = c.clients or ClientRegistry(path=c.data_dir / "clients.json")
        self.operations = self._build_operations(c)
        self.web = None if (self.action_gateway is None or c.web_engine is None) else WebReader(c.data_dir, c.web_engine, self.action_gateway, clock=c.clock)
        self.connectors = None if (self.action_gateway is None or c.secrets is None) else ConnectorHub(self.action_gateway, c.secrets, c.connector_adapters)
        self.device_operations = self._build_devices(c)
        self._build_owner_services(c)
        self.api = self._build_api(c)
        self.server: UnixServer | None = None
        self._scanned: dict[str, datetime] = {}
        self._watched: float | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def _build_owner_services(self, c: CoreConfig) -> None:
        self.changes = None if self.edits is None else ChangeLog(self.edits, self.indexes, c.clock)
        self.briefing = BriefingService(c.data_dir, self._briefing_sources(c), c.clock, self.notifications.offer, c.timezone)
        self.backups = None if c.backups is None else BackupSchedule(c.data_dir, c.backups, c.clock)
        self.memory = None if c.memory_key is None else MemoryStore(c.data_dir / "memory.db", c.memory_key, c.clock, known_source=self._memory_source_available)
        if c.updates is not None:
            c.updates.data_schemas = c.updates.data_schemas or current_schemas  # the rollback schema check
            c.updates.backup = (
                None if self.backups is None else self.backups.backup_for_update
            )  # the pre-update backup policy: an update is installed only after a verified backup

    def _memory_source_available(self, source_id: str) -> bool:
        for source_type, index in self.indexes.items():
            if self.access.permitted(source_type) and index.get(source_id) is not None:
                return self.access.permitted(source_type)
        return False

    def _build_api(self, c: CoreConfig) -> CoreApi:
        """The edge: the API over the service, the client registry and the optional consent, actions and device parts. With no owner enrolled it starts only with a one-time code (or the development stand-in)."""
        gate = None
        if not self.clients.has_owner():
            if c.bootstrap_code is None and not c.open_bootstrap:
                raise ValueError("no owner client is enrolled: start the Core with a one-time bootstrap code")  # fail closed
            gate = BootstrapGate(c.bootstrap_code) if c.bootstrap_code is not None else None
        return CoreApi(
            self.service,
            self.clients,
            c.log,
            c.clock,
            consent=self.consent,
            bootstrap=gate,
            mode=self.mode,
            ops=self.operations,
            devices=self.device_operations,
            updates=c.updates,
            connectors=self.connectors,
            web=self.web,
            storage=self._storage_status,
            notifications=self.notifications,
            capabilities=self.capabilities,
            changes=self.changes,
            backups=self.backups,
            briefing=self.briefing,
            watchers=self.source_watch,
            memory=self.memory,
        )

    def _briefing_sources(self, c: CoreConfig) -> BriefingSources:
        """What a briefing reads (UC-014, UC-029): the attention list, the owner's own calendar, notes and travel records, unusual expenses through the
        Finance summary (which checks the Finance grant itself) and the change log. Each is absent when this Core does not have it."""
        edits = self.edits

        def own_records() -> list[tuple[str, str, str, Mapping[str, Any]]]:
            assert edits is not None
            return [
                (s.record.domain, s.record.record_id, s.record.title, dict(s.record.fields))
                for d in ("calendar", "notes", "travel")
                for s in edits.in_domain(d)
            ]

        return BriefingSources(
            attention=None if self.operations is None else self.operations.attention,
            records=None if edits is None else own_records,
            finance=self.service.finance_summary if MONEY_DOMAIN in c.records else None,
            changes=None if self.changes is None else self.changes.summary,
        )

    def _storage_report(self) -> StorageReport:
        paths = self.backups.usage_paths() if self.backups is not None else None
        return storage_report(self.config.data_dir, backup_paths=paths, usage=self.config.disk_usage)

    def _storage_status(self) -> dict[str, Any]:
        """The owner's storage view (UC-044, UC-L24): sizes by category, free space, pressure and what Atlas does about it. Nothing is deleted to make room."""
        return storage_status(self._storage_report())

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
        state = CoreState(
            offered={name: rules.deferred_to(name) is not None for name in rules.raw["source_types"]},
            readable=readable,
            turned_on=frozenset(t for t in readable if self.access.permitted(t)),
            own_records=() if self.edits is None else ("calendar", "contacts", "notes", "travel"),
            summaries={MONEY_DOMAIN: MONEY_DOMAIN in c.records, HEALTH_DOMAIN: HEALTH_DOMAIN in c.records},
            connectors=None if self.connectors is None else listed,
            catalogue=tuple(sorted(catalogue())),
            research_configured=c.egress is not None,
            research_live=c.egress is not None and c.live_network,
            browser=self.web is not None,
            models={e.model_id: self.models.is_imported(e.model_id) for e in c.manifest.entries()},
            actions={} if self.action_gateway is None else asks_first((spec.name, spec.category) for spec in self.action_gateway.specs()),
        )
        return registry(state)

    def watch(self) -> int:
        """One round of the watchers: what needs the owner's attention becomes a content-free notification, kept durably and offered once (quiet hours hold
        what is not urgent). Returns how many were delivered now."""
        delivered = self.notifications.release_held()
        if self.operations is None:
            return delivered
        for item in self.operations.attention()["items"]:
            n = Notification(item["kind"], item["record_id"], item["priority"], item["key"])
            delivered += self.notifications.offer(n) == "delivered"
        return delivered

    @staticmethod
    def _domain_records(c: CoreConfig, domain: str) -> Callable[[], list[Record]] | None:
        """The records of a restricted domain (Finance, Health), if this Core has a source that can list them (read only when the service has checked the grant)."""
        entry = c.records.get(domain)
        records = getattr(entry[0], "records", None) if entry else None
        return None if records is None else (lambda: list(entry[0].records.values()))  # type: ignore[index, union-attr]

    def _mode_ready(self, mode: str) -> bool:
        """Whether `mode` can be selected now (UC-L09): `default` always can (it is the primary and its fallbacks, checked again at every load); `research` only while a deep-tier model
        of the signed manifest is imported and its files verify against it right now. An unverified model is never selected, and nothing falls back to the primary in silence."""
        if mode != "research":
            return True
        for entry in self.config.manifest.entries():
            if entry.role != "deep":
                continue
            try:
                self.models.verify_for_load(entry.model_id)
            except (ModelRejected, OSError):
                continue
            return True
        return False

    def _open_scope(self) -> list[str]:
        """The source types a question may use right now: a current grant and the platform's permission, and never a restricted domain (Finance and Health have their own summaries)."""
        rules = load_rules()
        return [t for t in self.indexes if self.access.permitted(t) and not rules.is_restricted(t)]

    def _build_devices(self, c: CoreConfig) -> DeviceOperations:
        """Device pairing and revocation: the Core's own identity key (created once, mode 0600) and the directory of paired devices."""
        identity = CoreIdentity(c.data_dir / "identity.key")
        return DeviceOperations(DeviceDirectory(self.clients, identity, c.data_dir / "devices.json", c.clock), identity.public_key)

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
        if c.edits_key is None:
            return None
        self.edits = RecordStore(c.data_dir / "edits.db", c.edits_key, frozenset({"calendar", "contacts", "notes", "travel"}), c.clock)
        audit = AuditFile(c.data_dir / "actions-audit.jsonl")
        history = self._recover_action_audit(audit, self.edits)
        if history is None:
            c.log.emit(
                "api.request", "service", "actions-audit", error_code="internal_error"
            )  # a history that does not verify: no actions are served until the owner looks at it
            self.edits.close()
            self.edits = None
            return None
        try:
            gateway = ActionGateway(
                c.clock,
                audit,
                history,
                IdempotencyFile(c.data_dir / "actions-idempotency.jsonl"),
                receipts=self.edits,
                approvals=ApprovalFile(c.data_dir / "actions-approvals.jsonl"),
                anchor=self.edits.set_audit_anchor,
            )
        except ValueError:  # approval state that does not replay cleanly: no actions are served (as for a damaged audit)
            c.log.emit("api.request", "service", "actions-approvals", error_code="internal_error")
            self.edits.close()
            self.edits = None
            return None
        self.action_gateway = gateway
        register_record_actions(gateway, self.edits, c.outbox, c.erase)
        edits = self.edits

        def version_of(record_id: str) -> int | None:
            try:
                return edits.get(record_id, include_deleted=True).version
            except StoreError:
                return None

        return Operations(gateway, SyncService(gateway, self.clients, version_of, c.data_dir / "sync-receipts.jsonl"), self.edits, self._storage_alerts)

    def _purger(self, source_type: str, index: Any) -> Callable[[], None]:
        def purge() -> None:
            self.source_watch.stop(source_type, "source_revoked")  # the watcher stops before anything else is read, and forgets its baseline
            self._scanned.pop(source_type, None)  # a new grant starts from an empty index and a fresh scan at once
            index.purge()
            self.service.purge_source_type(source_type)

        return purge

    # -- running -------------------------------------------------------------------------------------------------------------------------------
    def start(self) -> str:
        """Finish owed purges, recover interrupted tasks, bind the socket and start the worker. Returns the socket path."""
        self.designation.run_pending_purges()
        self.service.recover()
        self.server = serve_unix(self.config.socket_path, self.api, self.config.allowed_uids)
        if self.connectors is not None:
            checker = threading.Thread(
                target=self.connectors.verify_all, daemon=True
            )  # connected services are checked in the background; none may act before it answers ok
            checker.start()
            self._threads.append(checker)
        for target in (self.server.serve_forever, self._work):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)
        return str(self.config.socket_path)

    def tick(self) -> None:
        """One round of background work: expire what is overdue, run a queued task, and take one bounded slice of each index that is currently permitted."""
        self.service.expire_due()
        for task_id in self.tasks.ids_in(("queued",)):
            self.service.run(task_id)
        if self._watched is None or time.monotonic() - self._watched >= WATCH_SECONDS:
            self._watched = time.monotonic()
            self.watch()
        self._refresh_adapter_types()
        if self.backups is not None:
            with contextlib.suppress(OSError):  # a destination that fails part way is reported by the next status; the rest of the round still runs
                self.backups.tick()
        with contextlib.suppress(OSError):  # a briefing that cannot be written now is produced on a later tick of the same period
            self.briefing.tick()
        if self.memory is not None:
            self.memory.purge_expired()  # an expired memory is deleted for good even when nobody reads memory
        critical = self._disk_critical()
        for source_type, index in self.indexes.items():
            if self.tasks.has_queued():
                return  # a question that arrived during maintenance gets the next round before any more indexing
            if not self.access.permitted(source_type):  # nothing is scanned or read without a current grant and platform permission
                self._scanned.pop(source_type, None)
                self.source_watch.stop(source_type, "not_permitted")
                continue
            if critical:  # the disk is nearly full: no new items are taken in (the pause is shown in coverage); nothing already stored is touched, and questions are still answered
                index.pause_growth("disk_pressure")
                continue
            now = self.clock()
            arrivals = hasattr(index, "watch_arrivals")  # UC-039: a designated folder's arrivals are journalled once and applied a bounded batch per round
            if self.source_watch.due(source_type, now):  # its watcher's cadence and daily budget (UC-038); permission is checked again first
                with contextlib.suppress(
                    MailError
                ):  # the source did not answer (or answered nonsense): the index stands as it was, and the next try comes after the cadence
                    if arrivals:
                        index.detect_arrivals()  # what changed since the stored snapshot is journalled once, not a full rescan
                    else:
                        index.scan()
                self._scanned[source_type] = now
                prints = index.fingerprints() if hasattr(index, "fingerprints") else None
                self.source_watch.polled(source_type, prints, bool(index.coverage()["complete"]), now)
            if arrivals:
                index.apply_arrivals(ARRIVAL_BATCH)
            index.run(INDEX_SLICE, yield_to=self.tasks.has_queued)

    def _refresh_adapter_types(self) -> None:
        """The record domains the owner may designate: all of them, except that Finance and Health wait for a passed restore drill when the Core was told to require one."""
        c = self.config
        rules = load_rules()
        held_back = c.require_restore_drill and not drill_passed(c.data_dir, c.clock)
        self.designation.allow_adapter_types(name for name in c.records if not (held_back and rules.is_restricted(name)))

    def _disk_critical(self) -> bool:
        total, _used, free = self.config.disk_usage(self.config.data_dir)
        return pressure_of(free, total) == "critical"

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001  (the worker never dies; a failing round is simply tried again)
                self.config.log.emit("api.request", "service", "worker-loop", error_code="internal_error")
            self._stop.wait(0.05)

    def _release_lock(self) -> None:
        fd, self._lock_fd = self._lock_fd, -1
        if fd >= 0:
            os.close(fd)

    def close(self, drain_seconds: float = CLOSE_DRAIN_SECONDS) -> bool:
        """Stop and release. Active work is stopped first and waited for, within `drain_seconds` in total (requests and workers share the one deadline). Returns True when everything has finished and the stores and the data-directory lock were released.
        Returns False, with the stores still open and the lock still held, when a request or worker could still be using them: closing them under live work is worse than staying owned, so the caller
        ends the whole process (which releases both) instead of continuing."""
        deadline = time.monotonic() + max(drain_seconds, 0.0)  # one total bound for the whole wait, not a fresh allowance for each step
        self._stop.set()
        self.api.begin_shutdown()  # open streams end at their next step
        stalled = False
        if self.server is not None:
            self.server.shutdown()  # no new request is accepted
            self.server.server_close()
            stalled = not self.server.drain(max(deadline - time.monotonic(), 0.0))
        for thread in self._threads:
            thread.join(max(deadline - time.monotonic(), 0.0))  # the worker and the connector check finish before any store they use is closed
            stalled = stalled or thread.is_alive()
        if stalled:
            self.config.log.emit(
                "api.request", "service", "shutdown", error_code="internal_error"
            )  # incomplete shutdown: reported, nothing closed under live work
            return False
        for index in self.indexes.values():
            index.close()
        for closer in self.config.closers:
            closer()
        self.tasks.close()
        if self.edits is not None:
            self.edits.close()
        if self.memory is not None:
            self.memory.close()
        self.designation.close()
        self._release_lock()
        return True
