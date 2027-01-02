"""UC-L17 / SCR-07: the checkout launcher's update is signed, compatibility-checked, backed up where needed and rolled back.

Runs the real launcher and the real updater against throwaway git repositories with synthetic signing keys. Nothing in this checkout changes."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from atlas_core.app import current_schemas

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="ssh-keygen signs the synthetic releases")


def _run(*args: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), cwd=cwd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120, check=False)


def _ok(*args: str, cwd: Path) -> str:
    done = _run(*args, cwd=cwd)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


class World:
    """A publisher repository, the owner's clone of it, and the owner's home folder."""

    def __init__(self, tmp: Path) -> None:
        self.home, self.published, self.installed = tmp / "home", tmp / "published", tmp / "installed copy"
        self.home.mkdir()
        self.data = self.home / "Library" / "Application Support" / "Atlas" / "Core"
        self.key, self.other = self._key(tmp / "release_key"), self._key(tmp / "other_key")
        self.published.mkdir()
        _ok("git", "init", "-q", "-b", "main", cwd=self.published)
        for name in ("user.name=Synthetic", "user.email=release@example.invalid"):
            _ok("git", "config", *name.split("="), cwd=self.published)
        for relative in ("scripts/start_atlas.command", "scripts/rollback_atlas.command", "core/tools/atlas_update.py"):
            (self.published / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, self.published / relative)
        (self.published / "core/release_schemas.json").write_text(json.dumps({"records": 1}))
        self.first = self.publish("one", key=self.key)
        _ok("git", "clone", "-q", str(self.published), str(self.installed), cwd=tmp)
        stub = self.installed / ".atlas-venv" / "bin" / "python3"  # the launcher's last line starts this; here it does nothing
        stub.parent.mkdir(parents=True)
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        self.trust(self.key)

    def _key(self, path: Path) -> Path:
        _ok("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path), cwd=path.parent)
        return path

    def trust(self, key: Path) -> None:
        signers = self.home / ".atlas_release_signers"
        signers.write_text("release@example.invalid " + key.with_suffix(".pub").read_text())
        signers.chmod(0o600)

    def publish(self, text: str, *, key: Path | None, schemas: dict | None = None, source: str = "VALUE = 1\n") -> str:
        (self.published / "version.txt").write_text(text)
        (self.published / "core/tools/feature.py").write_text(source)
        if schemas is not None:
            (self.published / "core/release_schemas.json").write_text(json.dumps(schemas))
        _ok("git", "add", "-A", cwd=self.published)
        sign = (
            ["-c", "commit.gpgsign=false"]
            if key is None
            else ["-c", "gpg.format=ssh", "-c", "gpg.ssh.program=ssh-keygen", "-c", f"user.signingkey={key}", "-c", "commit.gpgsign=true"]
        )
        _ok("git", *sign, "commit", "-q", "-m", text, cwd=self.published)
        return _ok("git", "rev-parse", "HEAD", cwd=self.published)

    def env(self) -> dict[str, str]:
        kept = {k: v for k, v in os.environ.items() if not k.startswith(("ATLAS_", "GIT_"))}
        return {**kept, "HOME": str(self.home), "ATLAS_NO_SETUP": "1"}

    def start(self) -> str:
        done = _run("bash", "scripts/start_atlas.command", cwd=self.installed, env=self.env())
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    def updater(self, action: str) -> subprocess.CompletedProcess:
        return _run("python3", "core/tools/atlas_update.py", action, "--git", "git", "--repo", str(self.installed), cwd=self.installed, env=self.env())

    def head(self) -> str:
        return _ok("git", "rev-parse", "HEAD", cwd=self.installed)

    def backups(self) -> list[Path]:
        return sorted(self.data.parent.glob("Core.before-update-*")) if self.data.parent.exists() else []


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_a_signed_compatible_release_is_installed_and_can_be_rolled_back(world):
    second = world.publish("two", key=world.key)
    assert "Atlas was updated." in world.start() and world.head() == second
    done = world.updater("rollback")
    assert done.returncode == 0 and world.head() == world.first, done.stdout
    assert "was rolled back" in world.start() and world.head() == world.first  # not taken again
    third = world.publish("three", key=world.key)
    world.start()
    assert world.head() == third


@pytest.mark.parametrize("signer", [None, "other"])
def test_an_unsigned_or_wrongly_signed_release_is_not_installed(world, signer):
    world.publish("two", key=None if signer is None else world.other)
    output = world.start()
    assert "not signed with the installed release key" in output and world.head() == world.first


def test_with_no_release_key_nothing_is_updated(world):
    (world.home / ".atlas_release_signers").unlink()
    world.publish("two", key=world.key)
    assert "no release key is installed" in world.start() and world.head() == world.first


def test_the_launchers_pull_itself_refuses_an_unsigned_commit(world):
    world.publish("two", key=None)
    line = 'eval "$(python3 core/tools/atlas_update.py git-env)"; git pull --ff-only --quiet'
    assert _run("bash", "-c", line, cwd=world.installed, env=world.env()).returncode != 0
    assert world.head() == world.first
    world.publish("three", key=world.key)
    assert _run("bash", "-c", line, cwd=world.installed, env=world.env()).returncode == 0


@pytest.mark.parametrize("schemas", [{"records": 0}, {"tasks": 4}])
def test_a_release_that_cannot_read_the_installed_data_is_refused(world, schemas):
    world.publish("two", key=world.key, schemas=schemas)
    assert "cannot read the data" in world.start() and world.head() == world.first


def test_a_schema_change_takes_a_verified_backup_first_and_rollback_is_then_refused(world):
    world.data.mkdir(parents=True)
    (world.data / "records.db").write_bytes(b"synthetic ciphertext")
    second = world.publish("two", key=world.key, schemas={"records": 2})
    world.start()
    assert world.head() == second
    [copy] = world.backups()
    assert (copy / "records.db").read_bytes() == b"synthetic ciphertext"
    done = world.updater("rollback")
    assert done.returncode == 1 and "cannot read the data" in done.stdout and world.head() == second


def test_an_ordinary_release_takes_no_backup(world):
    world.data.mkdir(parents=True)
    world.publish("two", key=world.key)
    world.start()
    assert world.backups() == []


def test_no_update_while_atlas_holds_its_data(world):
    import fcntl

    world.data.mkdir(parents=True)
    with (world.data / "core.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        world.publish("two", key=world.key, schemas={"records": 2})
        assert "still running" in world.start() and world.head() == world.first


def test_a_release_that_fails_its_health_check_is_rolled_back(world):
    world.publish("two", key=world.key, source="def broken(:\n")
    assert "went back to the previous version" in world.start() and world.head() == world.first
    assert (world.installed / "version.txt").read_text() == "one"


def test_an_interrupted_update_is_checked_at_the_next_start(world):
    world.publish("two", key=world.key, source="def broken(:\n")
    assert world.updater("prepare").returncode == 0
    _ok("git", "pull", "-q", "--ff-only", cwd=world.installed)  # the launcher stopped here, before `confirm`
    assert world.updater("confirm").returncode == 0 and world.head() == world.first


def test_a_rollback_never_overwrites_the_owners_own_edit(world):
    second = world.publish("two", key=world.key)
    world.start()
    (world.installed / "version.txt").write_text("owner edit")
    assert world.updater("rollback").returncode == 1
    assert world.head() == second and (world.installed / "version.txt").read_text() == "owner edit"


def test_the_declared_schemas_are_the_cores_own():
    assert json.loads((ROOT / "core/release_schemas.json").read_text()) == current_schemas()


def test_the_updater_runs_only_the_source_control_program_the_launcher_names(world):
    world.publish("two", key=world.key)
    done = _run("python3", "core/tools/atlas_update.py", "prepare", "--repo", str(world.installed), cwd=world.installed, env=world.env())
    assert done.returncode == 2 and "--git is required" in done.stderr  # no program is named inside the module
    assert world.updater("prepare").returncode == 0  # the launcher's own `--git git` still works
    assert world.head() == world.first


def test_an_unusable_source_control_program_fails_closed_and_changes_nothing(world):
    world.publish("two", key=world.key)
    args = ("python3", "core/tools/atlas_update.py", "prepare", "--git", "no-such-program-atlas", "--repo", str(world.installed))
    done = _run(*args, cwd=world.installed, env=world.env())
    assert done.returncode == 1 and "Could not update" in done.stdout
    assert world.head() == world.first and not (world.home / ".atlas_update.json").exists()
