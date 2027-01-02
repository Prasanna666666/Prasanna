"""Private, explicitly saved context for the owner's Spaces; suggestions are deterministic local records only."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from .errors import CoreError
from .finance_calc import MONEY_DOMAIN
from .health_calc import HEALTH_DOMAIN
from .recordstore import RecordStore, StoreError
from .service import TaskService
from .tasks import TaskStore

SOURCES = {"investments": MONEY_DOMAIN, "fitness": HEALTH_DOMAIN, "travel": "travel", "projects": "projects"}
RECORD_SPACES = frozenset({"travel", "projects"})
DISCOVERY_LIMIT = 4


def _brief(title: str) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in title).split())[:160] or "Untitled local item"


class Workspace:
    """The workspace that saves, lists, opens, previews and removes items across the task and record stores."""

    def __init__(
        self, tasks: TaskStore, ask: TaskService, records: RecordStore | None, clock: Callable[[], datetime], grant: Callable[[str], str | None]
    ) -> None:
        self.tasks, self.ask, self.records, self.clock, self.grant = tasks, ask, records, clock, grant

    def _record(self, space: str, reference: str, version: int) -> str:
        if space not in RECORD_SPACES or self.records is None:
            raise CoreError("source_denied")
        try:
            row = self.records.get(reference, domain=SOURCES[space])
        except StoreError:
            raise CoreError("not_found") from None
        if row.version != version:
            raise CoreError("conflict")
        return _brief(row.record.title)

    def _answer(self, space: str, reference: str, index: int, fingerprint: str) -> str:
        task = self.tasks.record(reference)
        if task["source_scope"] != [SOURCES[space]]:
            raise CoreError("source_denied")
        passage = self.ask.passage(reference, index)
        evidence = passage["evidence"]
        if evidence["source_type"] != SOURCES[space] or evidence["version_sha256"] != fingerprint or not passage["why"]["checked"]:
            raise CoreError("conflict")
        return _brief(self.tasks.objective(reference))

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        """Save a workspace item for a space from the request body, checking its kind and reference."""
        space, kind, reference = body["space"], body["kind"], body["reference"]
        marker = {"version": body["version"]} if kind == "record" else {"index": body["citation_index"], "sha": body["expected_version"]}
        if kind == "record":
            self._record(space, reference, marker["version"])
        else:
            self._answer(space, reference, marker["index"], marker["sha"])
        serialized = json.dumps(marker, sort_keys=True, separators=(",", ":"))
        identity = "sp-" + hashlib.sha256(json.dumps([space, kind, reference, serialized], separators=(",", ":")).encode()).hexdigest()[:32]
        self.tasks.save_space_item({"item_id": identity, "space": space, "kind": kind, "reference": reference, "marker": serialized}, self.clock())
        return {"item_id": identity, "saved": True}

    def _display(self, row: dict[str, str]) -> dict[str, Any]:
        key, space, kind, reference = row["item_id"], row["space"], row["kind"], row["reference"]
        hidden: dict[str, Any] = {"item_id": key, "kind": kind, "available": False}
        try:
            marker = json.loads(row["marker"])
            if kind == "record":
                title = self._record(space, reference, marker["version"])
                return hidden | {"available": True, "reference": reference, "title": title, "version": marker["version"]}
            title = self._answer(space, reference, marker["index"], marker["sha"])
            return hidden | {"available": True, "reference": reference, "title": title, "citation_index": marker["index"], "expected_version": marker["sha"]}
        except (CoreError, ValueError, KeyError):
            return hidden

    def list(self, space: str) -> dict[str, Any]:
        """List the items in a space, refusing a space that is not known."""
        if space not in SOURCES:
            raise CoreError("invalid_request")
        pointers = self.tasks.space_items(space)
        original = self.grant(SOURCES[space])
        discovered = self.discover(space)
        shown = [self._display(row) if row["kind"] == "record" or original else self._hidden(row) for row in pointers]
        if self.grant(SOURCES[space]) != original:
            shown = [self._hidden(row) if row["kind"] == "answer" else row for row in shown]
        # An answer deleted or a bookmark removed during inspection must not survive the read.
        current = {row["item_id"] for row in self.tasks.space_items(space)}
        return {"space": space, "items": [row for row in shown if row["item_id"] in current], "discovery": discovered}

    @staticmethod
    def _hidden(row: dict[str, Any]) -> dict[str, Any]:
        return {"item_id": row["item_id"], "kind": row["kind"], "available": False}

    def open(self, space: str, item_id: str) -> dict[str, Any]:
        """Open one item in a space, after checking the owner's grant for that space."""
        original = self.grant(SOURCES[space])
        rows = [row for row in self.tasks.space_items(space) if row["item_id"] == item_id]
        if len(rows) != 1:
            raise CoreError("not_found")
        chosen = rows[0]
        if chosen["kind"] == "answer" and original is None:
            return self._hidden(chosen)
        result = self._display(chosen)
        if chosen["kind"] == "answer" and self.grant(SOURCES[space]) != original:
            return self._hidden(chosen)
        if not any(row == chosen for row in self.tasks.space_items(space)):
            raise CoreError("not_found")
        return result

    def preview_record(self, space: str, reference: str, version: int) -> dict[str, Any]:
        """Preview a stored record in a space at the given version."""
        title = self._record(space, reference, version)
        if not (self.records is not None):
            raise RuntimeError("invariant violated")
        try:
            row = self.records.get(reference, domain=SOURCES[space])
        except StoreError:
            raise CoreError("not_found") from None
        if row.version != version:
            raise CoreError("conflict")
        requested = ("status", "due_on", "deliverable", "blocker") if space == "projects" else ("starts", "ends", "booking", "journey_status")
        fields = {k: _brief(row.record.fields[k]) for k in requested if row.record.fields.get(k)}
        return {"space": space, "reference": reference, "title": title, "version": version, "fields": fields}

    def discover(self, space: str) -> dict[str, Any]:
        """Return the discoverable items in a space that is backed by records."""
        if space not in RECORD_SPACES or self.records is None:
            return {"items": [], "more": False}
        today = self.clock().date()
        candidates: list[tuple[date, str, str, int]] = []
        for row in self.records.in_domain(SOURCES[space]):
            fields = row.record.fields
            if (space == "projects" and fields.get("status", "open") != "open") or (space == "travel" and fields.get("journey_status", "planned") != "planned"):
                continue
            raw = fields.get("due_on" if space == "projects" else "starts", "")
            try:
                day = date.fromisoformat(raw[:10])
            except ValueError:
                continue
            if day >= today or space == "projects":  # overdue open projects remain important; completed travel does not
                candidates.append((day, row.record.record_id, _brief(row.record.title), row.version))
        ordered = sorted(candidates)
        selected = [
            {
                "reference": reference,
                "title": title,
                "date": day.isoformat(),
                "version": version,
                "reason": "overdue_project" if day < today else "recorded_project_deadline" if space == "projects" else "recorded_trip_start",
            }
            for day, reference, title, version in ordered[:DISCOVERY_LIMIT]
        ]
        return {"items": selected, "more": len(ordered) > DISCOVERY_LIMIT}

    def remove(self, space: str, item_id: str) -> dict[str, bool]:
        """Remove one item from a space."""
        self.tasks.remove_space_item(space, item_id)
        return {"removed": True}
