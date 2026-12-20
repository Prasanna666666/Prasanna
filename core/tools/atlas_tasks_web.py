"""The task-results page of the local website (UC-016): every finished task with its outcome and the next concrete step.

Reads the Core's task store (tasks.TaskStore) and changes nothing. The objective (the owner's question) is never shown, only the task's outcome and
the sentence for its closed next-step code. Everything shown is escaped. With no store connected the page says so.
"""

from __future__ import annotations

import html
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_core.task_outcome import NEXT_STEP_TEXT, OUTCOMES, outcome_of
from atlas_core.tasks import TERMINAL

OUTCOME_LABEL = {
    "completed": "Completed",
    "partial": "Partly done",
    "blocked": "Blocked",
    "unavailable": "Unavailable",
    "failed": "Failed",
}
MAX_SHOWN = 100
NOT_CONNECTED = "<p>No task store is connected to this website, so there are no task results to show. Start it with <code>--tasks FILE</code>.</p>"


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def finished(store: Any) -> list[dict[str, Any]]:
    """The finished tasks, newest first, each with its outcome and next-step code. Unfinished tasks are not listed."""
    rows = []
    for task_id in store.ids_in(tuple(sorted(TERMINAL))):
        record = store.record(task_id)
        rows.append({"task_id": task_id, "updated_at": record["updated_at"], **outcome_of(record["state"], record["terminal_reason"])})
    rows.sort(key=lambda r: (r["updated_at"], r["task_id"]), reverse=True)
    return rows


def labels_cover_outcomes() -> bool:
    return set(OUTCOME_LABEL) == set(OUTCOMES)


def tasks_page(store: Any | None) -> bytes:
    if store is None:
        body = NOT_CONNECTED
    else:
        rows = finished(store)
        items = "".join(
            f"<li><strong>{_e(OUTCOME_LABEL[r['outcome']])}</strong> · {_e(r['updated_at'])}<br>{_e(NEXT_STEP_TEXT[r['next_step']])}</li>"
            for r in rows[:MAX_SHOWN]
        )
        if len(rows) > MAX_SHOWN:
            items += f"<li><em>Showing the newest {MAX_SHOWN} of {len(rows)} finished tasks.</em></li>"
        body = f"<ul>{items}</ul>" if items else "<p>No finished tasks yet.</p>"
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Task results</title><style>body{font-family:system-ui,sans-serif;max-width:44rem;margin:2rem auto;padding:0 1rem;line-height:1.5}li{margin:.6rem 0}"
        "nav a{margin-right:1rem}</style></head><body><nav><a href='/'>Documents</a><a href='/mail'>Mail</a><a href='/tasks'>Task results</a></nav>"
        f"<h1>Task results</h1>{body}</body></html>"
    ).encode()
