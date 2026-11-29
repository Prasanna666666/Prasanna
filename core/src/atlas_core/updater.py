"""Authenticated update, atomic install and rollback of the app bundle (Stage 7). The owner's DATA is never touched by any of this.

* **Signed.** A release is a manifest (version, size, SHA-256 of the artefact) signed with an Ed25519 key whose PUBLIC half is installed with the app. An unsigned, wrongly signed or altered manifest, or an
  artefact that does not match its hash, is refused before anything is unpacked.
* **Never backwards by accident.** An update must be strictly newer than what is installed. Going back is a separate, explicit `rollback`, and only to a version that is still on disk.
* **Atomic.** The new version is unpacked into its own folder (no absolute paths, no `..`, no links), then a single `current` link is switched. A crash at any point leaves either the old version or the new one
  as `current`, never a mix. The previous version stays on disk, and a failed health check after the switch rolls back by itself.
* **Data compatibility.** The Core's stores are additive and versioned and refuse a newer schema than they understand. A signed release names the schema version of each store it understands (`schemas`);
  that record is kept beside the installed version, and an explicit rollback is refused (`schema_newer_than_target`) when the data's schema of any store is newer than the target understands, or
  (`schema_unknown`) when the target's schemas were never recorded. This module does not open, move or migrate the data folder: the data's schemas are given to it.
* **Backup before update.** `UpdateOperations` takes and verifies a backup of the owner's data before installing (the `backup` seam); without one, or if it fails, nothing is installed.

The update CHANNEL (where the manifest and artefact are fetched from, and the one-click UI) is a separate seam: this module is given bytes.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .errors import UpdateError

_VERSION = re.compile(r"(\d{1,4})\.(\d{1,4})\.(\d{1,6})\Z")
MAX_ARTEFACT_BYTES = 2 * 1024**3
MAX_FILES = 200_000
MAX_EXPANDED_BYTES = 8 * 1024**3  # the whole unpacked bundle; a signed update still may not fill the volume
MAX_MEMBER_BYTES = 4 * 1024**3
MAX_RATIO = 200  # uncompressed : compressed, for any member over 1 MiB
FILE_TYPE_MASK, SYMLINK_TYPE = 0o170000, 0o120000  # the Unix file-type bits kept in a zip member's attributes


def parse_version(text: str) -> tuple[int, int, int]:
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
    try:
        public_key.verify(signature, manifest)
    except InvalidSignature:
        raise UpdateError("bad_signature") from None
    try:
        doc = json.loads(manifest)
        release = Release(str(doc["version"]), str(doc["sha256"]), int(doc["size"]), _schemas(doc.get("schemas")))
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UpdateError("bad_manifest") from None
    parse_version(release.version)
    if not re.fullmatch(r"[0-9a-f]{64}", release.sha256) or not 0 < release.size <= MAX_ARTEFACT_BYTES:
        raise UpdateError("bad_manifest")
    return release


def _safe_extract(artefact: bytes, destination: Path) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(artefact))
    except zipfile.BadZipFile:
        raise UpdateError("bad_artefact") from None
    members = archive.infolist()
    if len(members) > MAX_FILES:
        raise UpdateError("bad_artefact")
    root = destination.resolve()
    for member in members:
        target = (root / member.filename).resolve()
        mode = member.external_attr >> 16
        if not target.is_relative_to(root) or member.filename.startswith("/") or (mode & FILE_TYPE_MASK) == SYMLINK_TYPE:
            raise UpdateError("unsafe_artefact")  # an absolute path, a `..`, or a symbolic link
    _check_sizes(members)
    written = 0
    for member in members:  # member by member, counting the bytes actually written, so deceptive size metadata cannot get past the ceiling
        if member.is_dir():
            (root / member.filename).mkdir(parents=True, exist_ok=True)
            continue
        out = root / member.filename
        out.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, out.open("wb") as sink:
            while block := source.read(1 << 20):
                written += len(block)
                if written > MAX_EXPANDED_BYTES:
                    raise UpdateError("unsafe_artefact")
                sink.write(block)
        mode = (member.external_attr >> 16) & 0o777
        if mode:
            out.chmod(mode)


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


class Installer:
    """`root/versions/<v>/`, `root/current` (a link to the running version) and `root/previous` (a link to the one before)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "versions").mkdir(parents=True, exist_ok=True)
        for leftover in (root / "versions").glob(".staging-*"):
            shutil.rmtree(leftover, ignore_errors=True)  # a crash left half an unpack: it was never `current`

    def _link(self, name: str) -> Path:
        return self.root / name

    def current_version(self) -> str | None:
        link = self._link("current")
        return os.path.basename(os.readlink(link)) if link.is_symlink() else None

    def _point(self, name: str, version: str) -> None:
        temporary = self.root / f".{name}.new"
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(Path("versions") / version)
        os.replace(temporary, self._link(name))  # one atomic rename: a reader sees the old target or the new one

    def precheck(self, release: Release, artefact: bytes) -> None:
        """Everything that refuses an install before anything is written: the artefact matches the signed manifest, the version is newer, and it is not already on disk."""
        if len(artefact) != release.size or hashlib.sha256(artefact).hexdigest() != release.sha256:
            raise UpdateError("artefact_does_not_match_manifest")
        installed = self.current_version()
        if installed is not None and parse_version(release.version) <= parse_version(installed):
            raise UpdateError("not_newer")  # never backwards by accident
        if (self.root / "versions" / release.version).exists():
            raise UpdateError("version_already_on_disk")

    def _record_schemas(self, release: Release) -> None:
        """Keep the schemas a release understands beside its version (outside the unpacked bundle), so a later rollback can check the data against them."""
        folder = self.root / "releases"
        folder.mkdir(exist_ok=True)
        record = folder / f"{release.version}.json"
        record.unlink(missing_ok=True)  # a stale record of an earlier install of the same version never stands for this one
        if release.schemas is None:
            return
        temporary = folder / f".{release.version}.json.new"
        temporary.write_text(json.dumps({"schemas": dict(release.schemas)}, sort_keys=True), encoding="utf-8")
        os.replace(temporary, record)

    def schemas_of(self, version: str) -> dict[str, int] | None:
        """The recorded schemas of an installed version, or None when they were never recorded (or the record is damaged)."""
        try:
            doc = json.loads((self.root / "releases" / f"{version}.json").read_text(encoding="utf-8"))
            checked = _schemas(doc["schemas"])
        except (OSError, ValueError, KeyError, TypeError, UpdateError):
            return None
        return None if checked is None else dict(checked)

    def install(self, release: Release, artefact: bytes, healthy: Callable[[Path], bool]) -> str:
        """Verify, unpack, switch, check health, and roll back by itself if the new version is not healthy. Returns the version that is current afterwards."""
        self.precheck(release, artefact)
        installed = self.current_version()
        final = self.root / "versions" / release.version
        staging = self.root / "versions" / f".staging-{release.version}"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        try:
            _safe_extract(artefact, staging)
            os.rename(staging, final)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        self._record_schemas(release)
        if installed is not None:
            self._point("previous", installed)
        self._point("current", release.version)
        try:
            ok = bool(healthy(final))
        except Exception:  # noqa: BLE001 - a health check that raises is a failed health check, never a reason to stay on the new version
            ok = False
        if ok:
            return release.version
        if installed is not None:
            self._point("current", installed)  # the new version failed its health check: back to the one that worked
            raise UpdateError("unhealthy_rolled_back")
        self._link("current").unlink(missing_ok=True)  # first install: nothing healthy to return to, so nothing is current
        shutil.rmtree(final, ignore_errors=True)  # and the unhealthy version is not left looking installed
        raise UpdateError("unhealthy_first_install")

    def rollback(self, data_schemas: Mapping[str, int] | None = None) -> str:
        """Explicitly return to the previous version, if it is still on disk. Given the data's schemas, also refuse a target that does not understand them: a store whose schema is newer than the
        target's (`schema_newer_than_target`), or a target whose schemas were never recorded (`schema_unknown`). Nothing is switched when it refuses."""
        link = self._link("previous")
        if not link.is_symlink() or not (self.root / "versions" / os.path.basename(os.readlink(link))).is_dir():
            raise UpdateError("nothing_to_roll_back_to")
        target, running = os.path.basename(os.readlink(link)), self.current_version()
        if data_schemas is not None:
            _require_compatible(data_schemas, self.schemas_of(target))
        self._point("current", target)
        if running is not None:
            self._point("previous", running)  # so the rollback can itself be undone
        return target


class UpdateOperations:
    """What the owner can do with updates from the app: see the installed version, install a signed release from a folder they chose, and go back to the previous version. The folder holds exactly
    `manifest.json`, `manifest.sig` and `artefact.zip`; nothing else in it is read, and nothing is fetched from the network here (the channel is a separate seam). The owner's data is never touched."""

    FILES = ("manifest.json", "manifest.sig", "artefact.zip")

    def __init__(
        self,
        installer: Installer,
        public_key: Ed25519PublicKey,
        healthy: Callable[[Path], bool] = lambda _path: True,
        data_schemas: Callable[[], Mapping[str, int]] | None = None,
        backup: Callable[[], bool] | None = None,
    ) -> None:
        self._installer, self._key, self._healthy = installer, public_key, healthy
        self.data_schemas = (
            data_schemas  # the data's store schemas (the Core attaches `app.current_schemas`); None: no rollback, since the data cannot be checked
        )
        self.backup = backup  # takes AND verifies a backup of the owner's data; True only when both succeeded. Attached by the Core when it has scheduled backups; None: nothing is installed

    def status(self) -> dict[str, object]:
        previous = self._installer._link("previous")
        has_previous = previous.is_symlink() and (self._installer.root / "versions" / os.path.basename(os.readlink(previous))).is_dir()
        return {"installed": self._installer.current_version(), "can_roll_back": has_previous}

    def _read(self, folder: Path, name: str) -> bytes:
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_ARTEFACT_BYTES:
            raise UpdateError("bad_release_folder")
        return path.read_bytes()

    def install_from(self, folder: Path) -> dict[str, object]:
        manifest, signature, artefact = (self._read(folder, name) for name in self.FILES)
        release = verify_release(manifest, signature, self._key)
        self._installer.precheck(release, artefact)  # a release that would be refused anyway costs no backup
        if self.data_schemas is None:
            raise UpdateError("schema_unknown")
        _require_compatible(self.data_schemas(), None if release.schemas is None else dict(release.schemas))
        if self.backup is None:
            raise UpdateError("backup_not_set_up")  # the pre-update backup policy: no verified backup, no install
        if not self.backup():
            raise UpdateError("backup_failed")
        version = self._installer.install(release, artefact, self._healthy)
        return {"installed": version, "restart_needed": True}

    def rollback(self) -> dict[str, object]:
        if self.data_schemas is None:
            raise UpdateError("schema_unknown")  # fail closed: a rollback is never made without checking the data against the target
        return {"installed": self._installer.rollback(self.data_schemas()), "restart_needed": True}
