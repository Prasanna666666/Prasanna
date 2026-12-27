"""UC-046: honest owner-host startup status from current local refusal or authenticated Core read.

No launch service is installed, no command is run, no security setting is changed, and
no remote port is introduced here. The existing Core remains the only task-recovery authority.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any, Literal, Protocol

from atlas_core_link import LinkError

from atlas_core.launcher import START_REFUSALS

HostState = Literal["online", "unavailable", "needs_owner_signin", "not_key_owner", "private_socket_unavailable", "busy", "startup_timeout"]
START_STATES: dict[int, HostState] = {6: "needs_owner_signin", 8: "not_key_owner", 9: "private_socket_unavailable", 5: "busy"}
CAPABILITIES = "/v1/capabilities"


class SignedOwnerLink(Protocol):
    """The signed owner link the host recovery page reads from."""

    def fetch(self, path: str) -> dict[str, Any] | None:
        """Fetch a read-only page from the Core, or return None when unavailable."""
        ...


@dataclass(frozen=True)
class HostObservation:
    """What the host recovery check observed: state, title and explanation."""

    state: HostState
    title: str
    explanation: str


WORDS: dict[HostState, tuple[str, str]] = {
    "online": (
        "Private Core responding",
        "This authenticated Core answered now. Authorized durable work follows its recorded checkpoints and receipts in Activity. A connection is not proof that a task finished.",
    ),
    "unavailable": (
        "Home Core unavailable",
        "There is no confirmed authenticated connection now. The host may be offline, locked or unreachable; the cause is not known. No new task or completion is claimed here.",
    ),
    "needs_owner_signin": (
        "Home Mac needs owner sign-in",
        "This local startup reported that the Keychain is locked. Unlock and sign in normally on the home Mac, then start Atlas if it has not started. No auto-login or FileVault change is required or attempted.",
    ),
    "not_key_owner": (
        "Core data folder not opened",
        "This local startup reported that the selected folder does not own the account's existing store keys. Nothing from it was opened. Review the correct installation; do not replace its keys.",
    ),
    "private_socket_unavailable": (
        "Private Core socket unavailable",
        "This local startup could not establish its private socket. Atlas did not confirm a connection; no network fallback is used.",
    ),
    "busy": (
        "Core data folder already in use",
        "This local startup reported an existing Core owner for this data folder. Check the existing session; do not start a second host.",
    ),
    "startup_timeout": (
        "Core startup not confirmed",
        "The local startup reached its wait limit without confirming readiness. It may have failed or been unavailable. No running host is claimed.",
    ),
}


def startup_state(exit_code: int | None, *, timed_out: bool = False) -> HostState:
    """Map only a known current local child exit. Remote timeouts are not evidence of FileVault."""
    if type(exit_code) is int and exit_code in START_STATES:
        return START_STATES[exit_code]
    return "startup_timeout" if timed_out else "unavailable"


class HostStartRefused(LinkError):
    """Content-free failed local startup, preserving a closed reason for the ordinary launcher."""

    def __init__(self, exit_code: int | None, *, timed_out: bool = False) -> None:
        super().__init__("The Core did not start.")
        self.state = startup_state(exit_code, timed_out=timed_out)


def observe(link: SignedOwnerLink | None, current_local_start: HostState = "unavailable") -> HostObservation:
    """A signed read on every visit; a stored PID or stale marker never proves connectivity.

    The caller may use the current local launch's closed refusal only when it did not obtain
    a link. A remote client without that direct observation passes no refusal reason.
    """
    state: HostState = "unavailable"
    if link is not None:
        reply = link.fetch(CAPABILITIES)
        if isinstance(reply, dict) and isinstance(reply.get("capabilities"), list):
            state = "online"
    elif current_local_start != "online" and current_local_start in WORDS:
        state = current_local_start
    title, explanation = WORDS[state]
    return HostObservation(state, title, explanation)


def panel(link: SignedOwnerLink | None, current_local_start: HostState = "unavailable") -> str:
    """Render the host recovery panel for the Activity page from the observed status."""
    status = observe(link, current_local_start)
    action = "<p><a href='/actions'>Open Activity</a></p>" if status.state == "online" else "<p>Open Atlas again after the host is available.</p>"
    return (
        "<section class='card' aria-label='Home host status'><h2>Home host</h2>"
        f"<p role='status'><strong>{escape(status.title)}</strong></p><p>{escape(status.explanation)}</p>{action}</section>"
    )


def refusal_codes_match_launcher() -> bool:
    """The new mapper must keep the same existing child-exit reason vocabulary."""
    return all(START_STATES.get(code) == reason for code, reason in START_REFUSALS.items())
