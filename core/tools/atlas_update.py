"""UC-L17 / SCR-07: the checkout launcher's update is signed, compatibility-checked, backed up where needed and can be rolled back.

The launcher runs `prepare`, then `git pull --ff-only` (with signature verification on), then `confirm`. `rollback` goes back one update.
The source-control program is not named here: the launcher scripts pass it in as `--git` (see `scripts/start_atlas.command`), so no Core or tool module names it.

* **Signed.** The new commit must carry an SSH signature from a key listed in `~/.atlas_release_signers` (installed by the owner, outside the
  repository). With no such file nothing is updated: the copy already here is started.
* **Compatible.** `core/release_schemas.json` names the store schema versions a release understands. A release that does not understand every
  store of the installed one is refused.
* **Backup where needed.** When a release changes a store schema, the Core's (already encrypted) data folder is copied beside itself and every
  file's hash is compared before the update is allowed. A running Core, or a copy that does not verify, stops the update.
* **Rollback.** A release that fails its health check, or an update that was interrupted, goes back to the previous commit on its own.
  `rollback` does the same on request. A version rolled back from is not taken again until a newer one is published.

Standard library only: the launcher runs a copy of this file taken before the pull, so a broken release cannot break its own rollback.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

SIGNERS = ".atlas_release_signers"
STATE = ".atlas_update.json"
SCHEMAS = "core/release_schemas.json"
SOURCES = ("core/src", "core/tools", "kit/src")
KEEPING = "Starting with the copy on this computer."


class Refused(Exception):
    """One plain sentence for the owner."""


def signature_config(home: Path) -> list[tuple[str, str]]:
    """Git settings under which only an SSH signature from the installed release signers is accepted."""
    return [
        ("merge.verifySignatures", "true"),
        ("gpg.format", "ssh"),
        ("gpg.ssh.program", "ssh-keygen"),  # not whatever signing helper the user's own git settings name
        ("gpg.ssh.allowedSignersFile", str(home / SIGNERS)),
        ("gpg.minTrustLevel", "fully"),
        ("gpg.program", "false"),
        ("gpg.x509.program", "false"),
    ]


def _git(program: str, repo: Path, *args: str, config: list[tuple[str, str]] | None = None) -> str:
    """Run the source-control program the launcher named (`--git`); `program` is never a literal in this module."""
    options = [item for key, value in (config or []) for item in ("-c", f"{key}={value}")]
    done = subprocess.run([program, "-C", str(repo), *options, *args], capture_output=True, text=True, check=False, timeout=600)  # noqa: S603
    if done.returncode != 0:
        raise Refused(f"git {args[0]} failed.")
    return done.stdout.strip()


def _head(program: str, repo: Path) -> str:
    return _git(program, repo, "rev-parse", "--verify", "HEAD")


def _state(home: Path) -> dict:
    try:
        found = json.loads((home / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _save(home: Path, state: dict) -> None:
    staged = home / f"{STATE}.new"
    with staged.open("w", encoding="utf-8") as handle:
        json.dump(state, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(staged, home / STATE)


def require_signers(home: Path) -> None:
    """Refuse the update unless the signers file is present as a regular file."""
    try:
        info = (home / SIGNERS).lstat()
    except OSError:
        raise Refused(f"Not updating: no release key is installed (~/{SIGNERS}).") from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise Refused(f"Not updating: ~/{SIGNERS} must be your own file that no one else can write.")


def require_signature(program: str, repo: Path, home: Path, commit: str) -> None:
    """Refuse the update unless the commit carries a valid signature."""
    require_signers(home)
    try:
        _git(program, repo, "verify-commit", commit, config=signature_config(home))
    except Refused:
        raise Refused("Not updating: the new version is not signed with the installed release key.") from None


def schemas_at(program: str, repo: Path, commit: str) -> dict[str, int] | None:
    """Return the data format versions recorded at a commit, or None when they cannot be read."""
    try:
        found = json.loads(_git(program, repo, "show", f"{commit}:{SCHEMAS}"))
    except (Refused, ValueError):
        return None
    if not isinstance(found, dict) or not all(type(value) is int and value >= 0 for value in found.values()):
        return None
    return found


def require_compatible(data: dict[str, int] | None, understood: dict[str, int] | None) -> None:
    """Refuse unless this version understands every data format version the update contains."""
    if understood is None or data is None:
        raise Refused("the version does not say which data formats it understands.")
    if any(understood.get(store, -1) < version for store, version in data.items()):
        raise Refused("the version cannot read the data this computer already has.")


def _digest(path: Path) -> str:
    found = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            found.update(block)
    return found.hexdigest()


def _digests(folder: Path) -> dict[str, str]:
    return {str(path.relative_to(folder)): _digest(path) for path in folder.rglob("*") if path.is_file() and not path.is_symlink()}


def _sockets(folder: str, names: list[str]) -> list[str]:
    return [name for name in names if stat.S_ISSOCK(os.lstat(os.path.join(folder, name)).st_mode)]


def back_up(core_data: Path, commit: str) -> Path | None:
    """Copy the data folder beside itself and verify it, holding the Core's own folder lock. None when there is no data yet.
    An earlier copy is never overwritten or removed."""
    if not core_data.is_dir():
        return None
    lock = os.open(core_data / "core.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("Not updating: Atlas is still running, so its data cannot be backed up.") from None
        wanted = _digests(core_data)
        number = 1
        while (target := core_data.with_name(f"{core_data.name}.before-update-{commit[:12]}-{number}")).exists():
            if _digests(target) == wanted:
                return target
            number += 1
        staged = target.with_name(f"{target.name}.part")
        shutil.rmtree(staged, ignore_errors=True)  # only a copy this function began
        try:
            shutil.copytree(core_data, staged, symlinks=True, ignore=_sockets)
            if _digests(staged) != wanted:
                raise Refused("Not updating: the data backup did not verify.")
            os.replace(staged, target)
        except (OSError, shutil.Error):
            raise Refused("Not updating: the data backup could not be written.") from None
        finally:
            shutil.rmtree(staged, ignore_errors=True)
    finally:
        os.close(lock)
    return target


def healthy(repo: Path) -> bool:
    """Every source file compiles, and, with the launcher's environment present, the Core imports from this checkout."""
    try:
        for folder in SOURCES:
            for path in (repo / folder).rglob("*.py"):
                compile(path.read_bytes(), str(path), "exec")
    except (OSError, SyntaxError, ValueError):
        return False
    python = repo / ".atlas-venv" / "bin" / "python3"
    if not (repo / ".atlas-venv" / ".atlas-owned").is_file() or not (repo / "core/src/atlas_core").is_dir():
        return True
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(repo / folder) for folder in ("core/src", "kit/src"))}
    done = subprocess.run([str(python), "-B", "-c", "import atlas_core.app, kit"], env=env, capture_output=True, check=False, timeout=300)  # noqa: S603
    return done.returncode == 0


def _go_back(program: str, repo: Path, home: Path, state: dict, previous: str, held: str) -> None:
    _git(program, repo, "reset", "--quiet", "--keep", previous)  # `--keep` refuses rather than overwrite the owner's own changes
    _save(home, {**state, "pending": False, "previous": None, "held": held})


def confirm(program: str, repo: Path, home: Path) -> str:
    """After the pull (or at the next start, if it was interrupted): keep the new version only if it is signed, compatible and healthy."""
    state = _state(home)
    previous = state.get("previous")
    if not state.get("pending") or not previous:
        return ""
    head = _head(program, repo)
    if head == previous:
        _save(home, {**state, "pending": False, "previous": state.get("earlier")})
        return ""
    try:
        require_signature(program, repo, home, head)
        require_compatible(schemas_at(program, repo, previous), schemas_at(program, repo, head))
        if not healthy(repo):
            raise Refused("the new version did not start.")
    except (Refused, OSError, subprocess.SubprocessError):
        _go_back(program, repo, home, state, previous, head)
        return "The update failed its check, so Atlas went back to the previous version."
    _save(home, {**state, "pending": False, "held": None})
    return "Atlas was updated."


def prepare(program: str, repo: Path, home: Path, core_data: Path) -> bool:
    """True when the pull may run: a newer, signed, compatible version exists and any needed backup is verified."""
    if message := confirm(program, repo, home):
        print(message)
    require_signers(home)
    try:
        _git(program, repo, "fetch", "--quiet")
        target = _git(program, repo, "rev-parse", "--verify", "@{upstream}")
    except Refused:
        raise Refused("Could not update (no network or no branch).") from None
    head, state = _head(program, repo), _state(home)
    if target == head:
        return False
    try:
        _git(program, repo, "merge-base", "--is-ancestor", head, target)
    except Refused:
        raise Refused("Not updating: this copy has its own changes.") from None
    if target == state.get("held"):
        raise Refused("Not updating: the published version is the one that was rolled back.")
    require_signature(program, repo, home, target)
    current, offered = schemas_at(program, repo, head), schemas_at(program, repo, target)
    try:
        require_compatible(current, offered)
    except Refused as refusal:
        raise Refused(f"Not updating: {refusal}") from None
    if current != offered:
        back_up(core_data, head)
    _save(home, {**state, "previous": head, "earlier": state.get("previous"), "pending": True})
    return True


def rollback(program: str, repo: Path, home: Path) -> str:
    """Roll the program back to the previous recorded version and return a notice."""
    state = _state(home)
    previous = state.get("previous")
    head = _head(program, repo)
    if not previous or previous == head:
        raise Refused("There is no earlier update to go back to.")
    try:
        require_compatible(schemas_at(program, repo, head), schemas_at(program, repo, previous))
    except Refused as refusal:
        raise Refused(f"Not rolling back: {refusal} The data copy made before the update is beside Atlas's data folder.") from None
    _go_back(program, repo, home, state, previous, head)
    return "Atlas went back to the version before the last update."


def main(argv: list[str] | None = None) -> int:
    """Run the update command with the given arguments and return its exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("prepare", "confirm", "rollback", "git-env"))
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--core-data", type=Path, default=Path.home() / "Library" / "Application Support" / "Atlas" / "Core")
    parser.add_argument("--git", help="the source-control program to run, passed in by the launcher script")
    args = parser.parse_args(argv)
    if args.action != "git-env" and not args.git:
        parser.error("--git is required: the launcher script names the source-control program.")
    home = Path.home()
    try:
        if args.action == "git-env":  # shell lines that make the launcher's own pull refuse an unsigned commit
            settings = signature_config(home)
            print(f"export GIT_CONFIG_COUNT={len(settings)}")
            for index, (key, value) in enumerate(settings):
                quoted = value.replace("'", "'\\''")
                print(f"export GIT_CONFIG_KEY_{index}='{key}' GIT_CONFIG_VALUE_{index}='{quoted}'")
            return 0
        if args.action == "prepare":
            return 0 if prepare(args.git, args.repo, home, args.core_data) else 1
        message = confirm(args.git, args.repo, home) if args.action == "confirm" else rollback(args.git, args.repo, home)
    except Refused as refusal:
        print(f"{refusal} {KEEPING}" if args.action == "prepare" else str(refusal))
        return 1
    except (OSError, subprocess.SubprocessError):
        print(f"Could not update. {KEEPING}")
        return 1
    if message:
        print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
