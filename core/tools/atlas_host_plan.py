"""PRD-3-04: review-only user-session host and attach-only client launch plans.

Nothing installs, loads, starts or stops a service here. No secret is read,
generated or placed in the plan. The production Core must already have an
enrolled owner; FileVault and the Keychain continue to require owner sign-in.
"""

from __future__ import annotations

import plistlib
from dataclasses import dataclass
from pathlib import Path

LABEL = "app.atlas.core"
FILENAME = f"{LABEL}.plist"
_CONTROL_BOUND = 32


def _absolute(path: Path) -> bool:
    return path.is_absolute() and path != Path("/") and ".." not in path.parts and not any(ord(ch) < _CONTROL_BOUND for ch in str(path))


@dataclass(frozen=True)
class HostPlan:
    """Exact owner-selected local paths from the existing installation, never an arbitrary command."""

    python: Path
    data_dir: Path
    website_script: Path
    documents: Path | None = None
    photos: Path | None = None
    manifest_pubkey: Path | None = None

    def __post_init__(self) -> None:
        paths = (self.python, self.data_dir, self.website_script, self.documents, self.photos, self.manifest_pubkey)
        if any(path is not None and not _absolute(path) for path in paths):
            raise ValueError("Host plan requires fixed absolute local paths.")

    @property
    def socket(self) -> Path:
        """Return the path of the Core socket inside the data folder."""
        return self.data_dir / "core.sock"

    @property
    def key(self) -> Path:
        """The existing owner-client key location; this plan never reads or creates it."""
        return self.data_dir / "website.key"

    def core_arguments(self) -> list[str]:
        """Return the command line that starts the Core for this host plan."""
        arguments = [str(self.python), "-m", "atlas_core.serve", "--data-dir", str(self.data_dir), "--socket", str(self.socket)]
        if self.documents is not None:
            arguments += ["--documents-source", f"documents={self.documents}"]
        if self.photos is not None:
            arguments += ["--photos-source", f"photos={self.photos}"]
        if self.manifest_pubkey is not None:
            arguments += ["--manifest-pubkey", str(self.manifest_pubkey)]
        return arguments

    def client_arguments(self) -> list[str] | None:
        """The existing local website can attach to this host without starting or enrolling another Core."""
        if self.documents is None:
            return None
        arguments = [
            str(self.python),
            str(self.website_script),
            "--docs",
            str(self.documents),
            "--core-socket",
            str(self.socket),
            "--core-key",
            str(self.key),
        ]
        if self.photos is not None:
            arguments += ["--photos", str(self.photos)]
        return arguments


def preview(plan: HostPlan) -> bytes:
    """Return a reviewable plist only. It is not installed or loaded by Atlas."""
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": plan.core_arguments(),
            "RunAtLoad": True,
            "KeepAlive": {"Crashed": True},  # do not restart-loop after a deliberate start refusal
            "ThrottleInterval": 30,
            "LimitLoadToSessionType": "Aqua",  # owner graphical session, not a headless LaunchDaemon
            "ProcessType": "Background",
            "WorkingDirectory": "/",
            "StandardInPath": "/dev/null",  # no first-run bootstrap code; existing enrolment is required
            "StandardOutPath": "/dev/null",
            "StandardErrorPath": "/dev/null",
            "EnvironmentVariables": {},
            "AbandonProcessGroup": False,
        },
        fmt=plistlib.FMT_XML,
        sort_keys=True,
    )
