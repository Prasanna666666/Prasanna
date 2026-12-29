"""Prepare, confirm and journal moves of local inbox documents into folders.

Gmail is read-only and transient; no Mail message can be filed or copied by this module.
"""

from __future__ import annotations

import hashlib
import os
import time
import uuid
from pathlib import Path
from typing import Any

from images.export import sanitize_folder_name
from images.safety import is_inside

from . import store

MOVE = "file_move"
KINDS = (MOVE,)
MAX_FILES = 500


def inbox() -> Path | None:
    value = os.environ.get("LIBRARY_INBOX", "")
    path = Path(value).expanduser().resolve() if value else None
    return path if path and path.is_dir() else None


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _stamp(path: Path) -> list[float]:
    try:
        stat = path.stat()
    except OSError:
        return [-1, -1]
    return [stat.st_size, int(stat.st_mtime)]


def _locate(root: Path, doc: dict, folders: dict[str, list[Path]]) -> Path | None:
    """Find exactly one original inbox file by name and content hash; never follow a guessed path."""
    if "/" in doc["name"]:
        return None
    found = [
        path
        for path in folders.get(doc["name"], [])
        if path.relative_to(root).parts[0] != "mail" and _digest(path) == doc["sha256"]
    ]
    return found[0] if len(found) == 1 else None


def prepare(conn, args: dict) -> tuple[list[list], str, str, list[str]]:
    """Prepare moves of matching local inbox documents; no file is changed until confirmed."""
    root = inbox()
    if root is None:
        raise ValueError("the inbox folder is not available for filing here")
    if not os.access(root, os.W_OK):
        raise ValueError("filing is switched off: the inbox is read-only")
    name = sanitize_folder_name(str(args.get("folder", "")))
    if not str(args.get("folder", "")).strip():
        raise ValueError("a folder name is needed to file documents into")
    kinds = [kind for kind in str(args.get("kind", "")).replace(" ", "").split(",") if kind]
    if not kinds:
        raise ValueError("say which kind of document to file (for example invoice or insurance)")
    wanted = store.list_documents(conn, kinds, limit=MAX_FILES)
    wanted = [doc for doc in wanted if doc["area"] == ""]
    folders: dict[str, list[Path]] = {}
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            folders.setdefault(path.name, []).append(path)
    dest = root / name
    entries: list[list] = []
    missing: list[str] = []
    for doc in wanted:
        src = _locate(root, doc, folders)
        if src is None:
            missing.append(doc["name"])
        elif not is_inside(src, dest):
            entries.append([doc["id"], str(src), str(dest / src.name), *_stamp(src)])
    if not entries:
        raise ValueError(
            "no matching original local file could be found to file"
            + (f" ({len(missing)} documents have no file of their own)" if missing else "")
        )
    return entries[:MAX_FILES], MOVE, str(dest), missing


def problems(kind: str, entries: list[list], dest: str) -> list[str]:
    """Everything wrong with carrying out this local-file move right now."""
    root = inbox()
    if root is None:
        return ["the inbox folder is not available"]
    found: list[str] = []
    target = Path(dest).resolve()
    if len(entries) > MAX_FILES:
        found.append(f"it touches {len(entries)} files; the most one change may touch is {MAX_FILES}")
    if kind != MOVE or not is_inside(target, root) or target == root:
        found.append("the destination is not a folder inside your inbox")
    if not os.access(root, os.W_OK):
        found.append("the inbox folder is read-only here")
    gone = changed = clash = outside = 0
    for _, src, dst, size, mtime in entries:
        path = Path(src)
        if not path.is_file():
            gone += 1
        elif _stamp(path) != [size, mtime]:
            changed += 1
        if not is_inside(path.resolve(), root) or path.relative_to(root).parts[0] == "mail":
            outside += 1
        if Path(dst).exists():
            clash += 1
    for count, message in (
        (gone, "no longer where it was"),
        (changed, "changed since this was prepared"),
        (clash, "would land on a file that already exists"),
        (outside, "not a local file that may be filed"),
    ):
        if count:
            found.append(f"{count} file(s) {message}")
    return found


def carry_out(conn, kind: str, entries: list[list], label: str) -> dict[str, Any]:
    """Move each local file only after journalling it; verify the destination after the move."""
    if kind != MOVE:
        return {"status": "failed", "text": "only local document moves are supported"}
    batch = uuid.uuid4().hex[:12]
    done, failed = 0, []
    for _, src, dst, size, _mtime in entries:
        cur = conn.execute(
            "INSERT INTO file_moves (batch, src, dst, op, status, at) VALUES (?,?,?,?, 'pending', ?)",
            (batch, src, dst, kind, time.time()),
        )
        conn.commit()
        try:
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            if Path(dst).exists():
                raise OSError("a file is already there")
            os.rename(src, dst)
            if not Path(dst).is_file() or Path(dst).stat().st_size != size:
                raise OSError("not found at its new place after the change")
            conn.execute("UPDATE file_moves SET status='done' WHERE id=?", (cur.lastrowid,))
            done += 1
        except OSError as exc:
            conn.execute("UPDATE file_moves SET status='failed' WHERE id=?", (cur.lastrowid,))
            failed.append(str(exc))
        conn.commit()
    text = f"moved {done} of {len(entries)}" + (f"; {len(failed)} could not be done ({failed[0]})" if failed else "")
    return {"status": "done" if done else "failed", "text": text, "batch": batch if done else None}


def undo(conn, batch: str) -> str:
    """Put moved local files back where they were; nothing is overwritten."""
    back, left = 0, 0
    for row in conn.execute(
        "SELECT id, src, dst FROM file_moves WHERE batch=? AND op=? AND status='done'",
        (batch, MOVE),
    ).fetchall():
        src, dst = Path(row["src"]), Path(row["dst"])
        if dst.is_file() and not src.exists():
            os.rename(dst, src)
            conn.execute("UPDATE file_moves SET status='undone' WHERE id=?", (row["id"],))
            back += 1
        else:
            left += 1
    conn.commit()
    return f"put back {back}" + (f"; {left} could not be put back (changed since)" if left else "")
