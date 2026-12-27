"""UC-005 "What changed?": what was added, edited or removed since the owner last looked, across the owner's own records and the indexed sources.

The baseline (the "last looked" marker) is durable, in the owner's encrypted edits store: the history position of the records and the content hash
of every indexed item at that moment. The summary is computed by code, deterministically: counts, ids, kinds and times, and for the owner's own
records the title the owner already sees in their record lists; never a source's text. A source that is not permitted now is not compared (it is
listed as not checked), so a withdrawn permission never reads as "everything was removed". The baseline moves only when the owner says they have
seen exactly the summary they were shown (its position and digest), so a change that arrived in between is never skipped silently.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from .access import SourceAccess
from .errors import CoreError
from .records import TODAY_CHOICE_ID
from .recordstore import RecordStore, StoreError
from .rules import load_rules

OWNER = "owner"  # one owner initially (PRD); the baseline is keyed by owner so a later second owner gets their own
MAX_ITEMS = 200
_CURSOR_POSITION_LIMIT = 10


def _digest(snapshot: Mapping[str, list[str]]) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def _scope_key(source_type: str, source_id: str) -> str:
    return source_type + "\x00" + source_id


def _upgrade_baseline(old: dict[str, list[str]]) -> dict[str, list[str]]:
    return {key if "\x00" in key else _scope_key(value[0], key): value for key, value in old.items()}


def _change(existed: bool, exists: bool) -> str | None:
    if existed and exists:
        return "edited"
    return "added" if exists else ("removed" if existed else None)


def _source_changes(old: dict[str, Any], snapshot: dict[str, Any], dates: dict[str, Any], unchecked: dict[str, list[str]]) -> list[dict[str, Any]]:
    """Source items added, edited or removed since the baseline, skipping source types that were not checked."""
    sources = []
    for source_id in sorted(set(old) | set(snapshot)):
        source_type = (snapshot.get(source_id) or old[source_id])[0]
        if source_type in unchecked:
            continue
        change = _change(source_id in old, source_id in snapshot)
        if change == "edited" and old[source_id][1] == snapshot[source_id][1]:
            continue
        item = {"source_id": source_id.split("\x00", 1)[1], "source_type": source_type, "change": change}
        if dates.get(source_id):
            item["dated"] = dates[source_id]
        sources.append(item)
    return sources


class ChangeLog:
    """Log of changes made to records, kept with the indexes and the clock it uses."""

    def __init__(self, store: RecordStore, indexes: Mapping[str, Any], clock: Callable[[], datetime], access: SourceAccess | None = None) -> None:
        self._store, self._indexes, self._clock, self._access = store, indexes, clock, access
        self._page_key = secrets.token_bytes(32)
        self._lock = threading.RLock()

    def authorization_snapshot(self) -> Callable[[], bool]:
        """Bind the owner-facing reply to the grant identities in effect before the read."""
        access = self._access
        if access is None:
            return lambda: True
        rules = load_rules()
        sources = tuple(source for source in self._indexes if not rules.is_restricted(source))

        def bindings() -> tuple[str | None, ...]:
            return tuple(access.grant_id(source) for source in sources)

        observed = bindings()
        return lambda: bindings() == observed

    def _snapshot(self) -> tuple[dict[str, list[str]], dict[str, str | None], list[str]]:
        """Fingerprints scoped by source type, never read from a restricted or incomplete index."""
        rules = load_rules()
        snapshot: dict[str, list[str]] = {}
        dates: dict[str, str | None] = {}
        unchecked: set[str] = set()
        grants: dict[str, str] = {}
        for source_type in sorted(self._indexes):
            if rules.is_restricted(source_type):
                unchecked.add(source_type)
                continue
            grant = None if self._access is None else self._access.grant_id(source_type)
            if self._access is not None and grant is None:
                unchecked.add(source_type)
                continue
            prints = self._complete_fingerprints(self._indexes[source_type])
            if prints is None:
                unchecked.add(source_type)
                continue
            if grant is not None:
                grants[source_type] = grant
            for source_id, (sha, when) in prints.items():
                key = _scope_key(source_type, source_id)
                snapshot[key] = [source_type, sha]
                dates[key] = when
        if self._access is not None:
            unchecked.update(set(grants) - self._access.retain_granted(grants))
            snapshot = {key: pair for key, pair in snapshot.items() if pair[0] not in unchecked}
        return snapshot, dates, sorted(unchecked)

    @staticmethod
    def _complete_fingerprints(index: Any) -> dict[str, tuple[str, str | None]] | None:
        if not hasattr(index, "fingerprints"):
            return None
        if not hasattr(index, "coverage"):
            return index.fingerprints()
        if not index.coverage()["complete"]:
            return None
        prints = index.fingerprints()
        return prints if index.coverage()["complete"] else None

    def _record_changes(self, base_seq: int) -> list[dict[str, Any]]:
        """Record rows that differ from the baseline; nothing created and removed again, and no hidden Today choice."""
        records = []
        for row in self._store.changes_since(base_seq):
            change = _change(row["existed"], row["exists"])
            if change is None or row["same"]:
                continue  # created and removed again in between, or changed and changed back: nothing differs from what the owner saw
            if row["domain"] == "notes" and TODAY_CHOICE_ID.match(row["id"]):
                continue  # UC-063: hiding an item on Today is not a change to report
            records.append({"id": row["id"], "domain": row["domain"], "change": change, "title": " ".join(row["title"].split())[:200], "at": row["at"]})
        return records

    def _collect(self) -> tuple[dict[str, Any], dict[str, list[str]], dict[str, list[str]]]:
        seq = self._store.latest_seq()
        snapshot, dates, unchecked = self._snapshot()
        out: dict[str, Any] = {
            "as_of": self._clock().isoformat(),
            "through_seq": seq,
            "sources_digest": _digest(snapshot),
            "not_checked": unchecked,
        }
        base = self._store.baseline(OWNER)
        if base is None:
            summary = {**out, "state": "no_baseline", "counts": {"added": 0, "edited": 0, "removed": 0}, "records": [], "sources": [], "truncated": False}
            return summary, snapshot, {}
        base_seq, since, old = base
        old = _upgrade_baseline(old)
        records = self._record_changes(base_seq)
        sources = _source_changes(old, snapshot, dates, unchecked)
        counts = {k: sum(1 for x in records + sources if x["change"] == k) for k in ("added", "edited", "removed")}
        records.sort(key=lambda r: (r["at"], r["id"]), reverse=True)
        state = "changes" if records or sources else "no_changes"
        truncated = len(records) > MAX_ITEMS or len(sources) > MAX_ITEMS
        summary = {**out, "state": state, "since": since, "counts": counts, "records": records, "sources": sources, "truncated": truncated}
        return summary, snapshot, old

    @staticmethod
    def _slice(report: dict[str, Any], start: int, *, more: bool) -> dict[str, Any]:
        end = start + MAX_ITEMS
        return {**report, "records": report["records"][start:end], "sources": report["sources"][start:end], "truncated": more}

    def summary(self) -> dict[str, Any]:
        """Summarise the change log under its lock."""
        with self._lock:
            report, _, _ = self._collect()
            return self._slice(report, 0, more=report["truncated"])

    def _token(self, label: str, report: dict[str, Any], previous: dict[str, list[str]]) -> str:
        stable = {key: value for key, value in report.items() if key != "as_of"}
        data = json.dumps([label, stable, previous], sort_keys=True, separators=(",", ":")).encode()
        return hmac.digest(self._page_key, data, "sha256").hex()

    def page(self, cursor: str | None) -> dict[str, Any]:
        """Read the next page of the same report. Only the last page returns an acknowledgement receipt."""
        with self._lock:
            report, _, previous = self._collect()
            size = max(len(report["records"]), len(report["sources"]))
            start = 0
            if cursor is not None:
                position, _, signature = cursor.partition(".")
                if not cursor.isascii() or not position.isdecimal() or len(position) > _CURSOR_POSITION_LIMIT:
                    raise CoreError("conflict")
                start = int(position)
                if not 0 < start < size or not hmac.compare_digest(signature, self._token(position, report, previous)):
                    raise CoreError("conflict")
            end = start + MAX_ITEMS
            more = end < size
            return {
                "summary": self._slice(report, start, more=more),
                "next_page": f"{end}.{self._token(str(end), report, previous)}" if more else None,
                "seen_receipt": None if more else self._token("seen", report, previous),
            }

    def seen(
        self,
        through_seq: int,
        sources_digest: str,
        receipt: str | None = None,
        *,
        owner_active: Callable[[], bool] = lambda: True,
        grants_current: Callable[[], bool] = lambda: True,
    ) -> dict[str, Any]:
        """Advance the baseline to what the owner was shown. A position or digest that is not the current one means something changed since the
        summary was read: refused as a conflict (read again), never advanced past a change the owner has not seen."""
        with self._lock:
            report, snapshot, previous = self._collect()
            if through_seq != report["through_seq"] or sources_digest != report["sources_digest"] or through_seq != self._store.latest_seq():
                raise CoreError("conflict")
            if receipt is None:
                if report["truncated"]:
                    raise CoreError("conflict")
            elif not receipt.isascii() or not hmac.compare_digest(receipt, self._token("seen", report, previous)):
                raise CoreError("conflict")
            kept = {k: v for k, v in previous.items() if v[0] in report["not_checked"]}  # an unchecked source keeps its old baseline

            def check_before_commit() -> None:
                if not grants_current():
                    raise CoreError("conflict")
                if not owner_active():
                    raise CoreError("forbidden")

            try:
                self._store.set_baseline(OWNER, through_seq, {**kept, **snapshot}, before_commit=check_before_commit)
            except StoreError as error:
                raise CoreError(error.code) from None
            return self.summary()
