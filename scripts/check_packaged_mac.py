"""Exercise first-owner enrolment and restart in a packaged Atlas build on a clean runner."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")


class LaunchCheckError(RuntimeError):
    pass


def launch_environment() -> dict[str, str]:
    overrides = {"ATLAS_CI_PYTHON", "ATLAS_CONTRACTS_DIR", "PYTHONHOME", "PYTHONPATH"}
    env = {key: value for key, value in os.environ.items() if key not in overrides and not key.startswith("DYLD_")}
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    return env


def check_runtime(bundle: Path) -> None:
    runtime = bundle / "Contents/Resources/python"
    python = runtime / "bin/python3"
    if not os.access(python, os.X_OK) or not python.resolve().is_relative_to(runtime.resolve()):
        raise LaunchCheckError("The relocated bundle is missing its own Python executable.")
    check = """
import sys
from contextlib import closing
from pathlib import Path
from platform import machine
from tempfile import TemporaryDirectory
from atlas_core.contracts import type_names
from sqlcipher3 import dbapi2

assert Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve()
assert Path(sys.base_prefix).resolve() == Path(sys.prefix).resolve()
assert "TaskRecord" in type_names("1.0")
assert "EnrolRequest" in type_names("1.1")
with TemporaryDirectory(prefix="atlas-cipher-check-") as temporary:
    database = Path(temporary) / "probe.db"
    key = "PRAGMA key = 'synthetic package check'"
    with closing(dbapi2.connect(str(database))) as connection:
        connection.execute(key)
        assert connection.execute("PRAGMA cipher_version").fetchone()[0]
        provider = connection.execute("PRAGMA cipher_provider").fetchone()
        if provider != ("commoncrypto",):
            raise RuntimeError(f"Expected the CommonCrypto codec, got {provider!r}.")
        connection.execute("CREATE TABLE smoke (value INTEGER)")
        connection.execute("INSERT INTO smoke VALUES (1)")
        connection.commit()
    with database.open("rb") as handle:
        assert handle.read(16) != b"SQLite format 3\\x00"
    with closing(dbapi2.connect(str(database))) as connection:
        connection.execute(key)
        assert connection.execute("SELECT value FROM smoke").fetchone() == (1,)
if machine() == "arm64":
    import mlx.core
    import mlx_lm

    for module in (mlx.core, mlx_lm):
        assert Path(module.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
"""
    try:
        subprocess.run([python, "-I", "-c", check, runtime], env=launch_environment(), check=True, timeout=30)  # noqa: S603 (locally built Atlas runtime)
    except (OSError, subprocess.SubprocessError):
        raise LaunchCheckError("The app bundle failed its runtime check.") from None


def wait_for(check: Callable[[], T | None], message: str, app: subprocess.Popen[bytes], *, timeout: float = 65) -> T:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app.poll() is not None:
            raise LaunchCheckError("Atlas exited during the launch check.")
        result = check()
        if result is not None:
            return result
        time.sleep(0.1)
    raise LaunchCheckError(message)


def read_owner(registry: Path) -> tuple[str, str] | None:
    try:
        clients = json.loads(registry.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(clients, dict) or len(clients) != 1:
        raise LaunchCheckError("The fresh profile did not register exactly one client.")
    client_id, row = next(iter(clients.items()))
    if not isinstance(row, dict) or row.get("owner") is not True or row.get("revoked") is not False:
        raise LaunchCheckError("The registered client is not an active owner.")
    key = row.get("key")
    if not isinstance(key, str) or not key:
        raise LaunchCheckError("The registered owner is missing its public key.")
    return client_id, key


def signed_requests(ledger: Path, owner_id: str) -> set[str]:
    try:
        rows = ledger.read_text(encoding="utf-8").split("\n")[:-1]
    except FileNotFoundError:
        return set()
    prefix = f"{owner_id}:"
    return {entry for row in rows if (entry := row.partition(" ")[2]).startswith(prefix)}


def core_pid(support: Path) -> int | None:
    socket = support / "run" / "core.sock"
    try:
        record = json.loads((support / "run" / "core.pid").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    pid = record.get("pid")
    if not isinstance(pid, int) or pid <= 1 or record.get("socket") != str(socket):
        raise LaunchCheckError("The Core did not record its launch correctly.")
    if not socket.is_socket():
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    return pid


def check_core_stopped(pid: int) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    raise LaunchCheckError("The Core outlived its app.")


def launch(
    executable: Path,
    support: Path,
    log: Path,
    previous: tuple[tuple[str, str], set[str], int] | None = None,
    screenshot: Path | None = None,
) -> tuple[tuple[str, str], set[str], int]:
    registry = support / "core" / "clients.json"
    ledger = registry.with_suffix(".nonces")
    with (
        log.open("ab") as output,
        subprocess.Popen([executable], env=launch_environment(), stdout=output, stderr=subprocess.STDOUT) as app,  # noqa: S603 (locally built Atlas app)
    ):
        try:
            pid = wait_for(lambda: core_pid(support), "The packaged app did not start its Core.", app)
            owner = wait_for(lambda: read_owner(registry), "The packaged app did not enrol its first owner.", app)
            old_requests: set[str] = set()
            if previous is not None:
                previous_owner, old_requests, previous_pid = previous
                if owner != previous_owner or pid == previous_pid:
                    raise LaunchCheckError("Relaunch did not preserve the owner and start a fresh Core.")
            # A nonce is committed only after the Core verifies the signature against the enrolled public key.
            wait_for(
                lambda: signed_requests(ledger, owner[0]) - old_requests or None,
                "The packaged app did not authenticate with its enrolled owner after launch.",
                app,
            )
            if screenshot is not None:
                try:
                    subprocess.run(["/usr/sbin/screencapture", "-x", str(screenshot)], check=False, timeout=10)  # noqa: S603 (fixed system executable)
                except (OSError, subprocess.TimeoutExpired):
                    print("Atlas launch screenshot is unavailable.")
        finally:
            if app.poll() is None:
                app.terminate()
            try:
                app.wait(timeout=25)
            except subprocess.TimeoutExpired:
                app.kill()
                app.wait()
                raise LaunchCheckError("The packaged app did not quit in time.") from None
    check_core_stopped(pid)
    # Capture the entire first run after it has stopped. A late nonce from that run cannot satisfy relaunch.
    return owner, signed_requests(ledger, owner[0]), pid


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ["--runtime-only"]:
            (path,) = argv[1:]
            check_runtime(Path(path))
            print("The app bundle loaded its own Python, contracts and SQLCipher.")
            return 0
        bundle, log, screenshot = map(Path, argv)
        support = Path.home() / "Library" / "Application Support" / "Atlas"
        if support.exists() or support.is_symlink():
            raise LaunchCheckError("The packaged launch check needs a clean Atlas profile.")
        check_runtime(bundle)
        print("The relocated app loaded its own Python, contracts and SQLCipher.")
        executable = bundle / "Contents/MacOS/Atlas"
        first = launch(executable, support, log, screenshot=screenshot)
        print("The packaged app enrolled one owner, authenticated and stopped the Core on quit.")
        launch(executable, support, log, previous=first)
        print("The packaged app restarted the Core and authenticated again with the same owner.")
        return 0
    except LaunchCheckError as error:
        print(error, file=sys.stderr)
    except (OSError, ValueError, TypeError, AttributeError):
        print("The packaged launch check could not read or start its test fixture.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
