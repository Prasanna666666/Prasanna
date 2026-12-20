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
import secrets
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


def _line(text: str) -> str:
    return " ".join(text.split())[:500]


def _digest(plan: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class BulkOperations:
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
            items.append({"id": record_id, "version": stored.version, "title": title, "before": before, "after": after, "payload": payload})
        return {"domain": domain, "kind": kind, "items": items, "not_affected": untouched}

    # -- the three steps ------------------------------------------------------------------------------------------------------------------------
    def preview(self, request: dict[str, Any], *, owner: str | None = None) -> dict[str, Any]:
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
                    "title": _line(i["title"]),
                    "before": None if i["before"] is None else _line(i["before"]),
                    "after": None if i["after"] is None else _line(i["after"]),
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
            results, done = [], []

            def live() -> bool:
                return owner_active() and self._clock() < preview.expires_at

            for index, item in enumerate(plan["items"]):
                if not live():
                    results.append({"id": item["id"], "status": "refused", "code": "approval_state_changed", "action_id": None})
                    continue
                outcome = self._gateway.propose(
                    action, item["payload"], origin="owner_request", idempotency_key=f"bulk-{preview_id}-{index}", dispatch_condition=live
                )
                results.append({"id": item["id"], "status": outcome.status, "code": outcome.code, "action_id": outcome.action_id})
                if outcome.status == "done" and outcome.action_id:
                    done.append([item["id"], outcome.action_id])
            bulk_id = preview_id  # the owner already knows the recovery reference even if the response is lost
            self._store.put_bulk(bulk_id, done)
        status = "done" if len(done) == len(results) else ("partial" if done else "failed")
        return {"status": status, "code": "", "bulk_id": bulk_id, "count": len(results), "done": len(done), "items": results}

    def status(self, bulk_id: str) -> dict[str, Any]:
        """Read only the durable receipt; no missing outcome is inferred from the current records."""
        with self._lock:
            run = self._store.bulk(bulk_id)
            if run is None:
                return {"status": "unknown", "bulk_id": bulk_id, "confirmed_ids": [], "undo_available": False}
            done, undone = run
            return {"status": "recorded", "bulk_id": bulk_id, "confirmed_ids": [record for record, _ in done], "undo_available": bool(done) and not undone}

    def undo(self, bulk_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        with self._lock:
            if not owner_active():
                raise CoreError("forbidden")
            run = self._store.bulk(bulk_id)
            if run is None:
                return {"status": "refused", "code": "unknown_bulk", "bulk_id": bulk_id, "items": []}
            done, undone = run
            if undone:
                return {"status": "refused", "code": "already_undone", "bulk_id": bulk_id, "items": []}
            results = []
            for record_id, action_id in reversed(done):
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
