"""Shared lock for an owner data folder: never follow, change or remove an unrelated node."""

from __future__ import annotations

import fcntl
import os
import stat
from pathlib import Path

FOLDER_LOCK = "core.lock"


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def take(folder: Path, *, create: bool) -> int:
    """Return one exclusively locked, still-named descriptor. Nothing is renamed or unlinked."""
    parent = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        directory = os.fstat(parent)
        if directory.st_uid != os.geteuid():
            raise PermissionError("not_owner_data_folder")
        flags = os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC | (os.O_CREAT if create else 0)
        fd = os.open(FOLDER_LOCK, flags, 0o600, dir_fd=parent)
        try:
            locked = os.fstat(fd)
            if not stat.S_ISREG(locked.st_mode) or locked.st_uid != os.geteuid() or locked.st_nlink != 1:
                raise PermissionError("invalid_data_folder_lock")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            root = folder.lstat()
            node = os.stat(FOLDER_LOCK, dir_fd=parent, follow_symlinks=False)
            if _identity(node) != _identity(locked) or _identity(root) != _identity(directory) or node.st_nlink != 1:
                raise PermissionError("data_folder_lock_changed")
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(parent)
