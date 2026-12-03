"""The owner's consent and the index status, as the API serves them (API 1.1: `/v1/consent`, `/v1/consent/{grant_id}`, `/v1/index/status`).

A thin layer over the designation store and the access gate: it adds no rule. A change needs a single-use request id (the API passes the signed request's nonce, so a replayed
request changes nothing), is audited by the store, and a revocation purges everything derived from the source through the purge the composition root registered. Errors become the
fixed taxonomy; the text of an exception never reaches a response.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .access import SourceAccess
from .designation import DesignationError, DesignationStore, OnboardingDecision, PurgePending, StoreCorrupt
from .documents import DocumentIndex, iso_utc
from .errors import CoreError


class ConsentService:
    def __init__(self, designation: DesignationStore, access: SourceAccess, indexes: Mapping[str, Any], requester: Callable[[str], None] | None = None) -> None:
        self._requester = requester  # asks the operating system for a source's permission, once, when the owner turns that source on
        self._designation, self._access, self._indexes = designation, access, indexes

    def state(self) -> dict[str, Any]:
        try:
            return self._access.consent_state()
        except StoreCorrupt:
            raise CoreError("internal_error") from None

    def enable(self, sources: list[str], request_id: str) -> dict[str, Any]:
        try:
            self._designation.apply(OnboardingDecision(enable=frozenset(sources)), request_id)
        except DesignationError as error:
            raise _translate(error) from None
        for source in sources:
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
        source_type = next((g["source_type"] for g in self.state()["grants"] if g["grant_id"] == grant_id and not g["revoked"]), None)
        if source_type is None:
            raise CoreError("not_found")
        try:
            self._designation.withdraw(source_type, request_id)
        except DesignationError as error:
            raise _translate(error) from None
        return self.state()

    def index_status(self) -> dict[str, Any]:
        """Counts only, summed over the indexes that are currently permitted (a source without a current grant contributes nothing and is not
        described). Every source's coverage is read first and kept apart; only then, at one final authorization boundary, is each source checked
        again and the response built from the ones still permitted, so a source withdrawn while any later source was read is left out entirely."""
        reports = [(source_type, index.coverage()) for source_type, index in self._indexes.items() if self._access.permitted(source_type)]
        kept = sorted(
            ((source_type, report) for source_type, report in reports if self._access.permitted(source_type)), key=lambda pair: pair[0]
        )  # the final boundary, after every read
        indexed = total = 0
        failed: dict[str, int] = {}
        building = False
        space = False
        newest: float | None = None
        sources: list[dict[str, Any]] = []
        for source_type, report in kept:
            indexed += report["searched"]
            total += report["total"]
            seen = report.get("newest_ts")
            newest = seen if seen is not None and (newest is None or seen > newest) else newest  # numeric UTC seconds: mixed precision cannot misorder
            busy = not report["scan_complete"] or report["paused"] is not None or report["pending"] > 0
            building = building or busy
            space = space or report["paused"] == "disk_pressure"
            own_failed = 0
            for reason, count in report.get("failed_reasons", {}).items():
                code = _FAILED.get(reason, "extraction_failed")
                failed[code] = failed.get(code, 0) + count
                own_failed += count
            sources.append(
                {
                    "source_type": source_type,
                    "state": "building" if busy else ("needs_attention" if own_failed else "idle"),
                    "indexed": report["searched"],
                    "total": report["total"],
                    "pending": report["pending"],
                    "newest_indexed": iso_utc(
                        seen
                    ),  # UC-L26: this source's own newest indexed item; null when it has none indexed (never borrowed from another source)
                }
            )
        state = "building" if building else ("needs_attention" if failed else "idle")
        return {
            "state": state,
            "indexed": indexed,
            "total": total,
            "newest_indexed": iso_utc(newest),  # the newest permitted item's own timestamp; null when nothing permitted is indexed (never guessed)
            "failed": [{"reason_code": k, "count": v} for k, v in sorted(failed.items())],
            "paused": "disk_pressure" if space else None,  # S4-X05: the owner is told why nothing new is coming in
            "sources": sources,
        }

    def unreadable_files(self) -> dict[str, Any]:
        """UC-L04/UC-L06 triage: every file a permitted source could not read, with its reason code and no name or content. Read per source, then each source is checked
        again at one final boundary (as for the index status), so a source withdrawn meanwhile contributes nothing."""
        read = [
            (source_type, index.unreadable())
            for source_type, index in self._indexes.items()
            if hasattr(index, "unreadable") and self._access.permitted(source_type)
        ]
        files: list[dict[str, Any]] = []
        truncated = False
        for source_type, (items, more) in read:
            if self._access.permitted(source_type):
                files += [{"source_type": source_type, **item} for item in items]
                truncated = truncated or more
        return {"files": files, "truncated": truncated}

    def unreadable_file(self, file_id: str) -> dict[str, Any]:
        """Identify a single failed Documents item under the current grant."""
        for source_type, index in self._indexes.items():
            if not isinstance(index, DocumentIndex) or not self._access.permitted(source_type):
                continue
            relative = index.unreadable_path(file_id)
            if relative is not None and self._access.permitted(source_type):
                return {"file_id": file_id, "relative_path": relative}
        raise CoreError("not_found")


_FAILED = {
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
