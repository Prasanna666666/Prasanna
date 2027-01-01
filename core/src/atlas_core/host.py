"""The machine-specific part of a real Core: where its keys, its rollback anchor, its OS-permission provider, its mailbox adapter and its model engine come from.

On a Mac these are the Keychain (`macos.KeychainItems`, `macos.KeychainAnchor`), a folder-permission probe (`macos.FolderPermissions`), the Apple Mail reader (`macos.EmlxMailbox`) and
the MLX engine in the isolated worker. This path is a dropped-path record: the Mac app was dropped on 20 Dec 2026 (open item A-27), hosted macOS CI is not a gate, and no run here exercises the Keychain, the MLX worker or Mail. On any other platform the production factory refuses to build a Core;
it never falls back to a development stand-in. Tests and development supply their own factory with the explicit `--allow-custom-factory` flag of `serve`.

Source type names (which folder is "documents", which is "mail") come from the caller, never from this file: the policy rules are the only place they are defined.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import os
import plistlib
import re
import stat
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import access_history_backup, device_backup, keyrestore
from .access import GRANTED, PermissionEvidence
from .app import CoreConfig
from .backup import BackupError
from .backup_schedule import KeyedBackups
from .document_worker import NativeDocumentOCR
from .egress import EgressGateway, PublicRequestBudget, public_search_template
from .fetch_worker import IsolatedTransport
from .finance_calc import MONEY_DOMAIN
from .gguf_runtime import GgufRuntime, LocalModelRuntimes
from .gmail_sign_in import GmailSignIn
from .health_calc import HEALTH_DOMAIN
from .intelligence import ModelRuntime
from .isolated import IsolatedEngine
from .macos import EmlxMailbox, FolderPermissions, KeychainAnchor, KeychainError, KeychainItems, KeychainSecrets, Runner, connector_installation_scope
from .maintenance import BACKUP_PHRASE_ITEM, BUNDLE_ITEMS, KEY_ITEMS
from .mlx_runtime import MlxRuntime
from .models import Manifest, ModelRejected
from .photo_look import apple_look
from .recordstore import OWN_RECORD_SOURCES, RecordStore, StoredRecords
from .rules import load_rules
from .sandbox import SandboxUnavailable, WorkerReadScope
from .updater import Installer, UpdateError, UpdateOperations
from .x_timeline import TimelineSession


class HostUnavailable(RuntimeError):
    """This machine cannot provide the real platform parts."""


class NotKeyOwner(HostUnavailable):
    """The account's store keys belong to another data folder (or a restore holds them too long): this folder's start is refused before any key
    is read or store opened, so another installation's files are never opened under the wrong keys and never orphaned."""


class KeychainLocked(HostUnavailable):
    """The Keychain would not give the store keys. On a Mac that has just restarted this is the normal state until the owner signs in (FileVault stays on; there is no auto-login): the Core does not start,
    says so with its own exit code, and the app shows "Mac needs owner sign-in"."""


class LocalRuntimeUnavailable(HostUnavailable):
    """The explicitly requested owner-managed runtime could not be configured."""


@dataclass
class HostOptions:
    """Options for the host: the optional documents and mail folders with their source types."""

    documents: tuple[str, Path] | None = None  # (source type name from the policy rules, the folder designated for it)
    mail: tuple[str, Path] | None = None  # (source type name, the Apple Mail folder)
    manifest_pubkey: Path | None = None  # the installed public key (32 raw bytes) that signed the model manifest
    update_root: Path | None = None  # where the app's own versions live (`versions/`, `current`, `previous`); without it the Core offers no update screen
    update_pubkey: Path | None = None  # the installed public key (32 raw bytes) that signs releases
    public_search_url: str | None = None  # explicit credential-free endpoint; no default provider
    running_release_version: str | None = None  # bundled app's declared version, to prevent installing older siblings
    allow_signed_gguf: bool = False  # owner-managed local host only; never enabled by the packaged app
    document_ocr_helper: Path | None = None
    request_qualified_mail_review: bool = False
    require_strict_local_model: bool = False
    gmail_desktop_client: str | None = None
    outlook_desktop_client: str | None = None
    allow_metered_x_reads: bool = False
    photos: tuple[str, Path] | None = None  # (source type name, the photos folder)


@dataclass
class HostEnv:
    """Environment facts for the host: the platform and the command runner."""

    platform: str = sys.platform
    runner: Runner = field(default=subprocess.run)
    account: str | None = None
    runtime: ModelRuntime | None = None  # None: the MLX engine in the isolated worker
    restore_lock: Path | None = None  # None: the account-wide key-restore lock (keyrestore.ACCOUNT_LOCK)


class OwnStorePermissions:
    """Atlas's own stores (the Finance records) have no operating-system permission to ask for: the owner's grant in Atlas, judged by the policy (a grant for exactly that domain with a `restricted`
    ceiling, and a passed restore drill), is the whole decision. Every other source type is delegated to the platform provider (folders, TCC)."""

    def __init__(self, own: frozenset[str], inner: Any) -> None:
        self._own, self._inner = own, inner

    def current(self, source_type: str) -> PermissionEvidence:
        """Return the operating-system permission evidence for a source type, using the own check where set."""
        if source_type in self._own:
            return PermissionEvidence(source_type, GRANTED, datetime.now(UTC))
        return self._inner.current(source_type)


def load_manifest(models_dir: Path, pubkey: Path | None) -> Manifest:
    """The signed manifest installed next to the models, or an EMPTY manifest (no model: answers say the local model is unavailable while typed functions continue). A manifest that
    is missing, unsigned or fails its signature gives no models, never a crash and never an unsigned model."""
    if pubkey is None:
        return Manifest([])
    try:
        return Manifest.from_files(models_dir, pubkey)
    except (OSError, ValueError, ModelRejected):
        return Manifest([])


def _restricted_stores(data_dir: Path, keys: dict[str, str]) -> tuple[dict[str, Any], tuple[Callable[[], None], ...]]:
    """The owner's Finance and Health records, each in its own encrypted store with its own key (imported with the maintenance commands), each indexed under its own key."""
    records: dict[str, Any] = {}
    closers: list[Callable[[], None]] = []
    for domain in (MONEY_DOMAIN, HEALTH_DOMAIN):  # the store, key and index key are named after the domain
        store = RecordStore(data_dir / f"{domain}-records.db", keys[f"{domain}-records"], frozenset({domain}))
        records[domain] = (StoredRecords(store, domain), keys[f"{domain}-index"])
        closers.append(store.close)
    return records, tuple(closers)


_ATLAS_RELEASE_REQUIREMENT = (
    '=anchor apple generic and identifier "invalid.atlas.app" '
    "and certificate 1[field.1.2.840.113635.100.6.2.6] exists "
    "and certificate leaf[field.1.2.840.113635.100.6.1.13] exists"
)


def _signed_mac_update(bundle: Path) -> bool:
    """Verify Apple's Developer ID Application signature without launching the candidate."""
    if sys.platform != "darwin":
        return False
    checks = (
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)],
        ["/usr/bin/codesign", "--verify", "-R", _ATLAS_RELEASE_REQUIREMENT, str(bundle)],
    )
    try:
        # Apply the explicit app identifier requirement to the app itself, not to nested Python binaries.
        return all(
            subprocess.run(  # noqa: S603 - fixed system executable; bundle path is a file operand  # nosec B603 - fixed argument list, no shell; the operands are fixed or generated
                check,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
            ).returncode
            == 0
            for check in checks
        )
    except (OSError, subprocess.SubprocessError):
        return False


def _update_core_help(executable: Path) -> bool:
    """Smoke the signed bundled Core's imports, not the live owner profile or the app UI."""
    if sys.platform != "darwin" or not executable.is_absolute():
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="atlas-update-smoke-") as isolated:
            completed = subprocess.run(  # noqa: S603 - fixed flags on an already authenticated bundled executable  # nosec B603 - fixed argument list, no shell; the operands are fixed or generated
                [str(executable), "-I", "-B", "-m", "atlas_core.serve", "--help"],
                cwd=isolated,
                env={"HOME": isolated, "TMPDIR": isolated, "PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=20,
                check=False,
            )
            # --help exits before bootstrap, data ownership, Keychain, network or socket setup.
            return completed.returncode == 0 and b"--data-dir" in completed.stdout and b"--socket" in completed.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def _release_bundle_version(staging: Path, version: str) -> bool:
    info = staging / "Atlas.app" / "Contents" / "Info.plist"
    try:
        if info.stat().st_size > 64 * 1024:
            return False
        metadata = plistlib.loads(info.read_bytes())
        return isinstance(metadata, dict) and metadata.get("CFBundleShortVersionString") == version
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


def _update_bundle_preflight(staging: Path, *, boot_core: bool = False, require_strict_local_model: bool = False) -> bool:
    """Check on-disk shape/signatures, and for installs optionally prove bundled Core imports."""

    bundle = staging / "Atlas.app"
    contents = bundle / "Contents"
    try:
        info = contents / "Info.plist"
        if info.stat().st_size > 64 * 1024:
            return False
        metadata = plistlib.loads(info.read_bytes())
        if not isinstance(metadata, dict) or metadata.get("CFBundleExecutable") != "Atlas" or metadata.get("CFBundlePackageType") != "APPL":
            return False
        if metadata.get("AtlasRequiresBundledCore") is not True:
            return False
        if require_strict_local_model and metadata.get("AtlasRequiresStrictLocalModel") is not True:
            return False
        resources = contents / "Resources"
        executable_files = (contents / "MacOS" / "Atlas", resources / "python" / "bin" / "python3")
        shape = all(file.is_file() and os.access(file, os.X_OK) for file in executable_files) and any(
            resource.is_dir() for resource in resources.glob("*_AtlasKit.bundle")
        )
        return shape and _signed_mac_update(bundle) and (not boot_core or _update_core_help(executable_files[1]))
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


_UPDATE_KEY_BYTES = 32


def _update_key(path: Path) -> Ed25519PublicKey | None:
    """Invalid provisioning disables Updates without preventing an otherwise healthy Core from starting."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_mode & 0o022 or before.st_size != _UPDATE_KEY_BYTES:
                return None
            raw = stream.read(_UPDATE_KEY_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (before.st_mtime_ns, before.st_ctime_ns, before.st_size) != (after.st_mtime_ns, after.st_ctime_ns, after.st_size):
                return None
            return Ed25519PublicKey.from_public_bytes(raw)
    except (OSError, ValueError):
        return None


def _updates(options: HostOptions) -> UpdateOperations | None:
    """Updates are offered only after an update release key is properly provisioned."""
    if options.update_root is None or options.update_pubkey is None or (key := _update_key(options.update_pubkey)) is None:
        return None

    policy = {"require_strict_local_model": True} if options.require_strict_local_model else {}

    def boot(path: Path) -> bool:
        return _update_bundle_preflight(path, boot_core=True, **policy)

    def locate(path: Path) -> bool:
        return _update_bundle_preflight(path, **policy)

    try:
        return UpdateOperations(
            Installer(options.update_root),
            key,
            healthy=boot,
            rollback_healthy=boot,
            locate_healthy=locate,
            version_matches=_release_bundle_version,
            running_version=options.running_release_version,
        )
    except (OSError, UpdateError):
        return None


KEY_NAMES = (
    "task-store",
    "designation-store",
    "documents-index",
    "mail-index",
    "edits-store",
    "memory-store",
    "finance-records",
    "finance-index",
    "health-records",
    "health-index",
)


def _backups(data_dir: Path, keys: dict[str, str], record_key: bytes, items: KeychainItems) -> KeyedBackups:
    def phrase() -> str:
        # Never provision a random phrase: only the owner can supply the phrase needed to restore on another Mac.
        try:
            secret = items.read(BACKUP_PHRASE_ITEM)
        except KeychainError:
            raise BackupError("recovery_phrase_not_set") from None
        if not secret:
            raise BackupError("recovery_phrase_not_set")
        return secret

    def read_history() -> dict[str, str]:
        try:
            values = {
                label: value
                for label, item in keyrestore.HISTORY_BUNDLE_ITEMS.items()
                if label != device_backup.KEY_LABEL and (data_dir / "history").is_dir() and (value := items.read(f"atlas-{item}"))
            }
            service = keyrestore.HISTORY_BUNDLE_ITEMS[device_backup.KEY_LABEL]
            if devices := device_backup.retained_value(data_dir, lambda: items.read(f"atlas-{service}")):
                values[device_backup.KEY_LABEL] = devices
            return values
        except (KeychainError, ValueError, access_history_backup.AccessHistoryError):
            raise BackupError("access_history_unavailable") from None

    bundle = keys | {"model-record": record_key.hex()}
    return KeyedBackups(
        data_dir,
        {db: keys[name] for db, name in KEY_ITEMS.items() if name in keys},
        {label: bundle[name] for label, name in BUNDLE_ITEMS.items()},
        phrase,
        history_keys=read_history,
    )


def _model_configuration(data_dir: Path, options: HostOptions, env: HostEnv) -> tuple[Manifest, ModelRuntime]:
    """The selected product ships MLX. An explicitly configured owner host can admit a second local adapter."""
    manifest = load_manifest(data_dir / "models", options.manifest_pubkey)
    if env.runtime is not None:
        if options.allow_signed_gguf:
            raise LocalRuntimeUnavailable("alternate local runtime cannot be combined with a test runtime")
        return manifest, env.runtime
    scope = WorkerReadScope(str(data_dir), tuple(str(entry[1]) for entry in (options.documents, options.mail) if entry is not None))
    if options.require_strict_local_model and options.allow_signed_gguf:
        raise LocalRuntimeUnavailable("the packaged local model cannot select an alternate worker profile")
    strict = options.require_strict_local_model
    mlx = MlxRuntime(
        IsolatedEngine("mlx", owner_scope=scope, strict_mlx_candidate=strict),
        side=IsolatedEngine("mlx", owner_scope=scope, strict_mlx_candidate=strict),  # starts no process until a small model is loaded
    )
    if options.allow_signed_gguf:
        return _alternate_runtime(manifest, options, mlx, scope)
    admitted = Manifest(entry for entry in manifest.entries() if entry.runtime == "mlx")
    return admitted, mlx


def _alternate_runtime(manifest: Manifest, options: HostOptions, mlx: MlxRuntime, scope: WorkerReadScope) -> tuple[Manifest, ModelRuntime]:
    """The owner-managed host's second local adapter (llama.cpp): only with a signing key, an installed runtime and an approved signed model."""
    if options.running_release_version is not None or options.update_root is not None or options.manifest_pubkey is None:
        raise LocalRuntimeUnavailable("alternate local runtime requires an owner-managed host and a model signing key")
    if importlib.util.find_spec("llama_cpp") is None:
        raise LocalRuntimeUnavailable("the requested alternate local runtime is not installed")
    admitted = Manifest(entry for entry in manifest.entries() if entry.runtime in {"mlx", "llama_cpp"})
    if not any(entry.runtime == "llama_cpp" for entry in admitted.entries()):
        raise LocalRuntimeUnavailable("no signed alternate local model is approved for this host")
    return admitted, LocalModelRuntimes(mlx, GgufRuntime(owner_scope=scope))


_MAX_BUNDLE_METADATA = 64_000


def _bundled_resources() -> Path | None:
    return next((root for root in Path(sys.executable).resolve().parents if root.name == "Resources" and root.parent.name == "Contents"), None)


def _mail_review_qualified(requested: bool) -> bool:
    if not requested:
        return False
    resources = _bundled_resources()
    if resources is None:
        raise HostUnavailable("The selected Mail review guard is not present in the bundle")
    try:
        info = resources.parent / "Info.plist"
        if info.is_symlink() or info.stat().st_size > _MAX_BUNDLE_METADATA:
            raise OSError
        with info.open("rb") as stream:
            metadata = plistlib.load(stream)
    except (OSError, ValueError, plistlib.InvalidFileException):
        raise HostUnavailable("The selected Mail review guard could not be verified") from None
    if not isinstance(metadata, dict) or metadata.get("AtlasMailAttachmentReviewQualified") is not True:
        raise HostUnavailable("The selected Mail review package has not been qualified")
    return True


def _automatic_document_ocr(helper: Path | None) -> NativeDocumentOCR | None:
    if helper is None:
        return None
    resources = _bundled_resources()
    if resources is None or helper.is_symlink() or helper.resolve() != resources.parent / "MacOS" / "AtlasDocumentOCR" or not helper.is_file():
        raise HostUnavailable("The automatic OCR worker is not the fixed bundled helper")
    try:
        return NativeDocumentOCR(helper.resolve())
    except SandboxUnavailable:
        raise HostUnavailable("The automatic OCR worker could not be verified") from None


def _connector_secrets(data_dir: Path, items: KeychainItems) -> KeychainSecrets | None:
    try:
        return KeychainSecrets(items, connector_installation_scope(data_dir))
    except KeychainError:
        return None  # a damaged or unsafe connection scope must not block local-only Atlas or open older credentials


def _mail_source(options: HostOptions, secrets: KeychainSecrets | None) -> tuple[tuple[str, Any] | None, GmailSignIn | None]:
    """Return an explicitly designated legacy Apple Mail folder, if any, and the Gmail OAuth sign-in.

    Gmail is never adapted into a local MailIndex. Its messages and attachments are read
    on demand by the live provider connector (DesktopMailPort); OAuth is its authority.
    """
    sign_in = None if secrets is None else GmailSignIn(secrets)
    if options.mail is not None:
        return (options.mail[0], EmlxMailbox(options.mail[1])), sign_in
    return None, sign_in


def _read_installed_keys(items: KeychainItems, data_dir: Path, restore_lock: Path | None) -> tuple[dict[str, str], bytes]:
    try:
        # under the account-wide restore lock: an interrupted restore is finished or undone, this folder's ownership of the keys is verified,
        # and only then are the keys read
        return keyrestore.open_keys(
            items, data_dir, restore_lock, lambda: ({name: items.secret(name) for name in KEY_NAMES}, bytes.fromhex(items.secret("model-record")))
        )
    except keyrestore.KeyRestoreError as error:
        if error.code in ("not_owner", "busy"):
            raise NotKeyOwner("this data folder does not own the store keys") from None
        raise KeychainLocked("the Keychain could not provide the store keys") from None
    except KeychainError:
        raise KeychainLocked("the Keychain could not provide the store keys") from None


def _configured_search_url(raw: str | None) -> str | None:
    try:
        return None if raw is None else public_search_template(raw)
    except ValueError:
        raise HostUnavailable("the public search endpoint configuration is invalid") from None


def _replacement_anchor_scope(data_dir: Path, designation_key: str) -> str | None:
    try:
        return keyrestore.replacement_anchor_namespace(data_dir, designation_key)
    except keyrestore.KeyRestoreError:
        raise HostUnavailable("The replacement access scope could not be verified.") from None


GMAIL_CLIENT_FILE = "gmail_client.json"  # in the Core data folder: {"client_id": "..."}; the public desktop client ID, never a secret (MAIL-09)
_GOOGLE_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{1,140}[.]apps[.]googleusercontent[.]com")


def _gmail_desktop_client(data_dir: Path) -> str | None:
    """The owner's public Google desktop client ID from the Core data folder, or None. A missing, unreadable or malformed file is not configured; a file with any key other than client_id (a client secret included) is refused and its values are not kept."""
    path = data_dir / GMAIL_CLIENT_FILE
    try:
        if path.is_symlink() or not path.is_file():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or set(raw) != {"client_id"} or not isinstance(raw["client_id"], str):
        return None
    client_id = raw["client_id"].strip()
    return client_id if _GOOGLE_CLIENT_ID.fullmatch(client_id) else None


def _desktop_mail_clients(options: HostOptions, data_dir: Path) -> dict[str, str]:
    gmail = options.gmail_desktop_client if options.gmail_desktop_client is not None else _gmail_desktop_client(data_dir)
    providers = (("gmail", gmail), ("outlook", options.outlook_desktop_client))
    return {name: value for name, value in providers if value is not None}


def _configured_desktop_connectors(options: HostOptions, data_dir: Path) -> dict[str, Any]:
    return {"mail_public_clients": _desktop_mail_clients(options, data_dir), "x_timeline": TimelineSession() if options.allow_metered_x_reads else None}


def build_config(data_dir: Path, socket_path: Path, bootstrap_code: str | None, options: HostOptions | None = None, env: HostEnv | None = None) -> CoreConfig:
    """Build the host configuration from the data folder, socket path, bootstrap code and options."""
    options, env = options or HostOptions(), env or HostEnv()
    if env.platform != "darwin":
        raise HostUnavailable("the real platform providers exist only for macOS")
    search_url = _configured_search_url(options.public_search_url)
    manifest, runtime = _model_configuration(data_dir, options, env)
    items = KeychainItems(env.account, env.runner)
    keys, record_key = _read_installed_keys(items, data_dir, env.restore_lock)
    folders = dict(entry for entry in (options.documents, options.mail, options.photos) if entry is not None)
    web_budget = PublicRequestBudget()
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    anchor_scope = _replacement_anchor_scope(data_dir, keys["designation-store"])
    records, closers = _restricted_stores(data_dir, keys)
    connector_secrets = _connector_secrets(data_dir, items)
    mailbox, gmail = _mail_source(options, connector_secrets)
    platform: Any = FolderPermissions(folders)
    permissions = OwnStorePermissions(frozenset({MONEY_DOMAIN, HEALTH_DOMAIN, *OWN_RECORD_SOURCES}), platform)
    return CoreConfig(
        **_configured_desktop_connectors(options, data_dir),
        data_dir=data_dir,
        socket_path=socket_path,
        task_key=keys["task-store"],
        designation_key=keys["designation-store"],
        documents_key=keys["documents-index"],
        photos=options.photos,
        # the photos key is derived from the documents key, with its own label: no new Keychain item, no restore change
        photos_key=hmac.new(keys["documents-index"].encode(), b"atlas photos index v1", hashlib.sha256).hexdigest() if options.photos else None,
        mail_key=keys["mail-index"],
        anchor=KeychainAnchor(items, anchor_scope),
        os_permissions=permissions,
        os_requester=None,  # no OS permission prompts on this build (the Mac sources were dropped)
        secrets=connector_secrets,
        records=records,
        index_on_grant=True,
        search_own_records=True,
        photo_look=apple_look(),
        understand=tuple(load_rules().raw["read_by_model"]),
        watch_pace=load_rules().raw["watch_pace"],
        closers=closers,
        manifest=manifest,
        model_record_key=record_key,
        runtime=runtime,
        documents=options.documents,
        documents_folder_file=None if options.documents is None else Path.home() / ".atlas_docs_folder",  # Settings page writes this file; the index follows it
        apple_driver=None,  # APL-01 is Dropped (22 Dec 2026): no Apple Reminders or Notes driver is registered by the host (PRD-3-06, no unrelated Apple adapter restored)
        mailbox=mailbox,
        gmail=gmail,
        automatic_document_ocr=_automatic_document_ocr(options.document_ocr_helper),
        qualified_mail_attachment_review=_mail_review_qualified(options.request_qualified_mail_review),
        edits_key=keys["edits-store"],  # reversible local edits; no sender or permanent eraser
        memory_key=keys["memory-store"],  # the owner's governed memory (UC-028): its own encrypted store and key
        drafts_key=hmac.new(
            keys["memory-store"].encode(), b"atlas occasion drafts v1", hashlib.sha256
        ).digest(),  # UC-024 drafts: encrypted in Atlas, never sent
        require_restore_drill=True,  # Finance and Health wait for a passed restore drill (G-O05)
        bootstrap_code=bootstrap_code,
        updates=_updates(options),
        backups=_backups(data_dir, keys, record_key, items),
        egress=None if search_url is None else EgressGateway(IsolatedTransport(), search_url=search_url, lock_search_host=True, budget=web_budget),
        live_network=search_url is not None,
        web_public_pages=EgressGateway(IsolatedTransport(), budget=web_budget),  # no network until the owner explicitly allows a site or requests one page
    )
