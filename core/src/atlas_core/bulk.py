"""Bulk changes to the owner's own records, previewed first and bound to exactly what was previewed (UC-035; PRD 4.4).

* **Preview first.** A bulk change (archive many records, rename many titles with one literal find-and-replace, or set one field to one value on
  many records) is first PREVIEWED: every record it would change is listed with its version and its exact before and after, with the exact count,
  and every selected record it would NOT change is listed with a code (`not_found`, `no_change`, `invalid`). Nothing is written by a preview.
* **Bound to the previewed set.** The preview has an id and a digest of the whole plan (the domain, the kind, the change, and each record's id,
  version and exact payload). Executing names the id, the digest and the count; the Core plans again from the records as they are NOW and runs
  only if that plan has the same digest. A record changed, archived, created or deleted since the preview makes it stale: refused, nothing
  written, and the owner previews again. A preview is single-use and expires.
* **Only reversible, prompt-free changes.** Every item runs through the Action Gateway as the owner's own request, as one ordinary action
  (`<domain>.archive` or `<domain>.edit`) with the version the preview saw. Those are local and reversible, so they never prompt (PRD 4.4); a
  kind whose action would need an approval (sending, spending, irreversible removal, physical security) is not offered in bulk at all.
* **Honest per-item outcome.** Each item reports its own outcome and code; the run is `done` only when every item is, `partial` when some are,
  and `failed` when none are.
* **Bulk undo, each item exactly once.** The run is kept in the encrypted edits store, so it can be undone after a restart. Undo takes every item
  back in reverse order through the gateway's own undo; an item already undone on its own is reported `already_undone` and never restored twice;
  a run undone completely refuses a second undo.

Nothing here logs or returns content beyond what the owner's own client is shown for its own records.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .actions import ActionGateway
from .errors import CoreError
from .records import _schema
from .recordstore import RecordStore, StoreError

KINDS = frozenset({"archive", "rename", "set_field"})
DOMAINS = frozenset({"calendar", "contacts", "notes", "travel", "inventory", "admin", "projects", "commitments"})
MAX_ITEMS = 200
PREVIEW_TTL = timedelta(minutes=10)
MAX_TITLE = 200


@dataclass
class _Preview:
    request: dict[str, Any]
    digest: str
    count: int
    expires_at: datetime
    owner: str | None = None
    used: bool = False


MAX_SHOWN = 500  # the longest value the BulkPreview contract carries; a longer or multi-line value is never shortened or reflowed
_UNSHOWABLE = re.compile(r"[\x00-\x1f]")


def _showable(text: str) -> bool:
    return len(text) <= MAX_SHOWN and _UNSHOWABLE.search(text) is None


def _journal_key(preview_id: str, index: int) -> str:
    return f"bulk-{preview_id}-{index}"  # the gateway's idempotency key for one item: its receipt names the action the item became


def _digest(plan: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class BulkOperations:
    """Bulk operations that preview, run and undo a set of gated actions together."""

    def __init__(self, gateway: ActionGateway, store: RecordStore, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._gateway, self._store, self._clock, self._lock = gateway, store, clock, threading.Lock()
        self._previews: dict[str, _Preview] = {}

    # -- planning -------------------------------------------------------------------------------------------------------------------------------
    def _check_request(self, request: dict[str, Any]) -> None:
        domain, kind = request["domain"], request["kind"]
        if domain not in DOMAINS or kind not in KINDS or not 1 <= len(request["ids"]) <= MAX_ITEMS or len(set(request["ids"])) != len(request["ids"]):
            raise CoreError("invalid_request")
        if kind == "rename" and not 1 <= len(request.get("find", "")) <= MAX_TITLE:
            raise CoreError("invalid_request")  # an empty find would insert the replacement between every character
        if kind == "set_field":
            schema = _schema()[domain]
            if request["field"] not in schema["fields"] or request["field"] in schema.get("times", ()):
                raise CoreError("invalid_request")  # a time is moved one event at a time, where its offset and range are checked with the owner
        action = f"{domain}.{'archive' if kind == 'archive' else 'edit'}"
        spec = next((s for s in self._gateway.specs() if s.name == action), None)
        if spec is None or spec.category is not None or spec.undo is None or spec.connector is not None or spec.effects != frozenset({"local_reversible"}):
            raise CoreError("not_found")  # never offered in bulk: an action that would prompt or cannot be undone

    def _plan(self, request: dict[str, Any]) -> dict[str, Any]:
        """What the change would do to the records as they are now: the affected items in the order given, and the selected records it leaves alone."""
        domain, kind = request["domain"], request["kind"]
        items, untouched = [], []
        for record_id in request["ids"]:
            try:
                stored = self._store.get(record_id)
            except StoreError:
                untouched.append({"id": record_id, "code": "not_found"})
                continue
            if stored.record.domain != domain:
                untouched.append({"id": record_id, "code": "not_found"})  # another domain's record is not part of this change
                continue
            title = stored.record.title
            payload: dict[str, Any] = {"id": record_id, "expected_version": stored.version}
            before: str | None = None
            after: str | None = None
            if kind == "rename":
                before, after = title, title.replace(request["find"], request["replace"])
                if after == before:
                    untouched.append({"id": record_id, "code": "no_change"})
                    continue
                if not after.strip() or len(after) > MAX_TITLE:
                    untouched.append({"id": record_id, "code": "invalid"})
                    continue
                payload["title"] = after
            elif kind == "set_field":
                field = request["field"]
                before, after = stored.record.fields.get(field, ""), request["value"]
                if after == before:
                    untouched.append({"id": record_id, "code": "no_change"})
                    continue
                if not after.strip() and field in _schema()[domain]["required"]:
                    untouched.append({"id": record_id, "code": "invalid"})
                    continue
                payload["fields"] = {field: after}
            if not all(_showable(value) for value in (title, before, after) if value is not None):
                untouched.append({"id": record_id, "code": "invalid"})  # shown exactly or not at all: never shortened for the preview
                continue
            items.append({"id": record_id, "version": stored.version, "title": title, "before": before, "after": after, "payload": payload})
        return {"domain": domain, "kind": kind, "items": items, "not_affected": untouched}

    # -- the three steps ------------------------------------------------------------------------------------------------------------------------
    def preview(self, request: dict[str, Any], *, owner: str | None = None) -> dict[str, Any]:
        """Preview a bulk request by checking it and building its plan without running anything."""
        self._check_request(request)
        plan = self._plan(request)
        digest, now = _digest(plan), self._clock()
        preview_id = secrets.token_hex(8)
        with self._lock:
            self._previews = {k: p for k, p in self._previews.items() if p.expires_at >= now and not p.used}  # nothing stale is kept
            self._previews[preview_id] = _Preview(dict(request), digest, len(plan["items"]), now + PREVIEW_TTL, owner=owner)
        return {
            "preview_id": preview_id,
            "domain": plan["domain"],
            "kind": plan["kind"],
            **({"field": request["field"]} if plan["kind"] == "set_field" else {}),
            "count": len(plan["items"]),
            "items": [
                {
                    "id": i["id"],
                    "version": i["version"],
                    "title": i["title"],
                    "before": i["before"],
                    "after": i["after"],
                }
                for i in plan["items"]
            ],
            "not_affected": plan["not_affected"],
            "set_digest": digest,
            "expires_at": (now + PREVIEW_TTL).isoformat(),
        }

    def execute(
        self, preview_id: str, set_digest: str, count: int, *, owner: str | None = None, owner_active: Callable[[], bool] = lambda: True
    ) -> dict[str, Any]:
        """Run a bulk request, record each step's result and return the bulk outcome."""
        now = self._clock()
        with self._lock:
            preview = self._previews.get(preview_id)
            if not owner_active():
                raise CoreError("forbidden")
            if preview is not None and preview.owner != owner:
                return self._refused("unknown_preview")
            refusal = self._refusal(preview, now, set_digest, count)
            if refusal is not None or preview is None:
                return self._refused(refusal or "unknown_preview")
            plan = self._plan(preview.request)
            if _digest(plan) != preview.digest:
                return self._refused("preview_stale")  # the records changed since the preview: nothing runs, the owner previews again
            action = f"{plan['domain']}.{'archive' if plan['kind'] == 'archive' else 'edit'}"
            bulk_id = preview_id  # the owner already knows the recovery reference even if the response is lost
            # The journal is written BEFORE the first effect: every planned item with its idempotency key. If the receipt cannot be written, nothing runs.
            journal = [[item["id"], _journal_key(preview_id, index)] for index, item in enumerate(plan["items"])]
            try:
                self._store.put_bulk(bulk_id, journal)
            except StoreError:
                return self._refused("journal_unavailable")
            results = self._run_items(plan["items"], action, preview_id, preview.expires_at, owner_active)
        done = sum(1 for r in results if r["status"] == "done" and r["action_id"])
        status = "done" if done == len(results) else ("partial" if done else "failed")
        return {"status": status, "code": "", "bulk_id": bulk_id, "count": len(results), "done": done, "items": results}

    def _run_items(
        self,
        items: list[dict[str, Any]],
        action: str,
        preview_id: str,
        expires_at: datetime,
        owner_active: Callable[[], bool],
    ) -> list[dict[str, Any]]:
        """Propose each planned item in order; items not reached before the owner or the preview ends are refused, not run."""

        def live() -> bool:
            return owner_active() and self._clock() < expires_at

        results = []
        for index, item in enumerate(items):
            if not live():
                results.append({"id": item["id"], "status": "refused", "code": "approval_state_changed", "action_id": None})
                continue
            outcome = self._gateway.propose(
                action, item["payload"], origin="owner_request", idempotency_key=_journal_key(preview_id, index), dispatch_condition=live
            )
            results.append({"id": item["id"], "status": outcome.status, "code": outcome.code, "action_id": outcome.action_id})
        return results

    def _confirmed(self, journal: list[list[str]]) -> list[tuple[str, str]]:
        """(record id, action id) of every item that the gateway's durable receipts show as done, in journal order. Read from the gateway's own
        journal, so an item that ran is found even when the bulk receipt was never completed. A journal entry without a key is an older run whose
        second value is already the action id."""
        receipts = {r["idempotency_key"]: r for r in self._gateway.receipts(limit=sys.maxsize)}
        found = []
        for record_id, key in journal:
            if not key.startswith("bulk-"):
                found.append((record_id, key))
                continue
            receipt = receipts.get(key)
            if receipt is not None and receipt["status"] == "done" and receipt["action_id"]:
                found.append((record_id, receipt["action_id"]))
        return found

    def status(self, bulk_id: str) -> dict[str, Any]:
        """Read only the durable journal and the gateway's receipts; no missing outcome is inferred from the current records."""
        with self._lock:
            run = self._store.bulk(bulk_id)
            if run is None:
                return {"status": "unknown", "bulk_id": bulk_id, "confirmed_ids": [], "undo_available": False}
            journal, undone = run
            done = self._confirmed(journal)
            return {"status": "recorded", "bulk_id": bulk_id, "confirmed_ids": [record for record, _ in done], "undo_available": bool(done) and not undone}

    def undo(self, bulk_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Undo a finished bulk operation by its ID, reversing the steps that succeeded."""
        with self._lock:
            if not owner_active():
                raise CoreError("forbidden")
            run = self._store.bulk(bulk_id)
            if run is None:
                return {"status": "refused", "code": "unknown_bulk", "bulk_id": bulk_id, "items": []}
            journal, undone = run
            if undone:
                return {"status": "refused", "code": "already_undone", "bulk_id": bulk_id, "items": []}
            results = []
            for record_id, action_id in reversed(self._confirmed(journal)):
                if not owner_active():
                    results.append({"id": record_id, "status": "failed", "code": "approval_state_changed"})
                    continue
                outcome = self._gateway.undo(action_id, owner_active=owner_active)
                if outcome.status == "done":
                    results.append({"id": record_id, "status": "undone", "code": ""})
                elif outcome.code == "already_undone":
                    results.append({"id": record_id, "status": "already_undone", "code": "already_undone"})  # taken back on its own before: never twice
                else:
                    results.append({"id": record_id, "status": "failed", "code": outcome.code or "undo_failed"})
            failed = sum(1 for r in results if r["status"] == "failed")
            if not failed:
                self._store.mark_bulk_undone(bulk_id)
        restored = sum(1 for r in results if r["status"] != "failed")
        status = "done" if not failed else ("partial" if restored else "failed")
        return {"status": status, "code": "", "bulk_id": bulk_id, "items": results}

    @staticmethod
    def _refusal(preview: _Preview | None, now: datetime, set_digest: str, count: int) -> str | None:
        if preview is None:
            return "unknown_preview"
        if preview.used:
            return "preview_used"
        preview.used = True  # single-use: whatever happens next, this preview never runs again
        if preview.expires_at <= now:
            return "preview_expired"
        if (set_digest, count) != (preview.digest, preview.count):
            return "preview_mismatch"  # the client asks for something other than what it was shown
        if preview.count == 0:
            return "nothing_to_change"
        return None

    @staticmethod
    def _refused(code: str) -> dict[str, Any]:
        return {"status": "refused", "code": code, "bulk_id": None, "count": 0, "done": 0, "items": []}
