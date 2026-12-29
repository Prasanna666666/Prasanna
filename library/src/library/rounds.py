"""A round of incremental local document reading; Mail is not an ingestion source."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import batch, control, extraction, priority, sniff

BUSY = ".busy"
WAKE = ".wake"
ROUND_SECONDS = int(os.environ.get("ATLAS_AUTO_ROUND_SECONDS", "0"))
COLLECTION_NAME = re.compile(r"^[a-z]{2,20}$")
FOUND_FILE = ".found"
FAILED_FILE = ".failed.json"
UNREAD_EXAMPLES = 30
MAIL_SUFFIXES = {".eml", ".emlx", ".mbox"}


def collections(specs: list[str]) -> list[tuple[str, Path]]:
    """Parse named local folders. Mail is reserved and cannot be a collection."""
    found = []
    for spec in specs:
        name, _, folder = spec.partition("=")
        if COLLECTION_NAME.match(name) and name != "mail" and folder:
            found.append((name, Path(folder)))
    return found


def _local_file(path: Path) -> bool:
    if path.suffix.lower() in MAIL_SUFFIXES:
        return False
    try:
        return sniff.kind_of(path) not in {"email", "mbox"}
    except (OSError, ValueError):
        return True


def _supported(root: Path, skip: frozenset[str] = frozenset(), out: Path | None = None) -> int:
    """Count supported local files; detected mail and mailbox exports are outside this pipeline."""
    if not root.is_dir():
        return 0
    total = 0
    for seen, f in enumerate(root.resolve().rglob("*"), 1):
        if out is not None and seen % control.CHECK_EVERY == 0 and control.halted(out):
            raise control.Halted
        if f.name.startswith(".") or f.is_symlink() or not f.is_file() or f.name.lower() in extraction.SKIP_NAMES:
            continue
        relative = f.relative_to(root.resolve())
        if relative.parts[0] in skip or f.stat().st_size <= 0 or not _local_file(f):
            continue
        total += 1
    return total


def unread_report(roots: list[tuple[str, Path]], out: Path) -> dict[str, Any]:
    """Report local files not read and why; mailbox content is intentionally outside this report."""
    counts: dict[str, int] = {}
    examples: dict[str, list[str]] = {}

    def note(reason: str, label: str, rel: Path) -> None:
        counts[reason] = counts.get(reason, 0) + 1
        if len(examples.setdefault(reason, [])) < UNREAD_EXAMPLES:
            examples[reason].append(f"{label}: {rel}")

    for label, root in roots:
        top = root.resolve()
        for seen, f in enumerate(top.rglob("*"), 1):
            if seen % control.CHECK_EVERY == 0 and control.halted(out):
                raise control.Halted
            name = f.name
            rel = f.relative_to(top)
            if name.startswith("."):
                if name.endswith(".icloud"):
                    note("only_in_icloud", label, rel.with_name(name[1 : -len(".icloud")]))
                continue
            if f.is_symlink():
                note("alias_or_link", label, rel)
                continue
            if not f.is_file() or name.lower() in extraction.SKIP_NAMES or not _local_file(f):
                continue
            if f.stat().st_size > extraction.MAX_BYTES:
                note("too_large", label, rel)
    return {"counts": counts, "examples": examples}


def _put_found(out: Path, data: dict) -> None:
    tmp = out / f"{FOUND_FILE}.tmp"
    batch.write_note(tmp, json.dumps(data))
    os.replace(tmp, out / FOUND_FILE)


def write_found(a: argparse.Namespace) -> None:
    """Count the local documents and collections before reading starts."""
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        by_folder = {"inbox": _supported(Path(a.inbox), skip=frozenset({"mail"}), out=out)}
        for name, folder in collections(a.collection):
            by_folder[name] = by_folder.get(name, 0) + (_supported(folder, out=out) if folder.is_dir() else 0)
        roots = [("inbox", Path(a.inbox))] + [(name, folder) for name, folder in collections(a.collection) if folder.is_dir()]
        found: dict[str, Any] = {"documents": sum(by_folder.values()), "by_folder": by_folder}
        found["unread"] = unread_report([(name, root) for name, root in roots if root.is_dir()], out)
        _put_found(out, found)
    except control.Halted:
        return


def read_everything(a: argparse.Namespace) -> dict[str, int]:
    """Read the inbox and each named local collection; never walk a mailbox."""
    batch._start_budget(Path(a.out))
    counting = threading.Thread(target=write_found, args=(a,), daemon=True)
    counting.start()
    try:
        return _read_round(a)
    finally:
        counting.join()


def _stage(out: Path, what: str, fn, *args, **kwargs) -> dict[str, int]:
    """One local folder failing must not stop the other folders."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED {what}: {type(exc).__name__}", file=sys.stderr, flush=True)
        with batch._CLAIM_LOCK:
            if len(batch._FAILED) < batch.MAX_FAILED:
                batch._FAILED.append(f"{what}: {type(exc).__name__}")
        return {"parsed": 0, "skipped": 0, "failed": 1}


def _read_round(a: argparse.Namespace) -> dict[str, int]:
    out = Path(a.out)
    if (out / control.STOP).exists():
        return {"parsed": 0, "skipped": 0, "failed": 0}
    documents: list[dict[str, int]] = []
    batch._PROGRESS.update(documents=0, mails=0, attachments=0)
    batch._UNREAD.update(documents=0, mails=0, attachments=0)
    batch._write_progress(out)
    for name, folder in sorted(collections(a.collection), key=lambda item: priority.rank(item[0])):
        if folder.is_dir():
            batch._now(out, folder.name or name, "looking for new files")
            documents.append(_stage(out, f"the {name} folder", batch.process_inbox, folder, out, area=name))
    batch._now(out, "Your other files", "looking for new files")
    documents.append(
        _stage(
            out,
            "the inbox",
            batch.process_inbox,
            Path(a.inbox),
            out,
            skip_folders=frozenset({"mail"}),
        )
    )
    return {
        key: sum(part[key] for part in documents)
        for key in ("parsed", "skipped", "failed")
    }


def _wait_for_next_round(out: Path) -> None:
    """Wait until the owner asks for the next incremental read."""
    waited = 0
    while True:
        if (out / WAKE).exists():
            (out / WAKE).unlink(missing_ok=True)
            return
        if ROUND_SECONDS and waited >= ROUND_SECONDS:
            return
        time.sleep(1)
        waited += 1
