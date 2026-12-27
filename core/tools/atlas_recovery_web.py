"""UC-040/PRD-P02: local signed backup status and single-flight verification.

The owner-authenticated website routes invoke the existing Core operation. No
restore action, path input, recovery phrase, archive data or key is retained
by the website. A transient progress view is not a second durable task queue.
"""

from __future__ import annotations

from html import escape
from threading import Event, Lock, Thread
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS

ROUTE, VERIFY = "/recovery", "/recovery/verify"
_STATUS, _VERIFY_API = "/v1/backup", "/v1/backup/verify"
PAGE_CSS = """
.recovery{max-width:820px;margin:0 auto}
.recovery .panel{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:clamp(16px,3vw,26px);margin:16px 0}
.recovery dl{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);gap:10px 16px}
.recovery dt{color:var(--muted)}.recovery dd{margin:0;overflow-wrap:anywhere}
.recovery ol li{margin:10px 0}
"""
STATE = {
    "ready": "Connected and writable",
    "not_set": "Not chosen",
    "not_absolute": "Invalid folder path",
    "missing": "Unavailable — reconnect the backup volume",
    "not_a_folder": "Not a folder",
    "not_writable": "Not writable",
    "inside_data_folder": "Inside the data folder; not a separate backup",
}
OUTCOME = {
    "verified": "Latest verification completed",
    "backed_up": "Backup completed",
    "no_backup_yet": "No backup found",
    "recovery_phrase_not_set": "Recovery phrase not configured",
    "verification_failed": "Verification failed",
    "bad_manifest": "Manifest unreadable",
    "size_mismatch": "File size differs from manifest",
    "hash_mismatch": "File hash differs from manifest",
    "missing_file": "A manifest file is missing",
    "db_unreadable": "A database could not be opened",
    "count_mismatch": "Database row counts did not match",
    "bad_passphrase": "Recovery phrase could not authenticate the backup",
    "manifest_not_authentic": "Manifest authenticity could not be confirmed",
    "integrity_failed": "Database integrity check failed",
}


def _e(value: Any) -> str:
    return escape(str(value) if value is not None else "Unavailable", quote=True)


def _line(label: str, value: Any) -> str:
    return f"<dt>{label}</dt><dd>{_e(value)}</dd>"


def _outcome(state: dict[str, Any]) -> str:
    raw = state.get("last_outcome")
    if raw is None:
        return "Not yet recorded"
    if isinstance(raw, str) and raw.startswith("destination_"):
        return STATE.get(raw.removeprefix("destination_"), "Backup destination unavailable")
    return OUTCOME.get(raw, "The backup operation did not complete") if isinstance(raw, str) else "Unavailable"


def _proof(state: dict[str, Any]) -> str:
    if state.get("destination_state") != "ready":
        return "<p><strong>Unavailable.</strong> Previous evidence is not current while the destination is unavailable.</p>"
    if state.get("refused"):
        return "<p><strong>Current check unavailable.</strong> The Core refused this operation; older status is not a new verification.</p>"
    recovery = state.get("recovery")
    if recovery == "restore_verified" and state.get("latest_verified_at") and state.get("restore_verified_at"):
        return f"<p><strong>Restore drill verified</strong> at {_e(state['restore_verified_at'])}, for the latest backup reported by the Core.</p>"
    if recovery == "integrity_only" and state.get("latest_verified_at"):
        return "<p><strong>Integrity checked only.</strong> The Core has not reported a matching restore drill for this backup.</p>"
    if recovery == "none":
        return "<p><strong>No current verified recovery evidence.</strong> A previous backup or drill does not prove this copy is recoverable.</p>"
    return "<p><strong>Recovery status unavailable.</strong> The Core did not return sufficient proof.</p>"


def _status(state: dict[str, Any] | None, *, blocked: bool = False) -> str:
    if not isinstance(state, dict) or not isinstance(state.get("destination_state"), str) or state["destination_state"] not in STATE:
        return "<section class='panel'><h2>Backup status</h2><p role='alert'>Unavailable: the local Core did not provide backup status.</p></section>"
    destination = state["destination_state"]
    facts = (
        _line("Chosen destination", state.get("destination"))
        + _line("Destination state", STATE[destination])
        + _line("Last verified backup date", state.get("latest_verified_at"))
        + _line("Previously recorded verified backups", state.get("verified_backups"))
        + _line("Last operation", _outcome(state))
        + _line("Operation time", state.get("last_outcome_at"))
        + _line("Exact manifest fingerprint", None)
    )
    button = (
        f"<form method='post' action='{VERIFY}'><button type='submit'>Verify newest backup</button></form>"
        if destination == "ready" and not blocked
        else "<p>Choose or reconnect the destination, or check the current operation before requesting another verification.</p>"
    )
    return (
        f"<section class='panel'><h2>Backup status</h2>{_proof(state)}<dl>{facts}</dl>{button}"
        "<p><small>The current signed status does not identify the manifest hash. "
        "Use the separate local recovery preparation tool to verify the exact selected archive.</small></p></section>"
    )


def page(state: dict[str, Any] | None, notice: str = "", *, running: bool = False, blocked: bool = False) -> bytes:
    """Render the recovery page for the given state and notice."""
    alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    status = (
        "<section class='panel'><h2>Verification in progress</h2><p>No fresh result yet. Atlas is not restoring anything.</p>"
        f"<p><a href='{ROUTE}'>Refresh progress</a></p></section>"
        if running
        else _status(state, blocked=blocked)
    )
    steps = (
        "<section class='panel'><h2>Prepare a replacement Mac</h2>"
        "<ol><li>Keep the backup on a separate volume. Retain the recovery phrase separately and privately.</li>"
        "<li>On the replacement computer, install the verified Atlas package. Use the separate offline recovery preparation tool "
        "to choose the backup, authenticate it and rehearse a restore into disposable private storage.</li>"
        "<li>Compare the exact manifest fingerprint, copied-file counts and verified database row counts in the rehearsal report. "
        "Do not replace an existing Atlas data folder.</li>"
        "<li>Only after reviewing the result, use the existing local replacement restore procedure to an empty destination. "
        "The new device must enrol afresh; previous grants and pairings do not become active.</li>"
        "<li>Re-authorise sources, re-import the approved model and rebuild indexes. Originals and connector secrets are not in the archive.</li></ol>"
        "<p>Preparation is not a real hardware restore and does not activate keys, change current data, or grant access.</p></section>"
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>Backup and recovery · Atlas</title><style>{CSS}{PAGE_CSS}</style></head><body>{open_shell('settings')}"
        f"<div class='recovery'><h1>Backup and recovery</h1>{alert}{status}{steps}<a href='/settings'>Back to Settings</a>"
        f"</div>{close_shell()}</body></html>"
    ).encode()


_RUNNING = frozenset({"checking", "verifying"})
_NOTICE = {
    "checking": "Requested verification. Checking the configured destination.",
    "verifying": "The Core is checking the newest backup. You can use Atlas while it works.",
    "verified": "Verification completed for the backup selected by the Core at the time of the check. This is not a new restore drill.",
    "refused": "Verification did not complete. Nothing was restored.",
    "unavailable": "Verification unavailable. Nothing was restored.",
    "unconfirmed": "The Core did not return a verification result. It may still be working. Check current status before retrying.",
    "reported": "The Core has reported a newer operation. The original verification result could not be matched.",
    "closed": "This verification view is closed.",
}


class Verification:
    """One bounded in-flight signed request per owner website.

    The Core remains the only verifier. There is no credential or archive data in
    the job and no fabricated percentage or ETA. A lost reply blocks another
    request until a later Core operation is observed, avoiding a duplicate queue.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._idle = Event()
        self._idle.set()
        self._stage = "idle"
        self._baseline: str | None = None

    def stage(self) -> str:
        """Return the current stage of the verification."""
        with self._lock:
            return self._stage

    def start(self, link: Any) -> str:
        """Start a verification unless one is running or closed; return the stage."""
        with self._lock:
            if self._stage in _RUNNING or self._stage in {"closed", "unconfirmed"}:
                return self._stage
            if link is None:
                self._stage = "unavailable"
                return self._stage
            self._stage = "checking"
            self._baseline = None
            self._idle.clear()
            try:
                Thread(target=self._run, args=(link,), name="atlas-backup-verification").start()
            except RuntimeError:
                self._stage = "unavailable"
                self._idle.set()
            return self._stage

    def _begin_check(self, state: dict[str, Any]) -> bool:
        with self._lock:
            if self._stage == "closed":
                return False
            stamp = state.get("last_outcome_at")
            self._baseline = stamp if isinstance(stamp, str) else None
            self._stage = "verifying"
            return True

    def _run(self, link: Any) -> None:
        outcome = "unavailable"
        try:
            state = link.fetch(_STATUS)
            if isinstance(state, dict) and state.get("destination_state") == "ready" and self._begin_check(state):
                result = link.post(_VERIFY_API, {})
                if not isinstance(result, dict):
                    outcome = "unconfirmed"
                elif result.get("refused") or result.get("last_outcome") != "verified":
                    outcome = "refused"
                else:
                    outcome = "verified"
        except Exception:  # noqa: BLE001 - never disclose a worker or transport error, or assume a POST did not run
            outcome = "unconfirmed" if self.stage() == "verifying" else "unavailable"
        finally:
            with self._lock:
                if self._stage != "closed":
                    self._stage = outcome
                self._idle.set()

    def observe(self, state: dict[str, Any] | None) -> str:
        """Only a genuinely newer signed operation clears an uncertain result."""
        with self._lock:
            if self._stage == "unconfirmed" and isinstance(state, dict):
                stamp = state.get("last_outcome_at")
                if isinstance(stamp, str) and stamp != self._baseline:
                    self._stage = "reported"
            return self._stage

    def wait(self, timeout: float) -> bool:
        """Wait for a currently running worker; for controlled shutdown/test use, never a request handler."""
        return self._idle.wait(timeout)

    def close(self) -> None:
        """Prevent another request or delivery of its result after the website closes."""
        with self._lock:
            self._stage = "closed"


def get(link: Any, job: Verification) -> bytes:
    """Render the recovery page for a verification job's current stage."""
    stage = job.stage()
    if stage in _RUNNING:
        return page(None, _NOTICE[stage], running=True)
    state = None if link is None else link.fetch(_STATUS)
    stage = job.observe(state)
    return page(state, _NOTICE.get(stage, ""), blocked=stage in {"unconfirmed", "closed"})


def verify(link: Any, job: Verification) -> tuple[int, bytes]:
    """Start an explicitly requested local verification, returning before Core work."""
    stage = job.start(link)
    if stage in _RUNNING:
        return 202, page(None, _NOTICE[stage], running=True)
    return 409, page(None, _NOTICE.get(stage, "Verification unavailable."), blocked=True)
