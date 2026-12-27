"""Owner-only recovery of exact consequential drafts; never an auto-run queue."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from .actions import ActionGateway, Outcome, binding_of
from .errors import CoreError
from .recordstore import RecordStore

_CAP = 64
_VISIBLE = 30


class ApprovalQueue:
    """Queue of pending approvals, kept in step with the gateway and the approval drafts store."""

    def __init__(self, gateway: ActionGateway, store: RecordStore, connector_binding: Callable[[str], str | None]) -> None:
        self._gateway, self._store, self._binding = gateway, store, connector_binding
        self._next_prune = 0.0

    def binding(self, action: str) -> str | None:
        """Return the binding hash for an action name, or None when the action is unknown."""
        spec = next((s for s in self._gateway.specs() if s.name == action), None)
        if spec is None:
            return None
        return "" if spec.connector is None else self._binding(spec.connector)

    def _now(self) -> str:
        return self._gateway.clock().astimezone(UTC).isoformat(timespec="microseconds")

    def prune(self, approval_id: str | None = None) -> None:
        """Remove stale approval drafts, either all of them or just one approval."""
        self._store.prune_approval_drafts(self._now(), approval_id)

    def prune_if_due(self) -> None:
        """Prune stale approval drafts only if the prune interval has passed."""
        now = monotonic()
        if now >= self._next_prune:
            self._next_prune = now + 60
            self.prune()

    def capture(self, action: str, outcome: Outcome, scope: str | None) -> bool:
        """Store an approval draft from an outcome that needs approval, when it has an exact payload and expiry."""
        if outcome.approval_id is None or outcome.approval_expires_at is None or outcome.exact_payload is None or scope is None:
            return False
        approval = self._gateway.pending_approval(outcome.approval_id)
        if self.binding(action) != scope or approval is None or approval.binding != binding_of(action, outcome.exact_payload):
            return False
        expires = datetime.fromisoformat(outcome.approval_expires_at).astimezone(UTC).isoformat(timespec="microseconds")
        return self._store.save_approval_draft(outcome.approval_id, expires, action, {"payload": outcome.exact_payload, "scope": scope}, self._now(), _CAP)

    def may_use(self, approval_id: str, *, require_draft: bool = False) -> bool:
        """Report whether a stored approval draft exists and is still valid for use."""
        raw = self._store.approval_draft(approval_id)
        if raw is None:
            # An old local approval can still work without a recovery row. A linked service
            # needs the saved binding to the same account; a missing row cannot prove that.
            return not require_draft
        return self.review(approval_id) is not None

    def review(self, approval_id: str) -> tuple[str, Outcome] | None:
        """Return the stored action name and outcome for a pending approval, or None if it is gone."""
        approval = self._gateway.pending_approval(approval_id)
        raw = self._store.approval_draft(approval_id)
        if approval is None or raw is None:
            return None
        action, payload, scope = raw["action"], raw["payload"], raw["scope"]
        if self.binding(action) != scope or approval.binding != binding_of(action, payload):
            return None
        return action, Outcome(
            "needs_approval",
            f"category_{approval.category}",
            approval_id=approval_id,
            category=approval.category,
            exact_payload=payload,
            approval_expires_at=approval.expires_at.isoformat(),
        )

    def list(self, cursor: str | None = None) -> dict[str, Any]:
        """One page of the owner's unexpired approvals, in expiry order. `cursor` is the approval id the previous page ended with; if that approval is no
        longer listed the answer is a conflict, and the owner reads the list again."""
        self.prune()
        available = []
        for approval_id, expires, action in self._store.approval_drafts(self._now()):
            if self.review(approval_id) is not None:
                available.append({"approval_id": approval_id, "action": action, "expires_at": expires})
        if cursor is not None:
            at = next((i for i, row in enumerate(available) if row["approval_id"] == cursor), None)
            if at is None:
                raise CoreError("conflict")
            available = available[at + 1 :]
        shown = available[:_VISIBLE]
        page: dict[str, Any] = {"items": shown, "truncated": len(available) > _VISIBLE}
        if page["truncated"]:
            page["next_cursor"] = shown[-1]["approval_id"]
        return page
