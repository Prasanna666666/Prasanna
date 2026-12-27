"""UC-062: an ordinary task in one app window the owner chose, inside the bounded desktop session.

The owner enables the DSK-01 session and names one supported app window. The local model port (`planner`) proposes only click and type steps;
it cannot name an app or a window, so no step can reach another one. Every step is the existing `desktop.click` or `desktop.type` Action
Gateway action, approved by the owner for its exact payload, once. Nothing inside any window is read.

The owner sees each step and its outcome, can take control back (the session pauses), hand it back, or stop. The session ends when the task
completes, fails or is stopped. A missing permission or window is reported as `unavailable` with its code."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

from .actions import ActionGateway
from .desktop_actions import MAX_NAME_CHARS, MAX_TEXT_CHARS
from .desktop_bridge import DesktopError, DesktopSession, mac_windows

SUPPORTED_APPS = ("TextEdit", "Notes")  # editors only; adding an app needs its own qualification
MAX_TASK_CHARS = 1000
MAX_PLAN_STEPS = 8
_FIELD = {"type": ("text", MAX_TEXT_CHARS), "click": ("button", MAX_NAME_CHARS)}
_UNAVAILABLE = ("permission_needed", "not_on_a_mac", "query_timed_out", "window_not_open", "window_not_focused")
_FINAL = ("completed", "failed", "stopped", "expired", "unavailable")


def check_steps(text: str) -> list[dict[str, str]] | None:  # noqa: PLR0911 - one return per refusal
    """The model's steps, or None when any part is not allowed. A step is exactly its action and that action's one value."""
    try:
        plan = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(plan, dict) or set(plan) != {"steps"} or not isinstance(plan["steps"], list):
        return None
    if not 1 <= len(plan["steps"]) <= MAX_PLAN_STEPS:
        return None
    steps = []
    for item in plan["steps"]:
        action = item.get("action") if isinstance(item, dict) else None
        if not isinstance(action, str) or action not in _FIELD:
            return None
        key, limit = _FIELD[action]
        value = item.get(key)
        if set(item) != {"action", key} or not isinstance(value, str) or not value.strip() or len(value) > limit:
            return None
        if any(ord(c) < 32 and c != "\n" for c in value):  # noqa: PLR2004 - control characters
            return None
        steps.append({"action": f"desktop.{action}", key: value})
    return steps


class DesktopTask:
    """`gateway` must have the desktop actions registered with this same `session` (register_desktop_actions)."""

    def __init__(  # noqa: PLR0913 - each seam is keyword-only
        self,
        task: str,
        app: str,
        window: str,
        *,
        planner: Callable[[str], str],
        gateway: ActionGateway,
        session: DesktopSession,
        lister: Callable[[], list[dict[str, str]]] = mac_windows,
        supported: tuple[str, ...] = SUPPORTED_APPS,
    ) -> None:
        if not isinstance(task, str) or not task.strip() or len(task) > MAX_TASK_CHARS:
            raise ValueError("a task is 1 to 1000 characters")
        self.task, self.app, self.window = task, app, window
        self._planner, self._gateway, self._session, self._lister, self._supported = planner, gateway, session, lister, supported
        self._key = f"desktop-task-{uuid.uuid4().hex}"
        self._steps: list[dict[str, str]] | None = None
        self._pending: dict[str, Any] | None = None
        self.state, self.code = "ready", ""
        self.progress: list[dict[str, Any]] = []

    def status(self) -> dict[str, Any]:
        """Return the state of the desktop task after syncing it."""
        self._sync()
        return {
            "state": self.state,
            "code": self.code,
            "app": self.app,
            "window": self.window,
            "steps_total": len(self._steps or []),
            "progress": list(self.progress),
            "pending": self._pending,
            "session": self._session.status(),
        }

    def _withdraw(self) -> None:
        if self._pending is not None:
            self._gateway.decline(self._pending["approval_id"], by_owner=True)
            self._pending = None

    def _finish(self, state: str, code: str = "") -> None:
        """Every ending ends the session too."""
        self._withdraw()
        self._session.stop()
        self.state, self.code = state, code

    def _sync(self) -> None:
        """The session can end without this task: its time limit, or the owner stopping or pausing it directly."""
        if self.state in _FINAL or (self.state == "ready" and self._steps is None):
            return
        state = self._session.status()["state"]
        if state == "expired":
            self._finish("expired", "session_expired")
        elif state == "off":
            self._finish("stopped", "session_stopped")
        elif state == "paused" and self.state != "owner_control":
            self._withdraw()
            self.state = "owner_control"

    def stop(self) -> None:
        """Stop the desktop task unless it has already reached a final state."""
        if self.state not in _FINAL:
            self._finish("stopped", "owner_stopped")

    def take_over(self) -> None:
        """The owner takes control: the session pauses and the waiting approval is withdrawn."""
        if self.state not in _FINAL:
            self._session.pause()
            self._withdraw()
            self.state = "owner_control"

    def hand_back(self) -> None:
        """Return control of the desktop task to the owner when the owner has taken control."""
        if self.state == "owner_control":
            self._session.resume()
            self.state = "ready"
            if self._session.status()["state"] != "on":
                self._finish("expired", "session_expired")

    def _ready(self) -> bool:
        """Checks before planning or proposing: a supported app, the owner's session on this window, and the window open."""
        if self.app not in self._supported:
            self._finish("failed", "app_not_supported")
        elif self._session.status()["state"] == "expired":
            self._finish("expired", "session_expired")
        elif not self._session.allows(self.app, self.window):
            self.state, self.code = "unavailable", "no_desktop_session"  # a session for another window is not this task's to end
        else:
            try:
                rows = self._lister()
            except DesktopError as error:
                self._finish("unavailable", error.code)
                return False
            if any(r.get("app") == self.app and r.get("title") == self.window for r in rows):
                return True
            self._finish("unavailable", "window_not_open")
        return False

    def run(self, approval_id: str | None = None) -> dict[str, Any]:
        """Plan once, then run steps until one needs the owner's approval. Call again with the granted approval id to run that step."""
        self._sync()
        if self.state in _FINAL or self.state == "owner_control" or (self.state == "needs_approval" and approval_id is None):
            return self.status()
        if not self._ready():
            return self.status()
        if self._steps is None and not self._plan():
            return self.status()
        assert self._steps is not None  # nosec B101 - set by _plan
        while len(self.progress) < len(self._steps) and self.state not in _FINAL and self.state != "owner_control":
            index = len(self.progress)
            step = self._steps[index]
            action = step["action"]
            payload = {"app": self.app, "window": self.window, **{k: v for k, v in step.items() if k != "action"}}
            self.state = "working"
            outcome = self._propose_step(index, action, payload, approval_id)
            approval_id = None  # one approval, one step
            if outcome.status == "needs_approval":
                self._pending = {"action": action, "payload": outcome.exact_payload, "approval_id": outcome.approval_id}
                self.state, self.code = "needs_approval", ""
                return self.status()
            self._pending = None
            if outcome.status != "done":
                self._fail_step(outcome)
                return self.status()
            self.progress.append({"action": action, "payload": payload, "outcome": "done"})
        if self.state == "working":
            self._finish("completed")
        return self.status()

    def _propose_step(self, index: int, action: str, payload: dict[str, Any], approval_id: str | None) -> Any:
        """Ask the gateway to run one planned step under the owner's request, with the granted approval if any."""
        return self._gateway.propose(
            action,
            payload,
            origin="owner_request",
            idempotency_key=f"{self._key}-{index}",
            approval_id=approval_id,
            dispatch_condition=lambda: self.state == "working",
        )

    def _fail_step(self, outcome: Any) -> None:
        """Finish a refused or failed step, unless the owner already stopped or took over the task."""
        if self.state != "working":  # the owner stopped or took over as the step was about to run
            return
        steps = self._session.status()["steps"]
        code = steps[-1]["outcome"] if outcome.code == "handler_failed" and steps else outcome.code
        self._finish("unavailable" if code in _UNAVAILABLE else "failed", code)

    def _plan(self) -> bool:
        prompt = json.dumps({"task": self.task, "app": self.app, "actions": ["type(text)", "click(button)"]})
        try:
            text = self._planner(prompt)
        except Exception:  # noqa: BLE001 - the model port's failure is a code; its text could carry content
            self._finish("unavailable", "model_unavailable")
            return False
        self._steps = check_steps(text)
        if self._steps is None:
            self._finish("failed", "bad_plan")
            return False
        return True
