"""Bounded read-only project status from an explicitly connected work service."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

ID = re.compile(r"[A-Za-z0-9_.-]{1,80}\Z")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
STAGES = frozenset({"planned", "active", "blocked", "done"})
MAX_PROJECTS = 100
MAX_LINKS = 10
MAX_SOURCES = 5
ASCII_PRINTABLE_START = 32


def _text(value: Any, limit: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or not int(not allow_empty) <= len(value) <= limit or any(ord(ch) < ASCII_PRINTABLE_START for ch in value):
        raise ValueError("invalid_project")
    if not allow_empty and not value.strip():
        raise ValueError("invalid_project")
    return value


def _project_due(due: Any) -> None:
    if due is not None and (not isinstance(due, str) or not DATE.fullmatch(due) or date.fromisoformat(due).isoformat() != due):
        raise ValueError("invalid_project")


def _project_deps(raw: dict[str, Any], identity: str) -> list[Any]:
    deps = raw["depends_on"]
    if not isinstance(deps, list) or len(deps) > MAX_LINKS or any(not (ID.fullmatch(_text(dep, 80)) or _qualified(dep)) for dep in deps):
        raise ValueError("invalid_project")
    if identity in deps or len(set(deps)) != len(deps):  # a qualified dependency on this same id in another source is allowed; see project_snapshots
        raise ValueError("invalid_project")
    return deps


def _project(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(raw) != {"id", "title", "stage", "due", "deliverable", "blocker", "depends_on"}:
        raise ValueError("invalid_project")
    identity = _text(raw["id"], 80)
    title = _text(raw["title"], 160)
    state = _text(raw["stage"], 20)
    if not ID.fullmatch(identity) or state not in STAGES:
        raise ValueError("invalid_project")
    due = raw["due"]
    _project_due(due)
    deps = _project_deps(raw, identity)
    return {
        "id": identity,
        "title": title,
        "stage": state,
        "due": due,
        "deliverable": _text(raw["deliverable"], 280, allow_empty=True),
        "blocker": _text(raw["blocker"], 280, allow_empty=True),
        "depends_on": deps,
    }


def _dependency_state(row: dict[str, Any], visible: dict[str, dict[str, Any]]) -> str:
    direct = row["depends_on"]
    if not direct:
        return "none"
    missing, pending = False, False
    visiting: set[str] = {row["id"]}
    visited: set[str] = set()

    def visit(identity: str) -> bool:
        nonlocal missing, pending
        if identity in visiting:
            return False
        if identity not in visible:
            missing = True
        elif identity not in visited:
            visiting.add(identity)
            earlier = visible[identity]
            pending |= earlier["stage"] != "done"
            if not all(visit(dependency) for dependency in earlier["depends_on"]):
                return False
            visiting.remove(identity)
            visited.add(identity)
        return True

    if not all(visit(dependency) for dependency in direct):
        return "conflict"
    return "not_reported" if missing else "pending" if pending else "reported_done"


def _source_rows(label: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Checked project rows of one source, with dependencies qualified by their source."""
    rows: list[dict[str, Any]] = []
    raw_rows = payload.get("projects")
    if set(payload) != {"projects", "more"} or not isinstance(raw_rows, list) or len(raw_rows) > MAX_PROJECTS or type(payload["more"]) is not bool:
        raise ValueError("invalid_project_report")
    for raw in raw_rows:
        row = _project(raw)
        deps = [dep if ":" in dep else f"{label}:{dep}" for dep in row["depends_on"]]
        if any(not _qualified(dep) for dep in deps):
            raise ValueError("invalid_project")
        rows.append({**row, "source": label, "key": f"{label}:{row['id']}", "depends_on_keys": deps})
    return rows


def _project_view(row: dict[str, Any], visible: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "source": row["source"],
        "id": row["id"],
        "title": row["title"],
        "stage": row["stage"],
        "due": row["due"],
        "deliverable": row["deliverable"],
        "blocker": row["blocker"],
        "depends_on": row["depends_on_keys"],
        "dependency_state": _dependency_state({"id": row["key"], "depends_on": row["depends_on_keys"]}, visible),
    }


def project_snapshots(payloads: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """UC-021: one view over several authorised work sources. A project depends on another source's project by writing `source:id`;
    an unqualified dependency means the same source. Dependency states are computed over the merged graph, so a missing, cyclic or
    unfinished project in any source is never reported as ready."""
    if not 1 <= len(payloads) <= MAX_SOURCES or any(not ID.fullmatch(label) for label in payloads):
        raise ValueError("invalid_project_report")
    rows: list[dict[str, Any]] = []
    for label, payload in payloads.items():
        rows.extend(_source_rows(label, payload))
    keys = [row["key"] for row in rows]
    if len(set(keys)) != len(keys) or len(rows) > MAX_PROJECTS * len(payloads):
        raise ValueError("conflicting_projects")
    visible = {row["key"]: {"id": row["key"], "stage": row["stage"], "depends_on": row["depends_on_keys"]} for row in rows}
    ordered = sorted(rows, key=lambda row: (row["stage"] == "done", row["due"] or "9999-12-31", row["key"]))
    return {
        "state": "available",
        "more": any(payloads[label]["more"] for label in payloads),
        "sources": sorted(payloads),
        "projects": [_project_view(row, visible) for row in ordered],
    }


def _qualified(dependency: str) -> bool:
    label, _, identity = dependency.partition(":")
    return bool(ID.fullmatch(label) and ID.fullmatch(identity))


def project_snapshot(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a snapshot of the work projects from the payload, refusing a payload with unexpected keys."""
    rows = payload.get("projects")
    if set(payload) != {"projects", "more"} or not isinstance(rows, list) or len(rows) > MAX_PROJECTS or type(payload["more"]) is not bool:
        raise ValueError("invalid_project_report")
    read = [_project(raw) for raw in rows]
    visible = {row["id"]: row for row in read}
    if len(visible) != len(read):
        raise ValueError("conflicting_projects")
    ordered = sorted(read, key=lambda row: (row["stage"] == "done", row["due"] or "9999-12-31", row["id"]))
    return {
        "state": "available",
        "more": payload["more"],
        "projects": [{**row, "dependency_state": _dependency_state(row, visible)} for row in ordered],
    }


def local_dependency_states(rows: list[dict[str, Any]]) -> dict[str, str]:
    """Qualify dependency readiness against this signed local-record snapshot, not against unseen pages.

    Local projects have one dependency (blocked_by). The store owns write validation. The view handles a partial read,
    an archived dependency, or a reopened dependency without inventing readiness or combining local and provider IDs.
    """
    visible = {row["id"]: row["fields"] for row in rows}
    return {identity: _local_dependency(identity, visible) for identity in visible}


def _local_dependency(identity: str, visible: dict[str, dict[str, str]]) -> str:
    dependent = visible[identity].get("blocked_by", "")
    if not dependent:
        return "none"
    seen = {identity}
    pending = False
    while dependent:
        if dependent in seen:
            return "conflict"
        seen.add(dependent)
        fields = visible.get(dependent)
        if fields is None or fields.get("status") not in {"open", "resolved"}:
            return "not_reported"
        pending |= fields["status"] != "resolved"
        dependent = fields.get("blocked_by", "")
    return "pending" if pending else "reported_done"
