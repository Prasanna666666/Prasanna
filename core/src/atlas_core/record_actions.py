"""The standard local actions over the owner's own records, registered with the Action Gateway (Stage 5 and 6).

Calendar, Contacts and Notes changes are local and reversible, so they never prompt (PRD 4.4). Sending an invitation or update outside this device is category 1 and needs the owner's approval. Removing a
record for good is category 3 (no reliable undo) and needs approval. The `outbox` is the platform seam that would actually send something; in this stage it is a recording fake.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .actions import ActionGateway, ActionSpec
from .legacy_projects import register_legacy_project_action
from .records import LOCAL_EDIT_DOMAINS, Record
from .recordstore import RecordStore, StoreError

Sender = Callable[[dict[str, Any]], dict[str, Any]]
PURGE_EFFECTS = frozenset({"local_irreversible"})


def _erase_record(purge: Callable[[str], None]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def run(payload: dict[str, Any]) -> dict[str, Any]:
        purge(payload["id"])
        return {"id": payload["id"]}

    return run


def register_record_actions(gateway: ActionGateway, store: RecordStore, outbox: Sender | None = None, purge: Callable[[str], None] | None = None) -> None:
    """`purge(record_id)` is the platform's irreversible removal and `outbox` the platform's sender: an action that needs one is registered only if one is given, so a Core without them cannot even propose it."""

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
    register_legacy_project_action(gateway, store)
    if outbox is not None:
        gateway.register(ActionSpec("calendar.send_invitation", frozenset({"external_send"}), outbox))


__all__ = ["StoreError", "register_record_actions"]
