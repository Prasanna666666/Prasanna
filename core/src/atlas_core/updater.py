"""Authenticated update, atomic install and rollback of the app bundle (Stage 7). The owner's DATA is never touched by any of this.

* **Signed.** A release is a manifest (version, size, SHA-256 of the artefact) signed with an Ed25519 key whose PUBLIC half is installed with the app. An unsigned, wrongly signed or altered manifest, or an
  artefact that does not match its hash, is refused before anything is unpacked.
* **Never backwards by accident.** An update must be strictly newer than what is installed. Going back is a separate, explicit `rollback`, and only to a version that is still on disk.
* **Atomic.** The new version is unpacked into its own folder (no absolute paths, no `..`, no links), then a single `current` link is switched. A crash at any point leaves either the old version or the new one
  as `current`, never a mix. The candidate must pass the configured health check before activation; a failure leaves both existing pointers alone.
* **Data compatibility.** The Core's stores are additive and versioned and refuse a newer schema than they understand. A signed release names the schema version of each store it understands (`schemas`);
  that record is kept beside the installed version, and an explicit rollback is refused (`schema_newer_than_target`) when the data's schema of any store is newer than the target understands, or
  (`schema_unknown`) when the target's schemas were never recorded. This module does not open, move or migrate the data folder: the data's schemas are given to it.
* **Backup before update.** `UpdateOperations` takes and verifies a backup of the owner's data before installing (the `backup` seam); without one, or if it fails, nothing is installed.

The update CHANNEL (where the manifest and artefact are fetched from, and the one-click UI) is a separate seam: this module is given bytes.
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import unicodedata
import zipfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .errors import UpdateError
from .state_file import rename_directory, save_json_state, sync_directory, sync_directory_tree

_VERSION = re.compile(r"(\d{1,4})\.(\d{1,4})\.(\d{1,6})\Z")
MAX_ARTEFACT_BYTES = 2 * 1024**3
_MAX_MANIFEST_BYTES = 65536
_SIGNATURE_BYTES = 64
_CHUNK = 1 << 20
_MAX_PATH_BYTES = 4096
_MAX_PATH_LEVELS = 64
_MAX_COMPONENT_BYTES = 255
_VERSION_POINTER_PARTS = 2
_DIR_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
MAX_FILES = 200_000
MAX_EXPANDED_BYTES = 8 * 1024**3  # the whole unpacked bundle; a signed update still may not fill the volume
MAX_MEMBER_BYTES = 4 * 1024**3
MAX_RATIO = 200  # uncompressed : compressed, for any member over 1 MiB
FILE_TYPE_MASK = 0o170000  # the Unix file-type bits kept in a zip member's attributes


def _require_update_authority(owner_active: Callable[[], bool]) -> None:
    if not owner_active():
        raise UpdateError("update_authority_lost")


def parse_version(text: str) -> tuple[int, int, int]:
    """Parse a dotted version string into its three numeric parts, rejecting anything else."""
    match = _VERSION.match(text)
    if match is None:
        raise UpdateError("bad_version")
    return int(match[1]), int(match[2]), int(match[3])


SCHEMA_NAME = re.compile(r"[a-z_]{1,32}\Z")
MAX_SCHEMA = 10_000
MAX_SCHEMAS = 32


def _require_compatible(data: Mapping[str, int], understood: Mapping[str, int] | None) -> None:
    if understood is None:
        raise UpdateError("schema_unknown")
    if any(understood.get(store, -1) < version for store, version in data.items()):
        raise UpdateError("schema_newer_than_target")


@dataclass(frozen=True)
class Release:
    """A signed release: its version, the digest of its files and its size."""

    version: str
    sha256: str
    size: int
    schemas: tuple[tuple[str, int], ...] | None = None  # (store, schema version) this release understands; None when the manifest does not say


def _schemas(value: object) -> tuple[tuple[str, int], ...] | None:
    """The manifest's optional `schemas` map, checked: store names of lower-case letters, integer versions in range."""
    if value is None:
        return None
    if not isinstance(value, dict) or len(value) > MAX_SCHEMAS:
        raise UpdateError("bad_manifest")
    for name, version in value.items():
        if not isinstance(name, str) or SCHEMA_NAME.match(name) is None:
            raise UpdateError("bad_manifest")
        if not isinstance(version, int) or isinstance(version, bool) or not 0 <= version <= MAX_SCHEMA:
            raise UpdateError("bad_manifest")
    return tuple(sorted(value.items()))


def verify_release(manifest: bytes, signature: bytes, public_key: Ed25519PublicKey) -> Release:
    """Verify a release manifest with its signature and public key, and return the release it describes."""
    try:
        public_key.verify(signature, manifest)
    except InvalidSignature:
        raise UpdateError("bad_signature") from None
    try:
        doc = json.loads(manifest)
        if not isinstance(doc, dict) or not isinstance(doc.get("version"), str) or not isinstance(doc.get("sha256"), str) or type(doc.get("size")) is not int:
            raise UpdateError("bad_manifest")
        release = Release(doc["version"], doc["sha256"], doc["size"], _schemas(doc.get("schemas")))
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UpdateError("bad_manifest") from None
    parse_version(release.version)
    if not re.fullmatch(r"[0-9a-f]{64}", release.sha256) or not 0 < release.size <= MAX_ARTEFACT_BYTES:
        raise UpdateError("bad_manifest")
    return release


def _check_member(member: zipfile.ZipInfo, name: str, parts: tuple[str, ...]) -> None:
    """Refuse names that are not plain, bounded relative paths, and entries that are not files or directories."""
    if (
        member.orig_filename != name
        or "\\" in name
        or len(name.encode("utf-8")) > _MAX_PATH_BYTES
        or len(parts) > _MAX_PATH_LEVELS
        or any(not token or token in (".", "..") or len(token.encode("utf-8")) > _MAX_COMPONENT_BYTES for token in parts)
    ):
        raise UpdateError("unsafe_artefact")
    mode = (member.external_attr >> 16) & FILE_TYPE_MASK
    if mode not in (0, stat.S_IFREG, stat.S_IFDIR) or (mode == stat.S_IFDIR and not member.is_dir()):
        raise UpdateError("unsafe_artefact")


def _register_parts(
    member: zipfile.ZipInfo,
    parts: tuple[str, ...],
    prefixes: dict[tuple[str, ...], tuple[str, ...]],
    parents: set[tuple[str, ...]],
    actual_files: set[tuple[str, ...]],
    data_files: set[tuple[str, ...]],
) -> None:
    """Record every prefix of one member path, refusing paths that alias each other or a file used as a directory."""
    for i in range(1, len(parts) + 1):
        actual = parts[:i]
        key = tuple(unicodedata.normalize("NFC", token).casefold() for token in actual)
        if prefixes.setdefault(key, actual) != actual:
            raise UpdateError("unsafe_artefact")  # two paths that alias on a macOS volume
        if i < len(parts):
            parents.add(key)
        elif key in actual_files:
            raise UpdateError("unsafe_artefact")
        else:
            actual_files.add(key)
            if not member.is_dir():
                data_files.add(key)


def _archive_paths(members: list[zipfile.ZipInfo]) -> None:
    actual_files: set[tuple[str, ...]] = set()
    prefixes: dict[tuple[str, ...], tuple[str, ...]] = {}
    data_files: set[tuple[str, ...]] = set()
    parents: set[tuple[str, ...]] = set()
    for member in members:
        name = member.filename
        parts = tuple(name.removesuffix("/").split("/"))
        _check_member(member, name, parts)
        _register_parts(member, parts, prefixes, parents, actual_files, data_files)
    if data_files.intersection(parents):
        raise UpdateError("unsafe_artefact")


@contextmanager
def _checked_archive(artefact: bytes | BinaryIO) -> Iterator[tuple[zipfile.ZipFile, list[zipfile.ZipInfo]]]:
    try:
        with zipfile.ZipFile(io.BytesIO(artefact) if isinstance(artefact, bytes) else artefact) as archive:
            members = archive.infolist()
            if len(members) > MAX_FILES:
                raise UpdateError("bad_artefact")
            _archive_paths(members)
            _check_sizes(members)
            if any(member.flag_bits & 1 for member in members):
                raise UpdateError("bad_artefact")  # an encrypted archive cannot be inspected before install
            yield archive, members
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, UnicodeError, EOFError):
        raise UpdateError("bad_artefact") from None


def _safe_extract(artefact: bytes | BinaryIO, destination: Path) -> None:
    with _checked_archive(artefact) as (archive, members):
        _extract_checked(archive, members, destination.resolve())


def _extract_checked(archive: zipfile.ZipFile, members: list[zipfile.ZipInfo], root: Path) -> None:
    written = 0
    for member in members:  # member by member, counting the bytes actually written, so deceptive size metadata cannot get past the ceiling
        if member.is_dir():
            (root / member.filename).mkdir(parents=True, exist_ok=True)
            continue
        out = root / member.filename
        out.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, out.open("xb") as sink:
            while block := source.read(_CHUNK):
                written += len(block)
                if written > MAX_EXPANDED_BYTES:
                    raise UpdateError("unsafe_artefact")
                sink.write(block)
            mode = (member.external_attr >> 16) & 0o777
            if mode:
                os.fchmod(sink.fileno(), mode)
            sink.flush()
            os.fsync(sink.fileno())


def _check_sizes(members: list[zipfile.ZipInfo]) -> None:
    """Refuse before extracting: a negative or oversized declared size, an aggregate over the ceiling, or an extreme compression ratio (a ZIP bomb). A signature proves who published an update, not that it is safe to expand."""
    total = 0
    for member in members:
        if member.file_size < 0 or member.file_size > MAX_MEMBER_BYTES:
            raise UpdateError("unsafe_artefact")
        if member.compress_size and member.file_size / member.compress_size > MAX_RATIO and member.file_size > (1 << 20):
            raise UpdateError("unsafe_artefact")
        total += member.file_size
    if total > MAX_EXPANDED_BYTES:
        raise UpdateError("unsafe_artefact")


def _staged_file_digest(path: Path, info: os.stat_result) -> bytes:
    def identity(row: os.stat_result) -> tuple[int, ...]:
        return (row.st_dev, row.st_ino, row.st_size, row.st_mtime_ns, row.st_ctime_ns, row.st_mode)

    with os.fdopen(os.open(path, _FILE_FLAGS), "rb") as handle:
        if identity(os.fstat(handle.fileno())) != identity(info):
            raise UpdateError("unsafe_artefact")
        digest = hashlib.sha256()
        remaining = info.st_size
        while remaining:
            block = handle.read(min(_CHUNK, remaining))
            if not block:
                raise UpdateError("unsafe_artefact")
            remaining -= len(block)
            digest.update(block)
        if handle.read(1) or identity(os.fstat(handle.fileno())) != identity(info):
            raise UpdateError("unsafe_artefact")
        return digest.digest()


def _staged_tree(root: Path) -> str:
    """Verify the exact extracted paths, executable modes and bytes around the health check."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise UpdateError("unsafe_artefact")
    fingerprint = hashlib.sha256()
    members = size = 0
    for parent, directories, files in os.walk(root, followlinks=False):
        directories.sort()
        files.sort()
        for name in sorted((*directories, *files)):
            path = Path(parent) / name
            info = path.lstat()
            members += 1
            if members > MAX_FILES * _MAX_PATH_LEVELS or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise UpdateError("unsafe_artefact")
            key = path.relative_to(root).as_posix()
            fingerprint.update(json.dumps((key, info.st_mode, info.st_size if stat.S_ISREG(info.st_mode) else 0)).encode())
            if stat.S_ISREG(info.st_mode):
                size += info.st_size
                if size > MAX_EXPANDED_BYTES or info.st_size > MAX_MEMBER_BYTES:
                    raise UpdateError("unsafe_artefact")
                fingerprint.update(_staged_file_digest(path, info))
    return fingerprint.hexdigest()


class Installer:
    """`root/versions/<v>/`, `root/current` (a link to the running version) and `root/previous` (a link to the one before)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        if root.is_symlink() or (root / "versions").is_symlink() or (root / "releases").is_symlink():
            raise UpdateError("unsafe_artefact")
        (root / "versions").mkdir(parents=True, exist_ok=True)
        self._switch_journal = root / ".switch-in-progress.json"
        self._recover_switch()
        for leftover in (root / "versions").glob(".staging-*"):
            shutil.rmtree(leftover, ignore_errors=True)  # a crash left half an unpack: it was never `current`

    def _link(self, name: str) -> Path:
        return self.root / name

    def version_at(self, name: str) -> str | None:
        """Return the version a named link points to, or None when the link is missing or is not a link."""
        link = self._link(name)
        if not link.is_symlink():
            return None
        path = Path(os.readlink(link))
        if len(path.parts) != _VERSION_POINTER_PARTS or path.parts[0] != "versions" or _VERSION.fullmatch(path.parts[1]) is None:
            return None
        folder = self.root / path
        return path.parts[1] if folder.is_dir() and not folder.is_symlink() and not folder.parent.is_symlink() else None

    def current_version(self) -> str | None:
        """Return the version the current link points to."""
        return self.version_at("current")

    def _point(self, name: str, version: str) -> None:
        temporary = self.root / f".{name}.new"
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(Path("versions") / version)
        os.replace(temporary, self._link(name))  # one atomic rename: a reader sees the old target or the new one
        sync_directory(self.root)

    def precheck(self, release: Release, artefact: bytes) -> None:
        """Everything that refuses an install before anything is written: the artefact matches the signed manifest, the version is newer, and it is not already on disk."""
        if len(artefact) != release.size or hashlib.sha256(artefact).hexdigest() != release.sha256:
            raise UpdateError("artefact_does_not_match_manifest")
        self.check_version(release)

    def check_version(self, release: Release) -> bool:
        """Return whether a detached version folder exists and requires exact signed retry checks."""
        version = parse_version(release.version)
        installed = self.current_version()
        pointer = self._link("current")
        if installed is None and (pointer.exists() or pointer.is_symlink()):
            raise UpdateError("unsafe_artefact")
        if installed is not None and version <= parse_version(installed):
            raise UpdateError("not_newer")
        target = self.root / "versions" / release.version
        if target.is_symlink() or self.version_at("previous") == release.version:
            raise UpdateError("version_already_on_disk")
        if target.exists() and not target.is_dir():
            raise UpdateError("version_already_on_disk")
        return target.exists()

    def _matching_detached_release(self, release: Release, final: Path, tree: str) -> bool:
        """A hard stop may leave the exact published tree detached from both version links."""
        if not self.check_version(release):
            return False
        record_path = self.root / "releases" / f"{release.version}.json"
        expected = {"schemas": None if release.schemas is None else dict(release.schemas), "tree": tree}
        if (record_path.exists() or record_path.is_symlink()) and self._release_record(release.version) != expected:
            raise UpdateError("version_already_on_disk")
        try:
            if _staged_tree(final) != tree:
                raise UpdateError("version_already_on_disk")
        except OSError:
            raise UpdateError("version_already_on_disk") from None
        return True

    def _record_schemas(self, release: Release, tree: str) -> None:
        """Bind schema compatibility to the exact version tree that passed installation checks."""
        folder = self.root / "releases"
        folder.mkdir(exist_ok=True)
        record = folder / f"{release.version}.json"
        material = {"schemas": None if release.schemas is None else dict(release.schemas), "tree": tree}
        save_json_state(record, material, durable=True)
        sync_directory(self.root)  # persist the releases directory itself if it was created by this install

    def _release_record(self, version: str) -> dict[str, object] | None:
        try:
            path = self.root / "releases" / f"{version}.json"
            with os.fdopen(os.open(path, _FILE_FLAGS), "rb") as stream:
                raw = stream.read(_MAX_MANIFEST_BYTES + 1)
            doc = json.loads(raw) if len(raw) <= _MAX_MANIFEST_BYTES else None
        except (OSError, ValueError):
            return None
        return doc if isinstance(doc, dict) else None

    def schemas_of(self, version: str) -> dict[str, int] | None:
        """The recorded schemas of an installed version, or None when missing or damaged."""
        try:
            doc = self._release_record(version)
            checked = _schemas(None if doc is None else doc.get("schemas"))
        except UpdateError:
            return None
        return None if checked is None else dict(checked)

    def _check_rollback_tree(self, version: str) -> None:
        doc = self._release_record(version)
        tree = None if doc is None else doc.get("tree")
        if not isinstance(tree, str) or re.fullmatch(r"[a-f0-9]{64}", tree) is None:
            raise UpdateError("rollback_integrity_unknown")
        try:
            actual = _staged_tree(self.root / "versions" / version)
        except (OSError, UpdateError):
            raise UpdateError("rollback_content_changed") from None
        if actual != tree:
            raise UpdateError("rollback_content_changed")

    def install(self, release: Release, artefact: bytes, healthy: Callable[[Path], bool]) -> str:
        """Verify, unpack, check candidate health without activating it, then switch to the new version."""
        self.precheck(release, artefact)
        return self._install_verified(release, artefact, healthy)

    @staticmethod
    def _publish_candidate(staging: Path, final: Path) -> None:
        sync_directory_tree(staging)
        try:
            rename_directory(staging, final)
        except OSError as error:
            if error.errno in (errno.EEXIST, errno.ENOTEMPTY):
                raise UpdateError("version_already_on_disk") from None
            raise UpdateError("unsafe_artefact") from None
        sync_directory(final.parent)

    def _discard_unpublished(self, final: Path, release: Release, retained: bool) -> None:
        """Only this operation's unpublished candidate may be removed."""
        if not retained:
            shutil.rmtree(final, ignore_errors=True)
            self._remove_unused_schema(release.version)

    def _install_verified(
        self, release: Release, artefact: bytes | BinaryIO, healthy: Callable[[Path], bool], *, check_current_data: Callable[[], None] | None = None
    ) -> str:
        self.check_version(release)
        installed = self.current_version()
        final = self.root / "versions" / release.version
        staging = Path(tempfile.mkdtemp(prefix=f".staging-{release.version}-", dir=final.parent))
        retained = False
        try:
            _safe_extract(artefact, staging)
            exact_tree = _staged_tree(staging)
            retained = self._matching_detached_release(release, final, exact_tree)
            probe = final if retained else staging
            if not self._healthy(probe, healthy) or _staged_tree(probe) != exact_tree:
                raise UpdateError("unhealthy_rolled_back" if installed is not None else "unhealthy_first_install")
            if check_current_data is not None:
                check_current_data()  # backup, extraction and health checking may have outlasted the initial schema snapshot
            if self.current_version() != installed or retained != self._matching_detached_release(release, final, exact_tree):
                raise UpdateError("unsafe_artefact")
            if not retained:
                self._publish_candidate(staging, final)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        try:
            self._record_schemas(release, exact_tree)
            self._switch(release.version, installed, check=check_current_data)
        except (OSError, UpdateError) as error:
            if self.current_version() == release.version:
                raise UpdateError("update_outcome_unconfirmed") from None
            self._discard_unpublished(final, release, retained)
            if isinstance(error, UpdateError) and error.code in {"update_authority_lost", "schema_newer_than_target", "schema_unknown"}:
                raise
            raise UpdateError("unhealthy_rolled_back" if installed is not None else "unhealthy_first_install") from None
        return release.version

    def _remove_unused_schema(self, version: str) -> None:
        target = self.root / "releases" / f"{version}.json"
        try:
            target.unlink(missing_ok=True)
        except OSError:
            # A deleted or unactivated version never becomes a valid rollback target.
            return

    def _read_switch_journal(self) -> dict[str, str | None] | None:
        try:
            fd = os.open(self._switch_journal, _FILE_FLAGS)
        except FileNotFoundError:
            return None
        try:
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_MANIFEST_BYTES:
                    raise ValueError
                doc = json.loads(stream.read(_MAX_MANIFEST_BYTES + 1))
            if not isinstance(doc, dict) or set(doc) != {"target", "running", "earlier"} or doc["target"] is None:
                raise ValueError
            for version in doc.values():
                if version is not None and (not isinstance(version, str) or _VERSION.fullmatch(version) is None):
                    raise ValueError
            return doc
        except (ValueError, RecursionError):
            raise UpdateError("unsafe_artefact") from None

    def _check_pointer_safety(self, current: str | None, previous: str | None) -> None:
        """No unrecognized pointer is rewritten: a pointer to a missing version is unsafe."""
        for name, installed in (("current", current), ("previous", previous)):
            pointer = self._link(name)
            if installed is None and (pointer.exists() or pointer.is_symlink()):
                raise UpdateError("unsafe_artefact")

    def _intended_previous(self, current: str | None, target: str | None, running: str | None, earlier: str | None) -> str | None:
        intended_previous = running if current == target and running is not None else earlier
        if intended_previous is not None:
            folder = self.root / "versions" / intended_previous
            if not folder.is_dir() or folder.is_symlink():
                raise UpdateError("unsafe_artefact")
        return intended_previous

    def _recover_switch(self) -> None:
        journal = self._read_switch_journal()
        if journal is None:
            return
        target, running, earlier = (journal[key] for key in ("target", "running", "earlier"))
        current = self.current_version()
        previous = self.version_at("previous")
        # A journal never creates or deletes a version tree.
        self._check_pointer_safety(current, previous)
        if target == running or current not in (target, running) or previous not in (earlier, running):
            raise UpdateError("unsafe_artefact")
        intended_previous = self._intended_previous(current, target, running, earlier)
        if previous != intended_previous:
            if intended_previous is None:
                self._link("previous").unlink(missing_ok=True)
            else:
                self._point("previous", intended_previous)
        self._switch_journal.unlink()
        sync_directory(self.root)

    def _switch(self, target: str, running: str | None, *, check: Callable[[], None] | None = None) -> None:
        self._recover_switch()
        if self.current_version() != running:
            raise UpdateError("selected_version_changed")
        if check is not None:
            check()
        earlier = self.version_at("previous")
        prior_link = self._link("previous")
        if earlier is None and (prior_link.exists() or prior_link.is_symlink()):
            raise UpdateError("unsafe_artefact")
        save_json_state(self._switch_journal, {"target": target, "running": running, "earlier": earlier}, durable=True)
        try:
            if running is not None:
                self._point("previous", running)
            if check is not None:
                check()
            self._point("current", target)
        except (OSError, UpdateError):
            self._recover_switch()
            raise
        # The active link was committed. A restart can clear a retained recovery record.
        with suppress(OSError):
            self._switch_journal.unlink()
            sync_directory(self.root)

    @staticmethod
    def _healthy(staging: Path, check: Callable[[Path], bool]) -> bool:
        try:
            return bool(check(staging))
        except Exception:  # noqa: BLE001 - a raising health check also refuses activation
            return False

    def rollback(
        self,
        data_schemas: Mapping[str, int] | None = None,
        *,
        healthy: Callable[[Path], bool] | None = None,
        check_current: Callable[[str], None] | None = None,
    ) -> str:
        """Explicitly return to the previous version, if it is still on disk. Given the data's schemas, also refuse a target that does not understand them: a store whose schema is newer than the
        target's (`schema_newer_than_target`), or a target whose schemas were never recorded (`schema_unknown`). Nothing is switched when it refuses."""
        target = self.version_at("previous")
        if target is None:
            raise UpdateError("nothing_to_roll_back_to")
        running = self.current_version()
        if target == running:
            raise UpdateError("nothing_to_roll_back_to")
        active = self._link("current")
        if running is None and (active.exists() or active.is_symlink()):
            raise UpdateError("unsafe_artefact")
        if data_schemas is not None:
            _require_compatible(data_schemas, self.schemas_of(target))
        self._check_rollback_tree(target)
        if healthy is not None:
            if not self._healthy(self.root / "versions" / target, healthy):
                raise UpdateError("rollback_preflight_failed")
            # A changed target cannot be switched in after an assessment of different bytes.
            self._check_rollback_tree(target)
        if self.version_at("previous") != target or self.current_version() != running:
            raise UpdateError("selected_version_changed")

        def recheck() -> None:
            if check_current is not None:
                check_current(target)

        try:
            self._switch(target, running, check=recheck)  # so the rollback can itself be undone
        except OSError:
            if self.current_version() == target:
                raise UpdateError("update_outcome_unconfirmed") from None
            raise UpdateError("unsafe_artefact") from None
        return target


class UpdateOperations:
    """What the owner can do with updates from the app: see the installed version, install a signed release from a folder they chose, and go back to the previous version. The folder holds exactly
    `manifest.json`, `manifest.sig` and `artefact.zip`; nothing else in it is read, and nothing is fetched from the network here (the channel is a separate seam). The owner's data is never touched."""

    FILES = ("manifest.json", "manifest.sig", "artefact.zip")

    def __init__(  # noqa: PLR0913 - independent trust, backup, compatibility and platform preflight seams
        self,
        installer: Installer,
        public_key: Ed25519PublicKey,
        healthy: Callable[[Path], bool] = lambda _path: True,
        data_schemas: Callable[[], Mapping[str, int]] | None = None,
        backup: Callable[[], bool] | None = None,
        *,
        rollback_healthy: Callable[[Path], bool] | None = None,
        locate_healthy: Callable[[Path], bool] | None = None,
        version_matches: Callable[[Path, str], bool] | None = None,
        running_version: str | None = None,
    ) -> None:
        self._installer, self._key, self._healthy = installer, public_key, healthy
        self._rollback_healthy = rollback_healthy
        self._locate_healthy = locate_healthy if locate_healthy is not None else rollback_healthy
        self._version_matches = version_matches
        self._running_version = parse_version(running_version) if running_version is not None else None
        self._switch_lock = threading.Lock()  # one backup-and-switch operation at a time
        self.data_schemas = (
            data_schemas  # the data's store schemas (the Core attaches `app.current_schemas`); None: no rollback, since the data cannot be checked
        )
        self.backup = backup  # takes AND verifies a backup of the owner's data; True only when both succeeded. Attached by the Core when it has scheduled backups; None: nothing is installed

    def status(self) -> dict[str, object]:
        """Return the status of the updater: the current and previous versions and its state."""
        installed, previous = self._installer.current_version(), self._installer.version_at("previous")
        return {"installed": installed, "can_roll_back": previous is not None and installed != previous}

    @staticmethod
    @contextmanager
    def _open_checked(folder: int, name: str, size_limit: int) -> Iterator[tuple[BinaryIO, int]]:
        try:
            fd = os.open(name, _FILE_FLAGS, dir_fd=folder)
        except OSError:
            raise UpdateError("bad_release_folder") from None
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= size_limit:
                raise UpdateError("bad_release_folder")
            yield stream, before.st_size
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise UpdateError("bad_release_folder")

    @staticmethod
    def _header(folder: int, name: str, maximum: int) -> bytes:
        with UpdateOperations._open_checked(folder, name, maximum) as (stream, size):
            found = stream.read(size + 1)
            if len(found) != size:
                raise UpdateError("bad_release_folder")
            return found

    @staticmethod
    def _snapshot_artefact(folder: int, release: Release, target: BinaryIO) -> None:
        digest = hashlib.sha256()
        with UpdateOperations._open_checked(folder, "artefact.zip", MAX_ARTEFACT_BYTES) as (stream, size):
            if size != release.size:
                raise UpdateError("artefact_does_not_match_manifest")
            remaining = size
            while remaining:
                block = stream.read(min(remaining, _CHUNK))
                if not block:
                    raise UpdateError("artefact_does_not_match_manifest")
                target.write(block)
                digest.update(block)
                remaining -= len(block)
            if stream.read(1) or digest.hexdigest() != release.sha256:
                raise UpdateError("artefact_does_not_match_manifest")
        target.seek(0)

    def install_from(self, folder: Path, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, object]:
        """Install a release from the folder, if the owner is still active, and return the result."""
        with self._switch_lock:
            _require_update_authority(owner_active)
            return self._install_checked(folder, owner_active)

    def _matches_version(self, folder: Path, version: str) -> bool:
        return self._version_matches is None or self._version_matches(folder, version)

    def _install_checked(self, folder: Path, owner_active: Callable[[], bool]) -> dict[str, object]:
        try:
            fd = os.open(folder, _DIR_FLAGS)
        except OSError:
            raise UpdateError("bad_release_folder") from None
        try:
            manifest = self._header(fd, "manifest.json", _MAX_MANIFEST_BYTES)
            signature = self._header(fd, "manifest.sig", _SIGNATURE_BYTES)
            release = verify_release(manifest, signature, self._key)
            if self._running_version is not None and parse_version(release.version) <= self._running_version:
                raise UpdateError("not_newer")
            self._installer.check_version(release)
            data_schemas = self.data_schemas
            if data_schemas is None:
                raise UpdateError("schema_unknown")
            supported = None if release.schemas is None else dict(release.schemas)
            _require_compatible(data_schemas(), supported)
            if self.backup is None:
                raise UpdateError("backup_not_set_up")
            with tempfile.TemporaryFile(dir=self._installer.root) as checked:
                self._snapshot_artefact(fd, release, checked)
                with _checked_archive(checked):
                    pass  # reject unsafe structure and expansion before taking any backup
                _require_update_authority(owner_active)
                if not self.backup():
                    raise UpdateError("backup_failed")

                def recheck() -> None:
                    _require_update_authority(owner_active)
                    _require_compatible(data_schemas(), supported)

                def healthy(candidate: Path) -> bool:
                    return self._matches_version(candidate, release.version) and self._healthy(candidate)

                recheck()
                version = self._installer._install_verified(release, checked, healthy, check_current_data=recheck)  # same verified private snapshot
            return {"installed": version, "restart_needed": True}
        finally:
            os.close(fd)

    def verify_selected_app(self, version: str) -> dict[str, object]:
        """Recheck the reviewed current release in place, without changing pointers or starting it."""
        with self._switch_lock:
            if self._installer.current_version() != version:
                raise UpdateError("selected_version_changed")
            if self.data_schemas is None:
                raise UpdateError("schema_unknown")
            _require_compatible(self.data_schemas(), self._installer.schemas_of(version))
            self._installer._check_rollback_tree(version)
            folder = self._installer.root / "versions" / version
            if not self._matches_version(folder, version) or self._locate_healthy is None or not self._installer._healthy(folder, self._locate_healthy):
                raise UpdateError("selected_app_unverified")
            self._installer._check_rollback_tree(version)
            _require_compatible(self.data_schemas(), self._installer.schemas_of(version))
            if self._installer.current_version() != version:
                raise UpdateError("selected_version_changed")
            return {"installed": version, "restart_needed": True}

    def rollback(self, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, object]:
        """Roll back to the previous version, if the owner is still active, and return the result."""
        with self._switch_lock:
            _require_update_authority(owner_active)
            data_schemas = self.data_schemas
            if data_schemas is None:
                raise UpdateError("schema_unknown")  # fail closed: no rollback without checking data against the target
            with_rollback = self._rollback_healthy

            def check_current(target: str) -> None:
                _require_update_authority(owner_active)
                _require_compatible(data_schemas(), self._installer.schemas_of(target))

            def healthy(candidate: Path) -> bool:
                return self._matches_version(candidate, candidate.name) and (with_rollback is None or with_rollback(candidate))

            return {"installed": self._installer.rollback(data_schemas(), healthy=healthy, check_current=check_current), "restart_needed": True}
