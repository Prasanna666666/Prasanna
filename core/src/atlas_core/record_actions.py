"""The standard local actions over the owner's own records, registered with the Action Gateway (Stage 5 and 6).

Calendar, Contacts and Notes changes are local and reversible, so they never prompt (PRD 4.4). Sending an invitation or update outside this device is category 1 and needs the owner's approval. Removing a
record for good is category 3 (no reliable undo) and needs approval. The `outbox` is the platform seam that would actually send something; in this stage it is a recording fake.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .actions import ActionGateway, ActionNotPerformed, ActionSpec
from .errors import CoreError
from .legacy_projects import register_legacy_project_action
from .records import LOCAL_EDIT_DOMAINS, Record
from .recordstore import RESTRICTED_ERASE_DOMAINS, RecordStore, StoreError

Sender = Callable[[dict[str, Any]], dict[str, Any]]
PURGE_EFFECTS = frozenset({"local_irreversible"})
CONVERSATION_ERASE = "conversation.erase"


def register_conversation_erase(gateway: ActionGateway, erase: Callable[[str, Callable[[], bool]], dict[str, Any]]) -> None:
    """Deleting one past question and its answer has no undo, so it is category 3: the approval is single-use and bound to the exact task id.
    The payload holds the id only, so the approval journal and the action audit never carry the question's text."""

    def run(payload: dict[str, Any]) -> dict[str, Any]:
        task_id = payload.get("task_id")
        if set(payload) != {"task_id"} or not isinstance(task_id, str):
            raise ActionNotPerformed("invalid")
        try:
            return erase(task_id, gateway.current_dispatch_authorized)
        except CoreError as refused:
            raise ActionNotPerformed(refused.code) from None  # refused before the transaction was kept: nothing was deleted

    gateway.register(ActionSpec(CONVERSATION_ERASE, PURGE_EFFECTS, run))


def _erase_record(purge: Callable[[str], None]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def run(payload: dict[str, Any]) -> dict[str, Any]:
        purge(payload["id"])
        return {"id": payload["id"]}

    return run


def _erase_restricted(erase: Callable[[str, str], None], domain: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Finance and Health erasure (GDPR Art. 17): one approval-gated `<domain>.erase` per restricted domain. A refusal (unknown or already erased id) changes nothing."""

    def run(payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) != {"id"} or not isinstance(payload["id"], str):
            raise ActionNotPerformed("invalid")
        try:
            erase(domain, payload["id"])
        except StoreError as refused:
            raise ActionNotPerformed(refused.code) from None
        return {"id": payload["id"]}

    return run


def register_record_actions(
    gateway: ActionGateway,
    store: RecordStore,
    outbox: Sender | None = None,
    purge: Callable[[str], None] | None = None,
    erase_restricted: Callable[[str, str], None] | None = None,
) -> None:
    """`purge(record_id)` is the platform's irreversible removal and `outbox` the platform's sender: an action that needs one is registered only if one is given, so a Core without them cannot even propose it.
    `erase_restricted(domain, record_id)` erases a Finance or Health record for good; those `<domain>.erase` actions exist only when it is given."""

    def create(domain: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def run(p: dict[str, Any]) -> dict[str, Any]:
            seq = store.create(Record(p["id"], domain, p["date"], p["title"], p.get("fields", {})))
            return {"id": p["id"], "seq": seq}

        return run

    def undo_change(_payload: dict[str, Any], result: dict[str, Any]) -> None:
        store.undo(result["seq"])

    def undo_change_atomically(_payload: dict[str, Any], result: dict[str, Any], action_id: str) -> None:
        store.undo(result["seq"], receipt=action_id)  # the reversal and the receipt's undone mark are one transaction

    def edit(domain: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def run(p: dict[str, Any]) -> dict[str, Any]:
            seq = store.update(p["id"], p["expected_version"], title=p.get("title"), date=p.get("date"), fields=p.get("fields"), domain=domain)
            return {"id": p["id"], "seq": seq}

        return run

    def soft_delete(domain: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def run(p: dict[str, Any]) -> dict[str, Any]:
            return {"id": p["id"], "seq": store.delete(p["id"], p["expected_version"], domain=domain)}

        return run

    def register_local(name: str, run: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        gateway.register(
            ActionSpec(
                name,
                frozenset({"local_reversible"}),
                run,
                undo_change,
                atomic_undo=undo_change_atomically,
                undo_available=lambda result: store.undo_available(result["seq"]),
            )
        )

    for domain in sorted(LOCAL_EDIT_DOMAINS):
        register_local(f"{domain}.create", create(domain))
        register_local(f"{domain}.edit", edit(domain))
        register_local(f"{domain}.archive", soft_delete(domain))
        if purge is not None:
            gateway.register(ActionSpec(f"{domain}.erase", PURGE_EFFECTS, _erase_record(purge)))
    if erase_restricted is not None:  # `erase_restricted(domain, record_id)`: Finance and Health only, approval-gated like every category 3 action
        for domain in sorted(RESTRICTED_ERASE_DOMAINS):
            gateway.register(ActionSpec(f"{domain}.erase", PURGE_EFFECTS, _erase_restricted(erase_restricted, domain)))
    register_legacy_project_action(gateway, store)
    if outbox is not None:
        gateway.register(ActionSpec("calendar.send_invitation", frozenset({"external_send"}), outbox))


__all__ = ["StoreError", "register_record_actions"]
