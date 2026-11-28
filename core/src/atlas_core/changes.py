"""UC-005 "What changed?": what was added, edited or removed since the owner last looked, across the owner's own records and the indexed sources.

The baseline (the "last looked" marker) is durable, in the owner's encrypted edits store: the history position of the records and the content hash
of every indexed item at that moment. The summary is computed by code, deterministically: counts, ids, kinds and times, and for the owner's own
records the title the owner already sees in their record lists; never a source's text. A source that is not permitted now is not compared (it is
listed as not checked), so a withdrawn permission never reads as "everything was removed". The baseline moves only when the owner says they have
seen exactly the summary they were shown (its position and digest), so a change that arrived in between is never skipped silently.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Protocol

from .errors import CoreError
from .recordstore import RecordStore
from .rules import load_rules

OWNER = "owner"  # one owner initially (PRD); the baseline is keyed by owner so a later second owner gets their own
MAX_ITEMS = 200


class Fingerprinted(Protocol):
    def fingerprints(self) -> dict[str, tuple[str, str | None]] | None: ...


def _digest(snapshot: Mapping[str, list[str]]) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def _change(existed: bool, exists: bool) -> str | None:
    if existed and exists:
        return "edited"
    return "added" if exists else ("removed" if existed else None)


class ChangeLog:
    def __init__(self, store: RecordStore, indexes: Mapping[str, Any], clock: Callable[[], datetime]) -> None:
        self._store, self._indexes, self._clock = store, indexes, clock

    def _snapshot(self) -> tuple[dict[str, list[str]], dict[str, str | None], list[str]]:
        """{source id: [type, hash]} of the permitted, non-restricted indexes, each item's date, and the types not checked now."""
        rules = load_rules()
        snapshot: dict[str, list[str]] = {}
        dates: dict[str, str | None] = {}
        unchecked = []
        for source_type in sorted(self._indexes):
            index = self._indexes[source_type]
            prints = None if rules.is_restricted(source_type) or not hasattr(index, "fingerprints") else index.fingerprints()
            if prints is None:
                unchecked.append(source_type)
                continue
            for source_id, (sha, when) in prints.items():
                snapshot[source_id] = [source_type, sha]
                dates[source_id] = when
        return snapshot, dates, unchecked

    def summary(self) -> dict[str, Any]:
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
            return {**out, "state": "no_baseline", "counts": {"added": 0, "edited": 0, "removed": 0}, "records": [], "sources": [], "truncated": False}
        base_seq, since, old = base
        records = []
        for row in self._store.changes_since(base_seq):
            change = _change(row["existed"], row["exists"])
            if change is None or row["same"]:
                continue  # created and removed again in between, or changed and changed back: nothing differs from what the owner saw
            records.append({"id": row["id"], "domain": row["domain"], "change": change, "title": " ".join(row["title"].split())[:200], "at": row["at"]})
        sources = []
        for source_id in sorted(set(old) | set(snapshot)):
            source_type = (snapshot.get(source_id) or old[source_id])[0]
            if source_type in unchecked:
                continue
            change = _change(source_id in old, source_id in snapshot)
            if change == "edited" and old[source_id][1] == snapshot[source_id][1]:
                continue
            item = {"source_id": source_id, "source_type": source_type, "change": change}
            if dates.get(source_id):
                item["dated"] = dates[source_id]
            sources.append(item)
        counts = {k: sum(1 for x in records + sources if x["change"] == k) for k in ("added", "edited", "removed")}
        records.sort(key=lambda r: (r["at"], r["id"]), reverse=True)
        state = "changes" if records or sources else "no_changes"
        truncated = len(records) > MAX_ITEMS or len(sources) > MAX_ITEMS
        return {**out, "state": state, "since": since, "counts": counts, "records": records[:MAX_ITEMS], "sources": sources[:MAX_ITEMS], "truncated": truncated}

    def seen(self, through_seq: int, sources_digest: str) -> dict[str, Any]:
        """Advance the baseline to what the owner was shown. A position or digest that is not the current one means something changed since the
        summary was read: refused as a conflict (read again), never advanced past a change the owner has not seen."""
        snapshot, _, unchecked = self._snapshot()
        if through_seq != self._store.latest_seq() or sources_digest != _digest(snapshot):
            raise CoreError("conflict")
        previous = self._store.baseline(OWNER)
        kept = {} if previous is None else {k: v for k, v in previous[2].items() if v[0] in unchecked}  # an unchecked source keeps its old baseline
        self._store.set_baseline(OWNER, through_seq, {**kept, **snapshot})
        return self.summary()
