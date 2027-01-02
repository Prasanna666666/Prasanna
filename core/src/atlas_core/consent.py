"""The owner's consent and the index status, as the API serves them (API 1.1: `/v1/consent`, `/v1/consent/{grant_id}`, `/v1/index/status`).

A thin layer over the designation store and the access gate: it adds no rule. A change needs a single-use request id (the API passes the signed request's nonce, so a replayed
request changes nothing), is audited by the store, and a revocation purges everything derived from the source through the purge the composition root registered. Errors become the
fixed taxonomy; the text of an exception never reaches a response.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, TypeVar

from .access import SourceAccess
from .designation import DesignationError, DesignationStore, OnboardingDecision, PurgePending, StoreCorrupt
from .documents import TRIAGE_LIMIT, DocumentIndex, iso_utc
from .errors import CoreError
from .grouping import document_groups
from .policy import PermissionRevoked
from .rules import load_rules
from .state_file import save_json_state

_Report = TypeVar("_Report")
UNREADABLE_PAGE_SIZE = 50
_UNREADABLE_CURSOR = re.compile(r"(0|[1-9][0-9]{0,8}):([a-f0-9]{20})\Z")


class IndexingChoice:
    """PRD-Q05: the owner's opt-in to indexing files and mail. Nothing in `gated` is listed or read into an index until the owner asked for it
    ("Index now", or saving a watcher that is not paused). The choice is bound to the grant it was made under, so a withdrawn source that is
    allowed again waits for a new choice. A missing or damaged file means not chosen. Sources outside `gated` are not affected."""

    def __init__(self, path: Path, gated: Iterable[str], grant_id: Callable[[str], str | None]) -> None:
        self._path, self._gated, self._grant_id = path, frozenset(gated), grant_id
        self._lock = threading.Lock()
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            saved = {}
        self._saved = {str(k): v for k, v in saved.items() if isinstance(v, str)} if isinstance(saved, dict) else {}

    def chosen(self, source_type: str) -> bool:
        """Report whether the owner has chosen a source type, or it is not gated."""
        return source_type not in self._gated or self.chosen_under(source_type, self._grant_id(source_type))

    def chosen_under(self, source_type: str, grant: str | None) -> bool:
        """The same question for a grant the caller already observed: no further permission check is made."""
        if source_type not in self._gated:
            return True
        with self._lock:
            return grant is not None and self._saved.get(source_type) == grant

    def choose(self, source_type: str) -> None:
        """Record the owner's choice for a source type under its current grant."""
        grant = self._grant_id(source_type) if source_type in self._gated else None
        if grant is None:
            return
        with self._lock:
            if self._saved.get(source_type) != grant:
                replacement = self._saved | {source_type: grant}
                save_json_state(self._path, replacement, durable=True)
                self._saved = replacement


def _source_index_summary(source_type: str, report: Mapping[str, Any], failed: dict[str, int]) -> dict[str, Any]:
    bounded = bool(report.get("coverage_limited"))
    listing_limit = report.get("listing_limit") if bounded else None
    window = report.get("coverage_window") if bounded and source_type == "calendar" else None
    busy = (not report["scan_complete"] and not bounded) or report["paused"] is not None or report["pending"] > 0 or report.get("arrivals_queued", 0) > 0
    # Unsupported files are counted separately from extractor failures.
    own_failed = int(report.get("unsupported", 0))
    if own_failed:
        failed["unsupported_format"] = failed.get("unsupported_format", 0) + own_failed
    for reason, count in report.get("failed_reasons", {}).items():
        code = _FAILED.get(reason, "extraction_failed")
        failed[code] = failed.get(code, 0) + count
        own_failed += count
    return {
        "source_type": source_type,
        "state": "building" if busy else ("needs_attention" if own_failed or bounded else "idle"),
        "indexed": report["searched"],
        "total": report["total"],
        "pending": report["pending"],
        **({"coverage_limited": True} if bounded else {}),
        **({"listing_limit": listing_limit} if type(listing_limit) is int and listing_limit > 0 else {}),
        **({"coverage_window": window} if window is not None else {}),
        "newest_indexed": iso_utc(report.get("newest_ts")),
    }


class ConsentService:
    """Service that manages the owner's consent to source access, with its grants and access changes."""

    def __init__(
        self,
        designation: DesignationStore,
        access: SourceAccess,
        indexes: Mapping[str, Any],
        requester: Callable[[str], None] | None = None,
        look_now: Callable[[str], object] | None = None,
        indexing: IndexingChoice | None = None,
        progress: Callable[[str, Mapping[str, Any]], Mapping[str, Any]] = lambda _source, report: report,
    ) -> None:
        self._progress = progress  # how far a source really is, where its index alone does not say (photos looked at, the mail copy)
        self._indexing = indexing  # None: no opt-in gate (a caller that drives its own indexes)
        self._triage_session = secrets.token_hex(16)
        self._look_now = look_now  # makes a source's folder watcher due at once (the owner's "index now")
        self._requester = requester  # asks the operating system for a source's permission, once, when the owner turns that source on
        self._designation, self._access, self._indexes = designation, access, indexes
        self._live_mail: Any | None = None

    def set_live_mail(self, live_mail: Any) -> None:
        """Use the same live provider evidence service as chat for Mail page and dashboard data."""
        self._live_mail = live_mail

    def state(self) -> dict[str, Any]:
        """Return the current consent state, or an error payload when it cannot be read."""
        try:
            return self._access.consent_state()  # UC-L01: the closed codes the Get Started screen explains
        except StoreCorrupt:
            raise CoreError("internal_error") from None

    def recent_access_changes(self) -> dict[str, Any]:
        """Return the recent access changes to the owner's sources, or an error payload when unavailable."""
        try:
            return self._designation.recent_access_changes()
        except StoreCorrupt:
            raise CoreError("internal_error") from None

    def enable(self, sources: list[str], request_id: str) -> dict[str, Any]:
        """Enable the owner's consent for a list of sources and return the resulting state."""
        if any(self._access.account_held(source) for source in sources):
            raise CoreError("conflict")
        try:
            newly_enabled = self._designation.apply(OnboardingDecision(enable=frozenset(sources)), request_id)["enabled"]
        except DesignationError as error:
            raise _translate(error) from None
        for source in newly_enabled:
            if self._designation.lifecycle(source) == "enabled" and not self._access.account_held(source) and not self._access.provider_backed(source):
                self._ask_platform(source)
        return self.state()

    def _ask_platform(self, source: str) -> None:
        if self._requester is None:
            return
        try:
            self._requester(source)  # the system's own prompt appears here and nowhere else; a failure just leaves the permission undecided
        except Exception:  # noqa: BLE001
            return

    def revoke(self, grant_id: str, request_id: str) -> dict[str, Any]:
        """Revoke the grant with the given ID and return the resulting state."""
        source_type = next((g["source_type"] for g in self.state()["grants"] if g["grant_id"] == grant_id and not g["revoked"]), None)
        if source_type is None:
            raise CoreError("not_found")
        try:
            revoked = self._designation.withdraw(source_type, request_id, expected_grant=grant_id)
        except DesignationError as error:
            raise _translate(error) from None
        if not revoked:
            raise CoreError("not_found")
        return self.state()

    def _read_permitted(self, indexes: Iterable[tuple[str, Any]], read: Callable[[Any], _Report], grants: dict[str, str] | None = None) -> dict[str, _Report]:
        """Keep an index report only if the grant that allowed the read is still current."""
        grants = {} if grants is None else grants
        reports: dict[str, _Report] = {}
        for source_type, index in indexes:
            grant = self._access.grant_id(source_type)
            if grant is not None:
                grants[source_type] = grant
                reports[source_type] = read(index)
        kept = self._access.retain_granted(grants)
        return {source: report for source, report in reports.items() if source in kept}

    def _fetchable(self) -> dict[str, Any]:
        """Every index a fetch may read: never a restricted domain. Finance and Health are read only through their own purpose-bound
        routes under G-021 (the same rule as an ordinary question's scope, App._open_scope)."""
        rules = load_rules()
        return {source_type: index for source_type, index in self._indexes.items() if not rules.is_restricted(source_type)}

    def fetch_scope(self) -> list[str]:
        """The sources a fetch reads, so the route's delivery guard covers each of them."""
        return sorted(self._fetchable())

    def fetch(self, query: str, filters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The Core fetches: one search across every permitted unrestricted source (documents, mail text, photos, notes ...), with the sources
        and coverage named. Finance and Health are not searched here and are not named in the coverage."""
        from .unified_search import unified_search

        return unified_search(query, indexes=self._fetchable(), access=self._access, filters=filters)

    def request_index_run(self) -> dict[str, Any]:
        """The owner's "Index now": opt each permitted source in (PRD-Q05) and ask for a scan at the next round, then report the status.
        Nothing is read here."""
        for source_type, index in self._indexes.items():
            if not self._access.permitted(source_type):
                continue
            if self._indexing is not None:
                self._indexing.choose(source_type)
            if hasattr(index, "request_scan"):
                index.request_scan()
            if self._look_now is not None:
                self._look_now(source_type)  # the document folder is checked now, not on its cadence
        return self.index_status()

    def index_status(self) -> dict[str, Any]:
        """Summarize coverage from the sources the owner can still access."""
        grants: dict[str, str] = {}
        reports = self._read_permitted(self._indexes.items(), lambda index: index.coverage(), grants)
        indexed = total = 0
        failed: dict[str, int] = {}
        building = limited = False
        space = memory = False
        newest: float | None = None
        sources: list[dict[str, Any]] = []
        for source_type, counted in sorted(reports.items()):
            report = self._progress(source_type, counted)
            indexed += report["searched"]
            total += report["total"]
            seen = report.get("newest_ts")
            newest = seen if seen is not None and (newest is None or seen > newest) else newest
            row = _source_index_summary(source_type, report, failed)
            if self._indexing is not None and not self._indexing.chosen_under(source_type, grants[source_type]):
                row |= {"state": "idle", "indexing_off": True}  # not asked for: nothing is being built, and nothing will be
            limited = limited or row.get("coverage_limited") is True
            building = building or row["state"] == "building"
            space = space or report["paused"] == "disk_pressure"
            memory = memory or report["paused"] == "memory_pressure"
            sources.append(row)
        state = "building" if building else ("needs_attention" if failed or limited else "idle")
        return {
            "state": state,
            "indexed": indexed,
            "total": None if limited else total,
            "newest_indexed": iso_utc(newest),  # the newest permitted item's own timestamp; null when nothing permitted is indexed (never guessed)
            "failed": [{"reason_code": k, "count": v} for k, v in sorted(failed.items())],
            "paused": "disk_pressure" if space else "memory_pressure" if memory else None,  # S4-X05, UC-L24: why nothing new is coming in
            "sources": sources,
        }

    def move_documents(self, folder: str) -> dict[str, Any]:
        """Owner: point the documents index at another folder with no restart. Refused unless the documents source is still permitted."""
        index = self._document_index()
        if not self._access.permitted(index.source_type):
            raise CoreError("source_denied")
        try:
            index.move_to(Path(folder))
        except ValueError:
            raise CoreError("invalid_request") from None
        return self.index_status()

    def _document_index(self) -> DocumentIndex:
        index = next((index for index in self._indexes.values() if isinstance(index, DocumentIndex)), None)
        if index is None:
            raise CoreError("not_found")
        return index

    def document_scan_source(self) -> str:
        """Return the source type used for document scans."""
        return self._document_index().source_type

    def document_scan_budget(self, amount: int | None = None, expected_grant: str | None = None) -> dict[str, Any]:
        """Return the document scan budget, optionally setting a new amount under an expected grant."""
        index = self._document_index()
        source = index.source_type
        grant = self._access.grant_id(source)
        if grant is None or (amount is not None and expected_grant != grant):
            raise CoreError("source_denied")

        def current(commit: Callable[[], None]) -> bool:
            return self._access.os_access(source) == "granted" and self._designation.commit_if_current(source, grant, commit)

        try:
            result = index.scan_budget() if amount is None else index.change_scan_budget(amount, current)
        except PermissionRevoked:
            raise CoreError("source_denied") from None
        except ValueError:
            raise CoreError("invalid_request") from None
        if source not in self._access.retain_granted({source: grant}):
            raise CoreError("source_denied")
        return result

    def unreadable_files(self) -> dict[str, Any]:
        """UC-L04/UC-L06 triage: describe failed files under the grants that allowed their metadata to be read."""
        indexes = ((source, index) for source, index in self._indexes.items() if hasattr(index, "unreadable"))
        read = self._read_permitted(indexes, lambda index: index.unreadable())
        files: list[dict[str, Any]] = []
        truncated = False
        for source_type, (items, more) in read.items():
            files += [{"source_type": source_type, **item} for item in items]
            truncated = truncated or more

        def order(row: dict[str, Any]) -> tuple[datetime, str]:
            stamp = row["modified"] or row.get("message_date")
            return (datetime.fromisoformat(stamp) if stamp else datetime.min.replace(tzinfo=UTC), row["file_id"])

        files.sort(key=order, reverse=True)
        return {"files": files[:TRIAGE_LIMIT], "truncated": truncated or len(files) > TRIAGE_LIMIT}

    def unreadable_page(self, source: str, cursor: str | None) -> dict[str, Any]:
        """Return the unreadable pages for a source starting from a cursor, for the owner to retry."""
        grant = self._access.grant_id(source)
        if grant is None:
            raise CoreError("source_denied")
        index = self._indexes.get(source)
        if index is None or not hasattr(index, "unreadable_page"):
            raise CoreError("not_found")
        offset, expected = 0, None
        size = UNREADABLE_PAGE_SIZE
        if cursor is not None:
            found = _UNREADABLE_CURSOR.fullmatch(cursor)
            if found is None:
                raise CoreError("invalid_request")
            offset, expected = int(found[1]), found[2]
            if offset % size:
                raise CoreError("invalid_request")
        rows, total, revision = index.unreadable_page(size, offset)
        if source not in self._access.retain_granted({source: grant}):
            raise CoreError("source_denied")
        snapshot = hashlib.sha256(f"{self._triage_session}:{grant}:{source}:{total}:{revision}".encode()).hexdigest()[:20]
        if expected is not None and (expected != snapshot or offset >= total):
            raise CoreError("conflict")
        return {
            "source_type": source,
            "total": total,
            "offset": offset,
            "files": [{"source_type": source, **item} for item in rows],
            "next": f"{offset + size}:{snapshot}" if offset + size < total else None,
            "previous": f"{offset - size}:{snapshot}" if offset else None,
        }

    def unreadable_file(self, file_id: str) -> dict[str, Any]:
        """Identify a single failed Documents item under the current grant."""
        for source_type, index in self._indexes.items():
            if not isinstance(index, DocumentIndex):
                continue
            grant = self._access.grant_id(source_type)
            if grant is None:
                continue
            relative = index.unreadable_path(file_id)
            if relative is not None and self._access.retain_granted({source_type: grant}):
                return {"file_id": file_id, "relative_path": relative}
        raise CoreError("not_found")

    def list_documents(self) -> dict[str, Any]:
        """NA-93: the owner's indexed document names for the Documents screen. No query; names and dates only."""
        index = self._document_index()
        try:
            return {load_rules().raw["document_index_source"]: index.list_documents()}
        except PermissionRevoked:
            raise CoreError("source_denied") from None

    def group_documents(self, found: Sequence[Any], today: date) -> list[dict[str, Any]]:
        """The Documents page's groups by meaning, under the documents grant. `found` is the ledger's entries the caller may see."""
        index = self._document_index()
        try:
            return document_groups(index.grouped(), found, index.source_type, today)
        except PermissionRevoked:
            raise CoreError("source_denied") from None

    def list_useful_mail(self, limit: int = 30) -> dict[str, Any]:
        """Recent provider mail for owner pages, read on demand; production Gmail never falls back to a local MailIndex."""
        if self._live_mail is not None:
            return self._live_mail.list_useful_mail(limit)
        index = self._indexes.get(load_rules().raw["mail_index_source"])  # legacy/test mailbox only
        if index is None:
            return {"state": "not_connected", "items": []}
        try:
            return {"state": "available", "items": index.list_useful(limit)}
        except PermissionRevoked:
            raise CoreError("source_denied") from None

    def list_mail_attachments(self) -> dict[str, Any]:
        """INS-01 / PAGE-01: content-free facts from safely reviewed provider attachments under both separate grants."""
        if self._live_mail is not None:
            return self._live_mail.list_mail_attachments()
        index = self._indexes.get(load_rules().raw["mail_index_source"])  # legacy/test mailbox only
        if index is None:
            return {"state": "not_connected", "items": []}
        if not index.attachment_store_connected:
            return {"state": "not_built", "items": []}  # the encrypted attachment index is not connected (qualified package not present)
        try:
            return {"state": "available", "items": index.list_attachment_facts()}
        except PermissionRevoked:
            raise CoreError("source_denied") from None

    def search_document_ocr_drafts(self, query: str) -> dict[str, Any]:
        """Search the OCR drafts of the document source for a query."""
        source = self.document_scan_source()
        index = self._indexes.get(source)
        if not isinstance(index, DocumentIndex):
            raise CoreError("not_found")
        try:
            if not index.ocr_drafts_available:
                raise CoreError("source_denied")
            return {"drafts": index.search_ocr_drafts(query)}
        except PermissionRevoked:
            raise CoreError("source_denied") from None

    def change_document_ocr_review(
        self,
        request: dict[str, Any],
        is_owner_current: Callable[[], bool],
    ) -> dict[str, bool]:
        """Change the review state of a document OCR draft."""
        index = self._document_index()
        source = index.source_type
        grant = self._access.grant_id(source)
        if grant is None or not index.ocr_drafts_available:
            raise CoreError("source_denied")

        def current(commit: Callable[[], None]) -> bool:
            return is_owner_current() and self._access.os_access(source) == "granted" and self._designation.commit_if_current(source, grant, commit)

        try:
            reviewed = index.change_ocr_review(
                request["file_id"], request["page"], request["expected_version"], request["draft_digest"], request["reviewed"], current
            )
        except PermissionRevoked:
            raise CoreError("source_denied") from None
        if reviewed is None:
            raise CoreError("conflict")
        return {"reviewed": reviewed}

    def unreadable_scan_input(
        self,
        file_id: str,
        page: int,
        expected_version: str,
        *,
        prepare: bool = False,
        is_owner_current: Callable[[], bool] = lambda: True,
    ) -> dict[str, Any]:
        """Return the unreadable scan inputs of the document source."""
        index = self._document_index()
        source = index.source_type
        grant = self._access.grant_id(source)
        if grant is None:
            raise CoreError("source_denied")

        def current(commit: Callable[[], None]) -> bool:
            return is_owner_current() and self._access.os_access(source) == "granted" and self._designation.commit_if_current(source, grant, commit)

        try:
            if prepare:
                index.prepare_selected_ocr(file_id, page, expected_version, grant, is_owner_current, current)
            found = index.scan_snapshot(file_id, page, expected_version)
        except PermissionRevoked:
            raise CoreError("source_denied") from None
        if found is None:
            raise CoreError("conflict")
        raw, digest, candidate = found
        return {
            "file_id": file_id,
            "page": page,
            "sha256": digest,
            "pdf_bytes": base64.b64encode(raw).decode("ascii"),
            **({"automatic_draft": candidate} if candidate else {}),
            **({"reviewed": True} if index.is_ocr_reviewed(file_id, page, digest, candidate) else {}),
        }

    def retry_unreadable_file(self, file_id: str) -> dict[str, Any]:
        """Retry reading an unreadable file by its ID, raising not_found when no index holds it."""
        for source_type, index in self._indexes.items():
            if not isinstance(index, DocumentIndex):
                continue
            grant = self._access.grant_id(source_type)
            if grant is None:
                continue

            def current(commit: Callable[[], None], name: str = source_type, identity: str | None = grant) -> bool:
                return identity is not None and self._access.os_access(name) == "granted" and self._designation.commit_if_current(name, identity, commit)

            try:
                if index.retry_unreadable(file_id, current):
                    return {"file_id": file_id, "state": "queued"}
            except PermissionRevoked:
                continue
        raise CoreError("not_found")


_FAILED = {
    "ocr_required": "extraction_failed",
    "corrupt": "corrupt",
    "oversized": "too_large",
    "unreadable": "extraction_failed",
    "malformed_message": "corrupt",
    "encrypted": "encrypted",
    "timeout": "timeout",
}


def _translate(error: DesignationError) -> CoreError:
    if isinstance(error, PurgePending):
        return CoreError("conflict")
    return CoreError(
        {"replayed": "conflict", "invalid_decision": "invalid_request", "invalid_request_id": "invalid_request", "withdraw_instead": "invalid_request"}.get(
            str(error), "internal_error"
        )
    )
