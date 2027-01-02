"""Atomic filesystem operations for private application state."""

import ctypes
import errno
import json
import os
import secrets
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


def save_json_state(path: Path, state: Mapping[str, Any], *, durable: bool = True) -> None:
    """Synchronize a private snapshot before replacing the previous one. Durable by default: the directory entry is synced after the replace, so the new name survives a crash (R4). A caller passes durable=False only for state that can be rebuilt."""
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(dict(state), handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
        if durable:
            sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def sync_directory(path: Path) -> None:
    """Flush a directory to disk so that renames inside it are durable, refusing symbolic links."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_directory_tree(path: Path) -> None:
    """Flush every directory under a path to disk, bottom up, so that the whole tree is durable."""

    def fail(error: OSError) -> None:
        raise error

    for folder, _, _ in os.walk(path, topdown=False, onerror=fail, followlinks=False):
        sync_directory(Path(folder))


def rename_directory(source: Path, target: Path, *, exchange: bool = False) -> None:
    """Atomic exchange or exclusive publish. Unsupported hosts/filesystems do not get a weaker fallback."""
    try:
        library = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "darwin":
            rename = library.renamex_np
            rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            result = rename(os.fsencode(source), os.fsencode(target), 2 if exchange else 4)
        elif sys.platform == "linux":
            rename = library.renameat2
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            result = rename(-100, os.fsencode(source), -100, os.fsencode(target), 2 if exchange else 1)
        else:
            raise OSError(errno.ENOSYS, "atomic rename unavailable")
    except AttributeError:
        raise OSError(errno.ENOSYS, "atomic rename unavailable") from None
    if result:
        error = ctypes.get_errno() or errno.EIO
        raise OSError(error, "atomic rename refused")


def publish_directory_at(parent: int, staging: str, final: str) -> None:
    """Atomically publish a new child in a pinned directory, without replacing anything."""
    for name in (staging, final):
        if not name or name in {".", ".."} or "/" in name or "\0" in name:
            raise OSError(errno.EINVAL, "invalid directory leaf")
    try:
        library = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "darwin":
            rename = library.renameatx_np
            flags = 4  # RENAME_EXCL
        elif sys.platform == "linux":
            rename = library.renameat2
            flags = 1  # RENAME_NOREPLACE
        else:
            raise OSError(errno.ENOSYS, "atomic rename unavailable")
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(parent, os.fsencode(staging), parent, os.fsencode(final), flags):
            raise OSError(ctypes.get_errno() or errno.EIO, "atomic publish refused")
    except AttributeError:
        raise OSError(errno.ENOSYS, "atomic rename unavailable") from None


def _file_identity_at(parent: int, name: str) -> tuple[int, int]:
    entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
    return entry.st_dev, entry.st_ino


@contextmanager
def private_staging_directory(parent: int) -> Iterator[tuple[str, int, dict[str, tuple[int, int]]]]:
    """Only clean up recorded inodes created inside this pinned private staging directory."""
    stage = ".atlas-recovery-" + secrets.token_hex(16)
    os.mkdir(stage, mode=0o700, dir_fd=parent)
    identity = _file_identity_at(parent, stage)
    staged = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    own_files: dict[str, tuple[int, int]] = {}
    try:
        info = os.fstat(staged)
        if (info.st_dev, info.st_ino) != identity or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError(errno.EPERM, "staging directory changed")
        yield stage, staged, own_files
    finally:
        with suppress(OSError):
            if _file_identity_at(parent, stage) == identity:
                for name, created in own_files.items():
                    with suppress(OSError):
                        if _file_identity_at(staged, name) == created:
                            os.unlink(name, dir_fd=staged)
                os.rmdir(stage, dir_fd=parent)
        os.close(staged)
