"""Write the launchd LaunchAgent that starts the home Core when the Mac mini starts and the owner's session opens. Reused from the removed `atlas_core.launchagent`.

A user LaunchAgent, not a LaunchDaemon: the Core's keys are in the login Keychain, which is unavailable before sign-in. This only writes the file; it never calls launchctl.

    python3 apps/host/install_service.py --data-dir DIR [--relay-bind HOST:PORT] [--output FILE] [--force] [-- extra atlas_core.serve options]
"""

from __future__ import annotations

import argparse
import os
import plistlib
import sys
from pathlib import Path

LABEL = "app.atlas.core"
RETRY_SECONDS = 30


def plist(program_arguments: list[str]) -> bytes:
    """Restarted after a crash, never after a deliberate refusal (needs sign-in, another Core running): a refusal must not become a restart loop."""
    if not program_arguments or not Path(program_arguments[0]).is_absolute():
        raise ValueError("the program must be an absolute path")
    document = {
        "Label": LABEL,
        "ProgramArguments": list(program_arguments),
        "RunAtLoad": True,
        "KeepAlive": {"Crashed": True},
        "ThrottleInterval": RETRY_SECONDS,
        "LimitLoadToSessionType": "Aqua",
        "ProcessType": "Interactive",
        "WorkingDirectory": "/",
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
        "EnvironmentVariables": {},  # no key or code in the environment
        "AbandonProcessGroup": False,
    }
    return plistlib.dumps(document, fmt=plistlib.FMT_XML, sort_keys=True)


def install_path(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def program(
    python: str, data_dir: Path, relay_bind: str | None, extra: list[str]
) -> list[str]:
    command = [
        python,
        str(Path(__file__).resolve().with_name("run_core.py")),
        "--data-dir",
        str(data_dir),
    ]
    if relay_bind:
        command += ["--relay-bind", relay_bind]
    return command + (["--", *extra] if extra else [])


def write(path: Path, content: bytes, *, force: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | (os.O_TRUNC if force else os.O_EXCL)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    with os.fdopen(os.open(path, flags, 0o600), "wb") as handle:
        handle.write(content)


def main(argv: list[str] | None = None) -> int:
    import run_core  # beside this file; it applies the relay's own address rule

    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--relay-bind")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("serve_options", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    extra = (
        args.serve_options[1:]
        if args.serve_options[:1] == ["--"]
        else args.serve_options
    )
    if args.relay_bind:
        run_core.parse(
            ["--data-dir", str(args.data_dir), "--relay-bind", args.relay_bind]
        )  # refuses a public address before anything is written
    output = args.output or install_path(Path.home())
    try:
        write(
            output,
            plist(
                program(sys.executable, args.data_dir.resolve(), args.relay_bind, extra)
            ),
            force=args.force,
        )
    except FileExistsError:
        print(f"{output} exists; use --force to replace it.", file=sys.stderr)
        return 1
    print(f"Wrote {output}\nLoad it: launchctl bootstrap gui/$(id -u) {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
