"""Exact reviewed legacy Project copies are an owner-only reversible local action."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from .actions import ActionGateway, ActionSpec
from .errors import CoreError
from .legacy_vault import MigrationError, verify_legacy_finance_projects, verify_legacy_library_project
from .records import Record
from .recordstore import RecordStore, StoreError

MIN_PROJECTS, MAX_PROJECTS = 2, 20
MAX_TITLE, MAX_TITLE_BYTES = 120, 480


def _project(item: dict[str, Any], digest: str, created: str) -> Record:
    if not isinstance(item, dict) or set(item) != {"id", "title", "due_on", "done"}:
        raise StoreError("invalid")
    identity, title, due, done = item["id"], item["title"], item["due_on"], item["done"]
    if (
        type(identity) is not int
        or not 1 <= identity <= 2**63 - 1
        or type(done) is not bool
        or not isinstance(title, str)
        or not 1 <= len(title) <= MAX_TITLE
        or len(title.encode("utf-8", errors="surrogatepass")) > MAX_TITLE_BYTES
        or title != title.strip()
        or any(unicodedata.category(char).startswith("C") for char in title)
    ):
        raise StoreError("invalid")
    try:
        if not isinstance(due, str) or (due and date.fromisoformat(due).isoformat() != due):
            raise ValueError
    except ValueError:
        raise StoreError("invalid") from None
    return Record(
        f"legacy-task-{digest}-{identity}",
        "projects",
        created,
        title,
        {
            "status": "resolved" if done else "open",
            "due_on": due,
            "reference": f"Legacy Finance task {identity}",
        },
    )


def prepare_checked_legacy_projects(incoming: dict[str, Any], *, owner_active: Callable[[], bool]) -> dict[str, Any]:
    """Re-open the exact selected archive in the signed Core request; never forward its path or phrase to the journal."""
    if set(incoming) != {"path", "phrase", "database_sha256", "items", "date"}:
        raise CoreError("invalid_request")
    raw, phrase = incoming["path"], incoming["phrase"]
    if (
        not isinstance(raw, str)
        or not raw.startswith("/")
        or len(raw) > _MAX_ARCHIVE_PATH
        or "\0" in raw
        or not isinstance(phrase, str)
        or not _MIN_PHRASE <= len(phrase) <= _MAX_PHRASE
    ):
        raise CoreError("invalid_request")
    payload = {key: incoming[key] for key in ("database_sha256", "items", "date")}
    try:
        records = _checked_project_payload(payload)
    except StoreError:
        raise CoreError("invalid_request") from None
    ids = tuple(int(record.record_id.rsplit("-", 1)[-1]) for record in records)
    try:
        reviewed = verify_legacy_finance_projects(Path(raw), phrase, ids, reviewed_digest=payload["database_sha256"], authorized=owner_active)
    except MigrationError as error:
        raise CoreError("forbidden" if error.code == "vault_access_ended" else "conflict") from None
    except UnicodeError:
        raise CoreError("conflict") from None
    if reviewed["items"] != payload["items"]:
        raise CoreError("conflict")
    return payload


def _checked_project_payload(payload: dict[str, Any]) -> list[Record]:
    if set(payload) != {"database_sha256", "items", "date"}:
        raise StoreError("invalid")
    digest, items, created = payload["database_sha256"], payload["items"], payload["date"]
    if (
        not isinstance(digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", digest)
        or not isinstance(items, list)
        or not MIN_PROJECTS <= len(items) <= MAX_PROJECTS
        or not isinstance(created, str)
    ):
        raise StoreError("invalid")
    records = [_project(item, digest, created) for item in items]
    if len({record.record_id for record in records}) != len(records):
        raise StoreError("invalid")
    return records


_MAX_ARCHIVE_PATH, _MIN_PHRASE, _MAX_PHRASE = 4096, 12, 512


_MAX_CASE_MEMBERS = 100
_CASE_FIELDS = {"database_sha256", "case_id", "catalogue_members", "title", "date"}


def _case_project(payload: dict[str, Any]) -> Record:
    if set(payload) != _CASE_FIELDS:
        raise StoreError("invalid")
    identity, digest, count, title, created = (payload[key] for key in ("case_id", "database_sha256", "catalogue_members", "title", "date"))
    if (
        type(identity) is not int
        or not 1 <= identity <= 2**63 - 1
        or type(count) is not int
        or not 1 <= count <= _MAX_CASE_MEMBERS
        or not isinstance(digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", digest)
        or not isinstance(created, str)
        or not isinstance(title, str)
        or not 1 <= len(title) <= MAX_TITLE
        or title != title.strip()
        or any(unicodedata.category(char).startswith("C") for char in title)
    ):
        raise StoreError("invalid")
    try:
        if date.fromisoformat(created).isoformat() != created:
            raise ValueError
    except ValueError:
        raise StoreError("invalid") from None
    return Record(
        f"legacy-case-{digest}-{identity}",
        "projects",
        created,
        title,
        {
            "status": "open",
            "reference": f"Legacy Library case {identity}; {count} catalogue references. Files not restored.",
        },
    )


def prepare_checked_legacy_case(incoming: dict[str, Any], *, owner_active: Callable[[], bool]) -> dict[str, Any]:
    """Check an incoming legacy project case and prepare it for use, refusing fields that do not match."""
    if set(incoming) != _CASE_FIELDS | {"path", "phrase"}:
        raise CoreError("invalid_request")
    raw, phrase = incoming["path"], incoming["phrase"]
    if (
        not isinstance(raw, str)
        or not raw.startswith("/")
        or len(raw) > _MAX_ARCHIVE_PATH
        or "\0" in raw
        or not isinstance(phrase, str)
        or not _MIN_PHRASE <= len(phrase) <= _MAX_PHRASE
    ):
        raise CoreError("invalid_request")
    payload = {key: incoming[key] for key in _CASE_FIELDS}
    try:
        _case_project(payload)
    except StoreError:
        raise CoreError("invalid_request") from None
    try:
        checked = verify_legacy_library_project(Path(raw), phrase, payload["case_id"], reviewed_digest=payload["database_sha256"], authorized=owner_active)
    except MigrationError as error:
        raise CoreError("forbidden" if error.code == "vault_access_ended" else "conflict") from None
    except UnicodeError:
        raise CoreError("conflict") from None
    if checked != {key: payload[key] for key in ("case_id", "database_sha256", "catalogue_members")}:
        raise CoreError("conflict")
    return payload


def register_legacy_project_action(gateway: ActionGateway, store: RecordStore) -> None:
    """Register the legacy project action with the gateway, with its apply and undo steps."""

    def apply(payload: dict[str, Any]) -> dict[str, Any]:
        records = [_case_project(payload)] if "case_id" in payload else _checked_project_payload(payload)
        store.snapshot_before_migration()  # UC-L18: a verified pre-migration copy before the import writes
        return {"sequences": store.create_reviewed_projects(records, gateway.current_dispatch_authorized), "count": len(records)}

    def undo(_payload: dict[str, Any], result: dict[str, Any]) -> None:
        store.undo_reviewed_projects(result["sequences"])

    def undo_atomically(_payload: dict[str, Any], result: dict[str, Any], receipt: str) -> None:
        store.undo_reviewed_projects(result["sequences"], receipt)

    gateway.register(
        ActionSpec(
            "projects.import_legacy",
            frozenset({"local_reversible"}),
            apply,
            undo,
            atomic_undo=undo_atomically,
            undo_available=lambda result: store.can_undo_reviewed_projects(result["sequences"]),
        )
    )
