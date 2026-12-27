"""PRD-3-04: owner-visible status and review-only private host setup.

Uses the shared host recovery observation supplied by the caller (one signed
owner capability probe). Reachability is not uptime or native health. No installation,
autostart change, remote listener, credential, or service control is performed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from threading import Lock
from typing import Any, Protocol

from atlas_host_plan import FILENAME, HostPlan, preview
from atlas_shell import close_shell, open_shell
from atlas_style import CSS

ROUTE, DOWNLOAD = "/host", "/host/plan"
PAGE_CSS = """
.host{max-width:820px;margin:0 auto}
.host .panel{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:clamp(16px,3vw,26px);margin:16px 0}
.host dl{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);gap:10px 16px}
.host dt{color:var(--muted)}.host dd{margin:0;overflow-wrap:anywhere}
.host pre{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.55;border:1px solid var(--line);border-radius:var(--radius);padding:12px}
"""


class RecoveryObservation(Protocol):
    """The existing UC-046 host status result supplied by the caller."""

    @property
    def state(self) -> str:
        """Return the observed state of the host."""
        ...

    @property
    def title(self) -> str:
        """Return the short title for the observed host state."""
        ...

    @property
    def explanation(self) -> str:
        """Return a plain explanation of the observed host state."""
        ...


@dataclass(frozen=True)
class Observation:
    """What the host observation reported: state, title and explanation."""

    state: str
    title: str
    explanation: str
    last_contact: datetime | None


class HostContact:
    """Track only the last successful contact from the shared host status observation."""

    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._clock = clock
        self._last: datetime | None = None
        self._lock = Lock()

    def record(self, observed: RecoveryObservation) -> Observation:
        """Record a recovery observation and return the current host observation."""
        with self._lock:
            if observed.state == "online":
                now = self._clock()
                self._last = max(now, self._last) if self._last is not None else now
            return Observation(observed.state, observed.title, observed.explanation, self._last)


@dataclass(frozen=True)
class Reply:
    """An HTTP reply with its body, status code and content type."""

    body: bytes
    status: int = 200
    kind: str = "text/html; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)


def _line(label: str, value: Any) -> str:
    return f"<dt>{label}</dt><dd>{escape(str(value) if value is not None else 'Unavailable', quote=True)}</dd>"


def _health(observation: Observation) -> str:
    facts = (
        _line("Current contact", observation.title)
        + _line("Last successful contact (historical when offline)", observation.last_contact.isoformat() if observation.last_contact else None)
        + _line("Last actual background run / OS uptime", None)
    )
    return (
        f"<section class='panel'><h2>Private host status</h2><p>{escape(observation.explanation)}</p>"
        f"<p>A contact check is not a native health or uptime measurement.</p><dl>{facts}</dl><a href='{ROUTE}'>Check again</a></section>"
    )


def _setup(plan: HostPlan | None) -> str:
    if plan is None:
        return "<section class='panel'><h2>Owner session start plan</h2><p>Unavailable: exact installed host paths have not been supplied.</p></section>"
    arguments = "\n".join(plan.core_arguments())
    body = (
        "<section class='panel'><h2>Owner session start plan</h2><p>This is a review-only LaunchAgent for the already-enrolled production Core. "
        "It would start after owner sign-in, not at a locked boot; no first-run code, public listener, updates, or network setup is included.</p>"
        f"<p>Review the exact local program and arguments:</p><pre>{escape(arguments)}</pre>"
        f"<form method='post' action='{DOWNLOAD}'><button type='submit'>Download plan for review</button></form>"
        "<p>The file is not installed or loaded. Automatic startup is not yet verified.</p></section>"
    )
    client = plan.client_arguments()
    detail = (
        f"<pre>{escape(chr(10).join(client))}</pre><p>The local website attaches to the same Core socket with its existing owner key file; no separate Core is started.</p>"
        if client is not None
        else "<p>Choose the website's documents folder before previewing its attach-only launch.</p>"
    )
    return body + f"<section class='panel'><h2>Connect a client to the existing host</h2>{detail}</section>"


def page(observation: Observation, plan: HostPlan | None) -> bytes:
    """Render the host page with its restart and recovery guidance."""
    lifecycle = (
        "<section class='panel'><h2>What happens after restart?</h2>"
        "<ol><li>If power or network is unavailable, the host cannot serve clients.</li>"
        "<li>After a Mac reboot or update, unlock FileVault and sign in yourself. The Keychain must be available; Atlas never changes these protections.</li>"
        "<li>An approved user-session start plan can then run the already-enrolled Core. A clean stop or deliberate refusal is not automatically retried.</li>"
        "<li>Use one authoritative host; clients attach to it rather than creating duplicate Core instances. Recheck signed contact before relying on its state.</li></ol>"
        "<p>Real boot, sleep, power, network and durable-task recovery qualification on the owner’s Mac is still pending. No remote access is enabled by this plan.</p></section>"
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>Private host · Atlas</title><style>{CSS}{PAGE_CSS}</style></head><body>{open_shell('settings')}"
        f"<div class='host'><h1>Private host</h1>{_health(observation)}{_setup(plan)}{lifecycle}<a href='/settings'>Back to Settings</a>"
        f"</div>{close_shell()}</body></html>"
    ).encode()


def download(plan: HostPlan | None) -> Reply:
    """An explicit owner-reviewed export, never a service installation."""
    if plan is None:
        return Reply(b"Exact installed host paths are unavailable. Nothing was installed.", 409, "text/plain; charset=utf-8")
    return Reply(preview(plan), kind="application/x-plist", headers={"Content-Disposition": f'attachment; filename="{FILENAME}"'})
