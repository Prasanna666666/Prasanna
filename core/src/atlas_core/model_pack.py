"""Install a selected, signed model pack into a fresh local model store without touching its source."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .models import _CHUNK, _DIR_FLAGS, _FILE_FLAGS, EVERYDAY_ROLES, FileDigest, Manifest, ManifestEntry, ModelRejected, ModelStore, _open_confined, _walk
from .state_file import rename_directory

MAX_MANIFEST_BYTES = 4 * 1024 * 1024
SIGNATURE_BYTES = 64
PUBLIC_KEY_BYTES = 32
INSTALL_HEADROOM = 128 * 1024 * 1024
RECOVERY_MODEL_DIRECTORY = "models.recovery"
MAX_RELEASE_LICENCE_BYTES = 256 * 1024
RELEASE_LICENCE_FILENAMES = frozenset({"license.txt", "licence.txt", "copying.txt"})


def _release_licence(entry: ManifestEntry) -> FileDigest:
    candidates = [asset for asset in entry.files if asset.path.casefold() in RELEASE_LICENCE_FILENAMES]
    if len(candidates) != 1 or candidates[0].sha256 != entry.licence_sha256 or not 1 <= candidates[0].size <= MAX_RELEASE_LICENCE_BYTES:
        raise ModelRejected("release_licence_unverified")
    return candidates[0]


def _verify_release_licence(model: int, asset: FileDigest) -> None:
    _verify_pack_asset(model, asset, verify_digest=True)
    content = _header(model, asset.path, MAX_RELEASE_LICENCE_BYTES)
    if len(content) != asset.size or hashlib.sha256(content).hexdigest() != asset.sha256:
        raise ModelRejected("digest_mismatch")
    try:
        if not content.decode("utf-8").strip() or b"\0" in content:
            raise ModelRejected("release_licence_unverified")
    except UnicodeError:
        raise ModelRejected("release_licence_unverified") from None


def _pack_file_stamp(entry: os.stat_result) -> tuple[int, ...]:
    return entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns


def _bounded_asset_hash(fd: int, size: int) -> str:
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        block = os.read(fd, min(_CHUNK, remaining))
        if not block:
            raise ModelRejected("digest_mismatch")
        digest.update(block)
        remaining -= len(block)
    if os.read(fd, 1):
        raise ModelRejected("digest_mismatch")
    return digest.hexdigest()


def _verify_pack_asset(model: int, asset: FileDigest, *, verify_digest: bool) -> None:
    with os.fdopen(_open_confined(model, asset.path), "rb") as stream:
        fd = stream.fileno()
        before = os.fstat(fd)
        if before.st_size != asset.size or (verify_digest and _bounded_asset_hash(fd, asset.size) != asset.sha256):
            raise ModelRejected("digest_mismatch")
        named = _open_confined(model, asset.path)
        try:
            if _pack_file_stamp(before) != _pack_file_stamp(os.fstat(fd)) or _pack_file_stamp(before) != _pack_file_stamp(os.fstat(named)):
                raise ModelRejected("digest_mismatch")
        finally:
            os.close(named)


def _header(source: int, name: str, limit: int) -> bytes:
    try:
        fd = _open_confined(source, name)
    except ModelRejected:
        raise ModelRejected("bad_model_pack") from None
    with os.fdopen(fd, "rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ModelRejected("bad_model_pack")
    return content


def _copy_sized(source: int, item: FileDigest, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with os.fdopen(_open_confined(source, item.path), "rb") as src:
        if os.fstat(src.fileno()).st_size != item.size:
            raise ModelRejected("digest_mismatch")
        remaining = item.size
        with target.open("xb") as dst:
            while remaining and (block := src.read(min(_CHUNK, remaining))):
                dst.write(block)
                remaining -= len(block)
            if remaining or src.read(1):
                raise ModelRejected("digest_mismatch")
            dst.flush()
            os.fsync(dst.fileno())


def _pack_header(source: int, public_key: Path, expected: str | None = None) -> tuple[bytes, bytes, Manifest]:
    try:
        with os.fdopen(os.open(public_key, _FILE_FLAGS), "rb") as pinned:
            st = os.fstat(pinned.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise ModelRejected("bad_model_pack")
            raw_key = pinned.read(PUBLIC_KEY_BYTES + 1)
            if _pack_file_stamp(st) != _pack_file_stamp(public_key.lstat()) or len(raw_key) != PUBLIC_KEY_BYTES:
                raise ModelRejected("bad_model_pack")
    except OSError:
        raise ModelRejected("bad_model_pack") from None
    key = Ed25519PublicKey.from_public_bytes(raw_key)
    document = _header(source, "manifest.json", MAX_MANIFEST_BYTES)
    signature = _header(source, "manifest.sig", SIGNATURE_BYTES)
    if expected is not None and hashlib.sha256(raw_key + signature + document).hexdigest() != expected:
        raise ModelRejected("reviewed_pack_changed")
    manifest = Manifest.from_signed(document, signature, key)
    entries = manifest.entries()
    if not entries or any(entry.runtime != "mlx" for entry in entries):
        raise ModelRejected("bad_model_pack")
    if not any(entry.role in EVERYDAY_ROLES for entry in entries):
        raise ModelRejected("no_everyday_model")
    return document, signature, manifest


def _require_space(manifest: Manifest, destination: Path) -> None:
    needed = sum(item.size for entry in manifest.entries() for item in entry.files)
    if shutil.disk_usage(destination).free < needed + INSTALL_HEADROOM:
        raise ModelRejected("insufficient_space")


def _write_pack_header(target: Path, document: bytes, signature: bytes) -> None:
    for name, contents in (("manifest.json", document), ("manifest.sig", signature)):
        with (target / name).open("xb") as file:
            file.write(contents)
            file.flush()
            os.fsync(file.fileno())


def _sync_stage_tree(stage: Path) -> None:
    def fail(error: OSError) -> None:
        raise error

    for folder, _, _ in os.walk(stage, topdown=False, onerror=fail, followlinks=False):
        _sync_model_parent(Path(folder))


def _store_identity(path: Path) -> tuple[int, int] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino


def _remove_owned_empty_placeholder(path: Path, expected: tuple[int, int] | None) -> None:
    if expected is None:
        return
    if _store_identity(path) != expected:
        raise ModelRejected("model_store_not_empty")
    try:
        path.rmdir()  # only the known empty directory; never remove a populated store
    except OSError:
        raise ModelRejected("model_store_not_empty") from None


def _require_fresh_store(target: Path) -> None:
    if target.is_symlink() or (target.exists() and (not target.is_dir() or any(target.iterdir()))):
        raise ModelRejected("model_store_not_empty")


def preflight_model_pack(
    source: Path,
    public_key: Path,
    *,
    verify_digests: bool = False,
    destination: Path | None = None,
    replacement: bool = False,
    expected: str | None = None,
    release: bool = False,
) -> int:
    """Check the signed pack without touching the model store; release checks also hash every asset."""
    try:
        folder = os.open(source, _DIR_FLAGS)
    except OSError:
        raise ModelRejected("bad_model_pack") from None
    try:
        _, _, manifest = _pack_header(folder, public_key, expected)
        if destination is not None:
            _require_model_destination(destination, replacement)
            _require_space(manifest, destination)
        for entry in manifest.entries():
            try:
                model = _walk(folder, (entry.model_id,))
            except OSError:
                raise ModelRejected("bad_model_pack") from None
            try:
                licence = _release_licence(entry) if release else None
                if licence is not None:
                    _verify_release_licence(model, licence)
                for item in entry.files:
                    if item == licence:
                        continue
                    _verify_pack_asset(model, item, verify_digest=verify_digests or release)
            finally:
                os.close(model)
        return len(manifest.entries())
    finally:
        os.close(folder)


def stage_release_model_pack(source: Path, target: Path, public_key: Path) -> int:
    """Copy only signed manifest assets and atomically publish a verified, keychain-free bundle resource."""
    if target.exists() or target.is_symlink():
        raise ModelRejected("release_pack_already_exists")
    try:
        folder = os.open(source, _DIR_FLAGS)
    except OSError:
        raise ModelRejected("bad_model_pack") from None
    try:
        document, signature, manifest = _pack_header(folder, public_key)
        for entry in manifest.entries():
            _release_licence(entry)
        _require_space(manifest, target.parent)
        with TemporaryDirectory(dir=target.parent, prefix=".release-pack-") as work:
            stage = Path(work) / "pack"
            stage.mkdir()
            _write_pack_header(stage, document, signature)
            for entry in manifest.entries():
                model = _walk(folder, (entry.model_id,))
                try:
                    for item in entry.files:
                        _copy_sized(model, item, stage / entry.model_id / item.path)
                finally:
                    os.close(model)
            count = preflight_model_pack(stage, public_key, release=True)
            _sync_stage_tree(stage)
            _publish_new_directory(stage, target, exists="release_pack_already_exists", failure="release_pack_publish_unavailable")
            _sync_model_parent(target.parent)
            return count
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise ModelRejected("insufficient_space") from None
        raise
    finally:
        os.close(folder)


def _stage(source: int, target: Path, public_key: Path, record_key: bytes, expected: str | None = None) -> int:
    document, signature, manifest = _pack_header(source, public_key, expected)
    entries = manifest.entries()
    _require_space(manifest, target)
    _write_pack_header(target, document, signature)
    store = ModelStore(target, manifest, record_key)
    for entry in entries:
        try:
            model = _walk(source, (entry.model_id,))
        except OSError:
            raise ModelRejected("bad_model_pack") from None
        try:
            root = target / entry.model_id
            root.mkdir(mode=0o700)
            for item in entry.files:
                _copy_sized(model, item, root / item.path)
            store.import_model(entry.model_id)
        finally:
            os.close(model)
    return len(entries)


def _publish_verified_replacement(stage: Path, data_dir: Path, target: Path, original: tuple[int, int] | None) -> None:
    other = data_dir / RECOVERY_MODEL_DIRECTORY
    _require_model_destination(data_dir, True)
    if _store_identity(target) != original:
        raise ModelRejected("model_generation_changed")
    _publish_new_directory(stage, other, exists="model_alternate_exists", failure="model_swap_unavailable")
    _sync_model_parent(data_dir)
    if _store_identity(target) != original:
        raise ModelRejected("model_generation_changed")
    _exchange_model_dirs(target, other)
    _sync_model_parent(data_dir)


def install_fresh_model_pack(
    source: Path,
    data_dir: Path,
    public_key: Path,
    record_key: bytes,
    *,
    verify_staged: Callable[[Path], None] | None = None,
    replacement: bool = False,
    expected: str | None = None,
) -> int:
    """Caller owns the Core folder lock. Publish a complete store, or leave the previous state unchanged."""
    target = data_dir / "models"
    _require_model_destination(data_dir, replacement)
    original = _store_identity(target)
    if replacement and verify_staged is None:
        raise ModelRejected("offline_inference_unavailable")
    try:
        folder = os.open(source, _DIR_FLAGS)
    except OSError:
        raise ModelRejected("bad_model_pack") from None
    try:
        with TemporaryDirectory(dir=data_dir, prefix=".model-import-") as work:
            stage = Path(work) / "models"
            stage.mkdir(mode=0o700)
            count = _stage(folder, stage, public_key, record_key, expected)
            if verify_staged is not None:
                verify_staged(stage)  # verify this exact private staged generation, not the input directory again
            _sync_stage_tree(stage)
            # Same filesystem. A concurrent nonempty target is never replaced.
            if replacement:
                _publish_verified_replacement(stage, data_dir, target, original)
            else:
                _remove_owned_empty_placeholder(target, original)
                _publish_new_directory(stage, target, exists="model_store_not_empty", failure="could_not_complete")
                _sync_model_parent(data_dir)
            return count
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise ModelRejected("insufficient_space") from None
        raise
    finally:
        os.close(folder)


def _require_model_destination(data_dir: Path, replacement: bool) -> None:
    target = data_dir / "models"
    other = data_dir / RECOVERY_MODEL_DIRECTORY
    if not replacement:
        _require_fresh_store(target)
        return
    if target.is_symlink() or not target.is_dir() or not any(target.iterdir()):
        raise ModelRejected("no_current_model")
    if other.exists() or other.is_symlink():
        raise ModelRejected("model_alternate_exists")


def _sync_model_parent(path: Path) -> None:
    fd = os.open(path, _DIR_FLAGS)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish_new_directory(staged: Path, target: Path, *, exists: str, failure: str) -> None:
    """An empty destination created during verification must not be overwritten either."""
    try:
        rename_directory(staged, target)
    except OSError as error:
        if error.errno in (errno.EEXIST, errno.ENOTEMPTY):
            raise ModelRejected(exists) from None
        raise ModelRejected(failure) from None


def _exchange_model_dirs(active: Path, other: Path) -> None:
    """Use a filesystem-level exchange, never a two-rename fallback with a missing current directory."""
    try:
        rename_directory(active, other, exchange=True)
    except OSError:
        raise ModelRejected("model_swap_unavailable") from None


def swap_to_verified_alternate(data_dir: Path, public_key: Path, record_key: bytes, verify_staged: Callable[[Path], None]) -> int:
    """Verify a signed inactive generation, exchange it with the active one, and retain both."""
    active, other = data_dir / "models", data_dir / RECOVERY_MODEL_DIRECTORY
    if any(folder.is_symlink() or not folder.is_dir() for folder in (active, other)):
        raise ModelRejected("no_alternate_model")
    identities = _store_identity(active), _store_identity(other)
    try:
        source = os.open(other, _DIR_FLAGS)
    except OSError:
        raise ModelRejected("no_alternate_model") from None
    try:
        with TemporaryDirectory(dir=data_dir, prefix=".model-recovery-check-") as work:
            staged = Path(work) / "models"
            staged.mkdir(mode=0o700)
            count = _stage(source, staged, public_key, record_key)
            verify_staged(staged)
            # The signed generation checked above must still be the alternative we're swapping in.
            _verify_same_generation(staged, other, public_key, record_key)
        if (_store_identity(active), _store_identity(other)) != identities:
            raise ModelRejected("model_generation_changed")
        _exchange_model_dirs(active, other)
        _sync_model_parent(data_dir)
        return count
    finally:
        os.close(source)


def _verify_same_generation(staged: Path, original: Path, key: Path, record_key: bytes) -> None:
    current = Manifest.from_files(original, key)
    checked = Manifest.from_files(staged, key)
    if current.entries() != checked.entries():
        raise ModelRejected("model_generation_changed")
    original_store = ModelStore(original, current, record_key)
    for entry in current.entries():
        original_store.verify_for_load(entry.model_id)
