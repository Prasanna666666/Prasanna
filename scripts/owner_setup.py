"""Two set-up steps that need the running Core: the daily backup, and pairing an iPhone. Run by the set-up scripts.

    .atlas-venv/bin/python3 scripts/owner_setup.py backup FOLDER
    .atlas-venv/bin/python3 scripts/owner_setup.py iphone HOST:PORT

Every request is signed with the owner's key on this Mac and goes to the Core's local socket. Nothing leaves the Mac.
"""

from __future__ import annotations

import subprocess
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
for part in ("core/tools", "core/client", "core/src", "kit/src"):
    sys.path.insert(0, str(ROOT / part))

DATA = Path.home() / "Library" / "Application Support" / "Atlas" / "Core"
WAIT_SECONDS = 900


def client(data: Path) -> Any:
    from atlas_client import AtlasClient
    from atlas_core_link import WEBSITE_CLIENT, load_owner_key

    return AtlasClient(str(data / "core.sock"), load_owner_key(data / "website.key"), WEBSITE_CLIENT)


def restore_test(folder: str) -> None:
    """Restore the newest backup into a temporary place and record that it worked, now. The Core would do it itself, but only once the
    Mac is idle with memory to spare, which can be a long wait while the model is loaded."""
    made = sorted(Path(folder).glob("atlas-backup-*Z"))
    asked = ["security", "find-generic-password", "-a", os.environ.get("USER", ""), "-s", "atlas-backup-recovery", "-w"]
    phrase = subprocess.run(asked, capture_output=True, text=True, check=False).stdout
    if made and phrase.strip():  # the phrase goes in on the pipe, never on the command line
        drill = [sys.executable, "-m", "atlas_core.maintenance", "drill", str(made[-1]), str(DATA)]
        subprocess.run(drill, input=phrase, text=True, check=False)


def backup(core: Any, folder: str, wait: float = WAIT_SECONDS, pause: float = 5.0, prove: Any = restore_test) -> bool:
    """Set the folder and wait until the first backup was made and restored as a test; Money and Health open after that."""
    status = core.post_json("/v1/backup/settings", {"destination": folder, "daily_hour": 0})
    if status.get("refused"):
        print(f"That folder cannot be used ({status['refused']}).")
        return False
    print("Making the first backup and testing that it can be restored...", flush=True)
    # now, not when the Mac is next idle: with the model loaded that can be a long wait
    core.with_timeout(wait + 30).post_json("/v1/backup/run", {})
    if core.get("/v1/backup").get("recovery") == "integrity_only":
        prove(folder)
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if core.get("/v1/backup").get("recovery") == "restore_verified":
            print("The backup works.")
            return True
        time.sleep(pause)
    said = core.get("/v1/backup")
    print(f"Backup: {said.get('last_outcome')}; restore test: {said.get('last_drill_outcome')}.")
    print("The backup is not proven yet. Settings > Backup and recovery shows its state.")
    return False


def invite(offer: dict[str, Any], address: str) -> str:
    """The text the iPhone app pastes (PairingInvite in apps/AtlasClient)."""
    fields = {
        "code": offer["code"],
        "fp": offer["core_fingerprint"],
        "addr": f"https://{address}",
    }
    if offer.get("tls_certificate_sha256"):
        fields["tls"] = offer["tls_certificate_sha256"]
    return "atlas://pair?" + urlencode(fields)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("backup", "iphone"):  # noqa: PLR2004
        print(__doc__)
        return 2
    core = client(DATA)
    if argv[0] == "backup":
        return 0 if backup(core, argv[1]) else 1
    text = invite(core.open_pairing_offer(), argv[1])
    subprocess.run(["/usr/bin/pbcopy"], input=text.encode(), check=True)
    print("The pairing code is copied. It works once, for five minutes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
