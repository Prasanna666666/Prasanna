"""Let the owner's iPhone and iPad open Atlas's website over Tailscale, and nobody else.

`tailscale serve` publishes http://127.0.0.1:8765 as https://<this Mac>.<tailnet>.ts.net, reachable only from the owner's own
Tailscale devices, and says on every request which Tailscale account sent it. This writes down that name and the Mac owner's
account; the website then accepts exactly that. Run by scripts/setup_mac.sh; nothing is opened to the public Internet.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SETTINGS = Path.home() / "Library" / "Application Support" / "Atlas" / "website" / "remote.json"
APP_BINARY = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def tool() -> str | None:
    return shutil.which("tailscale") or (APP_BINARY if os.access(APP_BINARY, os.X_OK) else None)


def owner(status: dict[str, Any]) -> tuple[str, str] | None:
    """(this Mac's Tailscale name, the account it is signed in with), or None when it is not signed in."""
    me = status.get("Self") or {}
    name = str(me.get("DNSName") or "").rstrip(".")
    login = str(((status.get("User") or {}).get(str(me.get("UserID"))) or {}).get("LoginName") or "")
    return (name, login) if status.get("BackendState") == "Running" and name and "@" in login else None


def status(binary: str) -> dict[str, Any]:
    done = subprocess.run([binary, "status", "--json"], capture_output=True, text=True, check=False)
    try:
        return dict(json.loads(done.stdout))
    except ValueError:
        return {}


def main() -> int:
    binary = tool()
    if binary is None:
        print("Tailscale is not installed, so Atlas is reachable on this Mac only.")
        return 1
    found = owner(status(binary))
    if found is None:
        print("Sign in to Tailscale in the window that opens (use the same account on your iPhone). This waits up to 5 minutes.", flush=True)
        subprocess.run(["open", "-a", "Tailscale"], check=False)
        for _ in range(60):
            time.sleep(5)
            if (found := owner(status(binary))) is not None:
                break
    if found is None:
        print("Tailscale is not signed in. Run the install line again after signing in.")
        return 1
    name, login = found
    if subprocess.run([binary, "serve", "--bg", "8765"], check=False).returncode != 0:
        print("Tailscale did not publish Atlas. Follow what it printed above, then run the install line again.")
        return 1
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps({"host": name, "login": login}))
    SETTINGS.chmod(0o600)
    print(f"\niPhone and iPad: install Tailscale, sign in with the same account, open https://{name} in Safari,")
    print("then tap Share and 'Add to Home Screen'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
