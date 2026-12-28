"""The owner's actions and a device's sync, as one facade for the API (Stages 5 and 6).

It owns no rule: the Action Gateway decides approval, idempotency, undo and audit; the sync service applies a device's queue; this class only turns their results into the contract's shapes and fixes the
ORIGIN of everything that comes through the API to the owner's own request (a signed owner client). Content (a page, a message, a document) has no way to reach this class: it can only call the gateway
itself with the `untrusted_content` origin, which the gateway refuses.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from hashlib import sha256
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .action_plan import PLAN_ID, check_plan, plan_id, preview
from .actions import ActionGateway, Outcome, run_workflow
from .approval_queue import ApprovalQueue
from .booking_workflow import BookingWorkflow
from .bulk import BulkOperations
from .devices import DeviceDirectory, DeviceError
from .errors import CoreError
from .legacy_projects import prepare_checked_legacy_case, prepare_checked_legacy_projects
from .records import LOCAL_EDIT_DOMAINS
from .recordstore import RecordStore, StoreError
from .sync import CACHEABLE_DOMAINS, QueuedOp, SyncService, cache_directive, cache_policy, directive_record
from .watchers import Notification, calendar_conflicts, record_duplicates


def _line(text: str) -> str:
    return " ".join(text.split())[:200]


def _outcome(o: Outcome) -> dict[str, Any]:
    return {
        "status": o.status,
        "code": o.code,
        "action_id": o.action_id,
        "result": {k: v for k, v in o.result.items() if k != "_undo_link"} if o.result is not None else None,
        "approval_id": o.approval_id,
        "category": o.category,
        "exact_payload": o.exact_payload,
        **({"approval_expires_at": o.approval_expires_at} if o.approval_expires_at is not None else {}),
    }


_PLAN_DETAILS = frozenset(
    {"", "invalid_workflow", "workflow_plan_changed", "workflow_running", "workflow_owner_unavailable", "workflow_state_unavailable", "workflow_step_undone"}
)
RECORD_PAGE_SIZE = 500
_RECORD_CURSOR = re.compile(r"(0|[1-9][0-9]{0,8}):([0-9a-f]{20})\Z")
DEFAULT_EVENT = timedelta(hours=1)  # an event with no end is treated as an hour long
PAPERWORK_LOOKAHEAD_DAYS = 7
HOME_ATTENTION_LIMIT = 50


def _moment(text: str) -> datetime | None:
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else None  # a time without an offset (written before UC-L21) names no moment: skipped, never read as UTC


def _calendar_spans(calendar: list[tuple[str, str, dict[str, Any]]]) -> list[tuple[str, datetime, datetime]]:
    """Calendar records with a usable start, as (id, start, end); an event with no end lasts DEFAULT_EVENT."""
    events: list[tuple[str, datetime, datetime]] = []
    for record_id, _title, fields in calendar:
        start = _moment(fields.get("starts", ""))
        if start is None:
            continue
        end_text = fields.get("ends", "").strip()
        end = _moment(end_text) if end_text else start + DEFAULT_EVENT
        if end is not None and end > start:
            events.append((record_id, start, end))
    return events


def _attention_row(n: Any, titles: dict[str, str]) -> dict[str, Any]:
    first = n.dedupe_key.split(":")[1]
    verb = "overlaps" if n.kind == "calendar_conflict" else "may be the same as"
    return {
        "kind": n.kind,
        "record_id": n.record_id,
        "title": _line(f"“{titles.get(first, '')}” {verb} “{titles.get(n.record_id, '')}”"),
        "priority": n.priority,
        "key": n.dedupe_key,
        "area": (n.suggested_action or "").split(".", 1)[0],
    }


_REPORT_CODES = frozenset({"", "workflow_plan_changed", "workflow_running", "workflow_state_unavailable", "workflow_step_undone", "bad_time_range"})


def _recipe_steps(request: dict[str, Any], token: str, title: str, start: Any, primary: str) -> list[tuple[str, dict[str, Any]]]:
    """The local actions of one owner-chosen recipe: the event or trip, and its note."""
    field_set = {"starts": start, "ends": request["ends"]}
    if primary == "trip":
        field_set["journey_status"] = "planned"
    area = "travel" if primary == "trip" else "calendar"
    return [
        (area + ".create", {"id": ("trip-" if primary == "trip" else "event-") + token, "title": title, "date": start, "fields": field_set}),
        ("notes.create", {"id": "note-" + token, "title": title, "date": start, "fields": {"text": request["note"].strip()}}),
    ]


def _follow_up_step(request: dict[str, Any], token: str, title: str) -> tuple[str, dict[str, Any]] | None:
    follow_up = request.get("follow_up_on")
    if follow_up is None:
        return None
    try:
        if date.fromisoformat(follow_up).isoformat() != follow_up:
            raise ValueError
    except (TypeError, ValueError):
        raise CoreError("invalid_request") from None
    return (
        "commitments.create",
        {"id": "commitment-" + token, "title": title, "date": follow_up, "fields": {"person": "Me", "due_on": follow_up, "status": "open"}},
    )


def _local_names(gateway: Any) -> set[str]:
    return {spec.name for spec in gateway.specs() if spec.connector is None and spec.effects == frozenset({"local_reversible"})}


class Operations:
    """Facade that routes the owner's operations, approvals, bulk actions, devices and receipts to their services."""

    def __init__(
        self,
        gateway: ActionGateway,
        sync: SyncService,
        store: RecordStore | None = None,
        storage_alerts: Callable[[], list[Notification]] | None = None,
        connector_binding: Callable[[str], str | None] = lambda _: None,
        travel_quote: Callable[[str], dict[str, Any]] = lambda _: {"status": "unavailable"},
    ) -> None:
        self._gateway, self._sync, self._store, self._storage_alerts = gateway, sync, store, storage_alerts
        self._bulk = None if store is None else BulkOperations(gateway, store, gateway.clock)
        self._approval_queue = None if store is None else ApprovalQueue(gateway, store, connector_binding)
        self._booking_workflow = BookingWorkflow(gateway, lambda: connector_binding("travel"), travel_quote)

    def records(self, domain: str, cursor: str | None = None) -> dict[str, Any]:
        """Owner records with an explicit page boundary; a changed snapshot cannot silently drop or repeat items."""
        if self._store is None or domain not in LOCAL_EDIT_DOMAINS:
            raise CoreError("not_found")
        offset, expected = 0, None
        if cursor is not None:
            match = _RECORD_CURSOR.fullmatch(cursor)
            if match is None:
                raise CoreError("invalid_request")
            offset, expected = int(match[1]), match[2]
            if offset % RECORD_PAGE_SIZE:
                raise CoreError("invalid_request")
        try:
            total, revision, rows = self._store.page(domain, offset=offset, limit=RECORD_PAGE_SIZE, expected_revision=expected)
        except StoreError as error:
            raise CoreError(error.code) from None
        return {
            "records": [
                {"id": s.record.record_id, "title": _line(s.record.title), "date": s.record.date, "version": s.version, "fields": dict(s.record.fields)}
                for s in rows
            ],
            "offset": offset,
            "total": total,
            "next_cursor": f"{offset + RECORD_PAGE_SIZE}:{revision}" if offset + len(rows) < total else None,
            "previous_cursor": (f"{max(0, offset - RECORD_PAGE_SIZE)}:{revision}" if offset else None),
        }

    def _storage_items(self) -> list[dict[str, Any]]:
        return [
            {"kind": n.kind, "record_id": n.record_id, "title": "", "priority": n.priority, "key": n.dedupe_key}
            for n in (self._storage_alerts() if self._storage_alerts is not None else [])
        ]

    def _owned_records(self) -> tuple[dict[str, str], dict[str, list[tuple[str, str, dict[str, Any]]]]]:
        """Titles by record id, and each attention domain's records as (id, title, fields)."""
        titles: dict[str, str] = {}
        own: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
        for domain in ("calendar", "contacts"):
            own[domain] = [
                (s.record.record_id, s.record.title, dict(s.record.fields)) for s in (self._store.in_domain(domain) if self._store is not None else [])
            ]
            titles.update({rid: title for rid, title, _ in own[domain]})
        return titles, own

    def attention(self) -> dict[str, Any]:
        """What needs the owner's attention, by code, from the owner's own records: calendar events whose times overlap, and contacts or events that
        look like one thing recorded twice (UC-L23; reported, never merged). Records without a usable start are skipped, never guessed. A pair of
        events that is a likely duplicate is reported as that, not also as an overlap. First, when the disk is low or critical on space, one
        content-free storage item (its kind and level only, no title; UC-044, UC-L24): the app says it in words and shows the storage view."""
        storage = self._storage_items()
        if self._store is None:
            return {"items": storage[:HOME_ATTENTION_LIMIT], "more": len(storage) > HOME_ATTENTION_LIMIT}
        titles, own = self._owned_records()
        events = _calendar_spans(own["calendar"])
        limit = HOME_ATTENTION_LIMIT + 1
        duplicates = [n for domain in ("calendar", "contacts") for n in record_duplicates(domain, own[domain], limit=limit)]
        twice = {tuple(n.dedupe_key.split(":")[1:]) for n in duplicates}
        overlaps = calendar_conflicts(events, limit=limit)
        found = [n for n in overlaps if tuple(n.dedupe_key.split(":")[1:]) not in twice] + duplicates
        more = len(overlaps) == limit or len(storage) + len(found) > HOME_ATTENTION_LIMIT
        items = storage[:HOME_ATTENTION_LIMIT]
        for n in found[: HOME_ATTENTION_LIMIT - len(items)]:
            items.append(_attention_row(n, titles))
        return {"items": items, "more": more}

    def paperwork_deadlines(self, today: date) -> dict[str, int] | None:
        """Counts only, across all local pages. Dates are as entered; no deadline is inferred."""
        if self._store is None:
            return None
        counts = {"overdue": 0, "today": 0, "next_seven_days": 0}
        dated = ((item.record.fields, name) for item in self._store.in_domain("admin") for name in ("due_on", "renewal_on"))
        for fields, name in dated:
            raw = fields.get(name, "")
            if fields.get("status") != "open" or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
                continue
            try:
                days = (date.fromisoformat(raw) - today).days
            except ValueError:
                continue
            if days < 0:
                counts["overdue"] += 1
            elif days == 0:
                counts["today"] += 1
            elif days <= PAPERWORK_LOOKAHEAD_DAYS:
                counts["next_seven_days"] += 1
        return counts

    def copy_legacy_project_group(
        self,
        payload: dict[str, Any],
        key: str,
        *,
        owner_active: Callable[[], bool],
        library_case: bool = False,
    ) -> dict[str, Any]:
        """Copy a group of legacy projects or library cases into the current store, if the owner is active."""
        if not owner_active():
            raise CoreError("forbidden")
        prepare = prepare_checked_legacy_case if library_case else prepare_checked_legacy_projects
        checked = prepare(payload, owner_active=owner_active)
        if not owner_active():
            raise CoreError("forbidden")
        return self.act("projects.import_legacy", checked, key, None, owner_active=owner_active)

    def act(
        self, action: str, payload: dict[str, Any], idempotency_key: str, approval_id: str | None, *, owner_active: Callable[[], bool] = lambda: True
    ) -> dict[str, Any]:
        """Run an action through the gateway, bound to an approval when one is given and checked as still usable."""
        queue = self._approval_queue
        scope = queue.binding(action) if queue is not None else None
        check = None if queue is None or approval_id is None else lambda: queue.may_use(approval_id, require_draft=bool(scope))

        def dispatch_allowed() -> bool:
            return owner_active() and (queue is None or queue.binding(action) == scope)

        result = self._gateway.propose(
            action,
            payload,
            origin="owner_request",
            idempotency_key=idempotency_key,
            approval_id=approval_id,
            precondition=check,
            dispatch_condition=dispatch_allowed,
        )
        if queue is not None:
            if approval_id is not None and self._gateway.pending_approval(approval_id) is None:
                queue.prune(approval_id)
            if result.status == "needs_approval" and not queue.capture(action, result, scope):
                self._gateway.decline(result.approval_id or "", by_owner=True)
                result = Outcome("refused", "approval_queue_unavailable")
        return _outcome(result)

    def approval_history(self, query: str, cursor: str | None = None) -> dict[str, Any]:
        """Return the history of approvals that match the query, one page at a time."""
        return self._gateway.approval_history(query, cursor=cursor)

    def pending_approvals(self, cursor: str | None = None) -> dict[str, Any]:
        """Return one page of approvals still waiting for the owner, or an empty page when there is no queue."""
        return self._approval_queue.list(cursor) if self._approval_queue is not None else {"items": [], "truncated": False}

    def review_approval(self, approval_id: str) -> dict[str, Any]:
        """Return the review of one approval, raising a not-found error when it is unknown."""
        review = self._approval_queue.review(approval_id) if self._approval_queue is not None else None
        if review is None:
            raise CoreError("not_found")
        name, result = review
        return {"action": name, "outcome": _outcome(result)}

    def sweep_approval_previews(self) -> None:
        """Remove expired approval previews when the approval queue says a sweep is due."""
        if self._approval_queue is not None:
            self._approval_queue.prune_if_due()

    def travel_workflow(self, request: dict[str, Any], *, apply: bool, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Prepare or apply a travel booking request, depending on the apply flag, for the active owner."""
        workflow = self._booking_workflow.apply if apply else self._booking_workflow.prepare
        return workflow(request, owner_active=owner_active)

    def stop_preparation(self, request_key: str, *, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Stop a booking preparation that is in progress, identified by its request key."""
        if self._store is None:
            raise CoreError("not_found")
        key = sha256(("preparation-" + request_key).encode()).hexdigest()
        return {"status": self._gateway.stop_running_workflow(key, owner_active=owner_active)}

    def save_preparation(self, request: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """One owner-chosen recipe. Never accepts action names, recipients, links, approvals or credentials."""
        if self._store is None:
            raise CoreError("not_found")
        key = "preparation-" + request["request_key"]
        token = sha256(key.encode()).hexdigest()[:24]
        title, start = request["title"].strip(), request["starts"]
        note = request["note"].strip()
        if not title or not note or _moment(start) is None:
            raise CoreError("invalid_request")
        primary = request.get("recipe", "event")
        if primary not in ("event", "trip"):
            raise CoreError("invalid_request")
        steps = _recipe_steps(request, token, title, start, primary)
        follow_up = _follow_up_step(request, token, title)
        if follow_up is not None:
            steps.append(follow_up)
        local = _local_names(self._gateway)
        if not all(name in local for name, _ in steps):
            raise CoreError("not_found")  # a differently configured action must not silently become part of a local recipe
        report = run_workflow(self._gateway, steps, key=key, owner_active=owner_active)
        return {
            "status": report.status,
            "code": report.detail if report.detail in _REPORT_CODES else "other",
            "confirmed": report.completed,
            "reversed": report.compensated,
            "unreversed": report.stuck,
            "uncertain": report.uncertain,
        }

    def plan_preview(self, body: dict[str, Any]) -> dict[str, Any]:
        """UC-030: the planned steps and their effects, checked against the registered actions. Nothing runs."""
        actions = {spec.name: spec for spec in self._gateway.specs()}
        return preview(check_plan(body["steps"], actions), actions)

    def plan_run(self, body: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Run exactly the previewed steps through the Action Gateway. A changed step makes the plan id differ, and nothing runs."""
        actions = {spec.name: spec for spec in self._gateway.specs()}
        steps = check_plan(body["steps"], actions)
        identity = PLAN_ID + plan_id(steps)
        if body["plan_id"] != identity:
            raise CoreError("invalid_request")
        granted = {int(row["step_index"]): row["approval_id"] for row in body.get("approvals") or []}  # the owner's approvals of the exact steps, by step index
        report = run_workflow(self._gateway, steps, key=identity, approvals=granted, owner_active=owner_active)
        approval = None
        if report.approval is not None:
            outcome = report.approval.outcome
            approval = {"step_index": report.approval.step_index, "approval_id": outcome.approval_id or ""}
            if outcome.approval_expires_at is not None:
                approval["expires_at"] = outcome.approval_expires_at
        return {
            "plan_id": identity,
            "status": report.status,
            "detail": "approval_required"
            if approval is not None
            else report.detail
            if report.detail in _PLAN_DETAILS
            else ("" if not report.detail else "other"),
            "completed": list(report.completed),
            "compensated": list(report.compensated),
            "stuck": list(report.stuck),
            "uncertain": list(report.uncertain),
            **({"approval": approval} if approval is not None else {}),
        }

    def approve(self, approval_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Approve a pending action for the owner, if the owner is still active, and return the outcome."""
        queue = self._approval_queue

        def current() -> bool:
            return owner_active() and (queue is None or queue.may_use(approval_id)) and owner_active()

        # Recheck the exact review and connector along with the owner at the durable grant.
        return {"granted": self._gateway.grant(approval_id, by_owner=True, owner_active=current)}

    def decline(self, approval_id: str) -> dict[str, Any]:
        """Decline a pending approval and remove it from the queue."""
        declined = self._gateway.decline(approval_id, by_owner=True)
        if declined and self._approval_queue is not None:
            self._approval_queue.prune(approval_id)
        return {"granted": False, "declined": declined}

    def undo(self, action_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Undo a completed action, if the owner is still active, and return the outcome."""
        return _outcome(self._gateway.undo(action_id, owner_active=owner_active))

    def bulk_preview(self, request: dict[str, Any], *, owner: str | None = None) -> dict[str, Any]:
        """UC-035: what a bulk change would do, item by item, with the exact count; nothing is written."""
        if self._bulk is None:
            raise CoreError("not_found")
        return self._bulk.preview(request, owner=owner)

    def bulk_execute(
        self, preview_id: str, set_digest: str, count: int, *, owner: str | None = None, owner_active: Callable[[], bool] = lambda: True
    ) -> dict[str, Any]:
        """Execute a previewed bulk action after checking its digest and count, and return the result."""
        if self._bulk is None:
            raise CoreError("not_found")
        return self._bulk.execute(preview_id, set_digest, count, owner=owner, owner_active=owner_active)

    def bulk_status(self, bulk_id: str) -> dict[str, Any]:
        """Return the status of a bulk action by its identifier."""
        if self._bulk is None:
            raise CoreError("not_found")
        return self._bulk.status(bulk_id)

    def bulk_undo(self, bulk_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Undo a bulk action by its identifier, if the owner is still active."""
        if self._bulk is None:
            raise CoreError("not_found")
        return self._bulk.undo(bulk_id, owner_active=owner_active)

    def reversible_policy(self, allowed: bool | None = None) -> dict[str, bool]:
        """Read or set whether reversible actions are allowed, and return the current policy."""
        return self._gateway.reversible_policy(allowed)

    def receipts(self) -> dict[str, Any]:
        """The owner's executed actions and what can be undone, from the durable journal and receipts (UC-015, UC-L13; ATLAS-ACT-019)."""
        return {"receipts": self._gateway.receipts()}

    def receipt_page(self, cursor: str | None = None, action_id: str | None = None) -> dict[str, Any]:
        """Return one page of action receipts, optionally limited to one action."""
        return self._gateway.receipt_page(cursor=cursor, action_id=action_id)

    def sync(self, device_id: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
        """Apply queued operations sent by a device, in order, and return the result of each."""
        queue = [QueuedOp(o["op_id"], o["name"], o["payload"]) for o in ops]
        results = [{"op_id": r.op_id, "status": r.status, "code": r.code, "current_version": r.current_version} for r in self._sync.apply(device_id, queue)]
        return {
            "results": results,
            "cache": self._sync.device_cache(device_id, self._gateway.clock()),
        }  # UC-L16: ruled after the operations, so a revoke meanwhile is seen


class DeviceOperations:
    """Device pairing and revocation for the API. Every refusal is the same user-safe error as everywhere else; a pairing guess learns nothing."""

    def __init__(
        self,
        directory: DeviceDirectory,
        identity_public_key: Ed25519PublicKey,
        sign_reply: Callable[[bytes], bytes] | None = None,
    ) -> None:
        self._directory, self._core_key = directory, identity_public_key
        self._sign_reply = sign_reply
        self.relay_certificate_sha256: str | None = None  # set by the launcher when the relay uses Atlas's own certificate

    def authenticate_reply(self, message: bytes) -> tuple[str, str] | None:
        """Return the core's public key and a signature over the message, or None when signing is not set up."""
        if self._sign_reply is None:
            return None
        return base64.b64encode(self._core_key.public_bytes_raw()).decode(), base64.b64encode(self._sign_reply(message)).decode()

    def is_paired_owner_device(self, device_id: str) -> bool:
        """PAIR-OWNER: whether the device is the owner's enrolled, unrevoked paired device."""
        return self._directory.is_paired_owner_device(device_id)

    def offer(self, by_client: str) -> dict[str, Any]:
        """Open a pairing offer for a client and return it, raising a core error if the device directory refuses."""
        try:
            o = self._directory.open_offer(by_client)
        except DeviceError:
            raise CoreError("forbidden") from None
        offer = {"code": o.code, "core_fingerprint": o.core_fingerprint, "expires_at": o.expires_at.isoformat()}
        if self.relay_certificate_sha256 is not None:
            offer["tls_certificate_sha256"] = self.relay_certificate_sha256
        return offer

    def pair(self, body: dict[str, Any]) -> dict[str, Any]:
        """Pair a device from the request body by checking its public key and pairing code, and return the proof."""
        try:
            device_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(body["public_key"], validate=True))
            proof = self._directory.pair(body["code"], body["device_id"], body["label"], device_key, body["nonce"])
        except (DeviceError, ValueError):
            raise CoreError("forbidden") from None  # the same answer for a wrong code, an expired offer, a spent one or a malformed key
        return {"core_public_key": base64.b64encode(self._core_key.public_bytes_raw()).decode(), "proof": base64.b64encode(proof).decode()}

    def listing(self) -> dict[str, Any]:
        """Return the paired devices as a dictionary."""
        return {
            "devices": [
                {
                    "device_id": d["device_id"],
                    "label": d["label"] or "",
                    "paired_at": d["paired_at"],
                    "revoked": d["revoked"],
                    "revoked_at": d["revoked_at"],
                    "last_ok_at": d["last_ok_at"],
                    "state": d["state"],
                }
                for d in self._directory.devices()
            ]
        }

    def revoke(self, by_client: str, device_id: str) -> dict[str, Any]:
        """Revoke a paired device for a client, translating device-directory errors into core errors."""
        try:
            self._directory.revoke(by_client, device_id)
        except DeviceError as error:
            raise CoreError("not_found" if error.code == "unknown_device" else "forbidden") from None
        # UC-L16: the ruling on the revoked device's cache: purge. The device itself learns it from the signed refusal of its next request.
        ruling = cache_directive(cache_policy(CACHEABLE_DOMAINS), known=True, active=False)
        return {"revoked": True, "cache": directive_record(ruling, None)}
