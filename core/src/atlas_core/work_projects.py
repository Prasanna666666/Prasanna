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
ASCII_PRINTABLE_START = 32


def _text(value: Any, limit: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or not int(not allow_empty) <= len(value) <= limit or any(ord(ch) < ASCII_PRINTABLE_START for ch in value):
        raise ValueError("invalid_project")
    if not allow_empty and not value.strip():
        raise ValueError("invalid_project")
    return value


def _project(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(raw) != {"id", "title", "stage", "due", "deliverable", "blocker", "depends_on"}:
        raise ValueError("invalid_project")
    identity = _text(raw["id"], 80)
    title = _text(raw["title"], 160)
    state = _text(raw["stage"], 20)
    if not ID.fullmatch(identity) or state not in STAGES:
        raise ValueError("invalid_project")
    due = raw["due"]
    if due is not None and (not isinstance(due, str) or not DATE.fullmatch(due) or date.fromisoformat(due).isoformat() != due):
        raise ValueError("invalid_project")
    deps = raw["depends_on"]
    if not isinstance(deps, list) or len(deps) > MAX_LINKS or any(not ID.fullmatch(_text(dependency, 80)) for dependency in deps):
        raise ValueError("invalid_project")
    if identity in deps or len(set(deps)) != len(deps):
        raise ValueError("invalid_project")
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


def project_snapshot(payload: dict[str, Any]) -> dict[str, Any]:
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
