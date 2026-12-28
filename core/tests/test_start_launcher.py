"""SCR-07: the owner starts the website with one double-click file. It updates the code first and remembers the documents folder.
Checks the launcher file as it is in the repository. Synthetic folder only; the site is not started."""

import os
import signal
import subprocess
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parents[2] / "scripts" / "start_atlas.command"


def test_the_launcher_exists_and_is_executable():
    assert LAUNCHER.is_file()
    assert os.access(LAUNCHER, os.X_OK)


def test_the_launcher_has_valid_bash_syntax():
    assert subprocess.run(["bash", "-n", str(LAUNCHER)], capture_output=True, check=False).returncode == 0


def test_the_launcher_updates_the_code_before_starting_and_keeps_the_saved_folder():
    text = LAUNCHER.read_text()
    assert "git pull --ff-only" in text
    assert text.index("git pull --ff-only") < text.index("core/tools/atlas_core_setup.py")
    assert ".atlas_docs_folder" in text
    assert "--no-index" not in text


def test_the_launcher_starts_the_core_before_the_website_command():
    lines = LAUNCHER.read_text().splitlines()
    core = next(n for n, line in enumerate(lines) if "apps/host/run_core.py" in line and "--data-dir" in line)
    website = next(n for n, line in enumerate(lines) if "core/tools/atlas_core_setup.py --core-data" in line)
    assert core < website
    assert "core.sock" in "\n".join(lines[:website]) and "kill -0" in "\n".join(lines[:website])  # waits for the socket; only starts when none is up


def test_the_launcher_uses_the_saved_folder_without_asking(tmp_path):
    home = tmp_path / "home"
    docs = tmp_path / "docs"
    home.mkdir()
    docs.mkdir()
    (home / ".atlas_docs_folder").write_text(str(docs))
    env = {**os.environ, "HOME": str(home), "ATLAS_NO_UPDATE": "1", "ATLAS_NO_SETUP": "1"}  # never pull or install in the checkout under test
    proc = subprocess.Popen(
        ["bash", str(LAUNCHER)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        text=True,
        start_new_session=True,
    )
    try:
        output = ""
        for _ in range(20):  # the launcher prints a header before the folder line
            line = proc.stdout.readline()
            output += line
            if not line or "Using folder:" in line:
                break
    finally:
        os.killpg(proc.pid, signal.SIGTERM)  # stop the website process the launcher started, too
        proc.wait(timeout=10)
    assert f"Using folder: {docs}" in output


def test_a_failed_update_prints_one_plain_line_and_the_tests_can_skip_it():
    text = LAUNCHER.read_text()
    assert "git pull --ff-only --quiet 2>/dev/null ||" in text  # git's own error lines are not shown
    assert '[ -z "$ATLAS_NO_UPDATE" ]' in text


def _launcher_copy(tmp_path):
    """A copy of the launcher inside a throwaway repository root, so set-up can never touch the real checkout."""
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "start_atlas.command").write_text(LAUNCHER.read_text(encoding="utf-8"), encoding="utf-8")
    return root


def _run_launcher(root, home, path):
    env = {**os.environ, "HOME": str(home), "ATLAS_NO_UPDATE": "1", "PATH": path}
    return subprocess.run(
        ["bash", str(root / "scripts" / "start_atlas.command")], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=60, check=False
    )


def test_an_unmarked_env_folder_is_never_deleted(tmp_path):
    """Review finding (21 Dec 2026): the set-up must not delete a folder that is not Atlas's."""
    root = _launcher_copy(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    sentinel = root / ".atlas-venv" / "owner-file.txt"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text("synthetic sentinel", encoding="utf-8")
    result = _run_launcher(root, home, os.environ["PATH"])
    assert sentinel.read_text(encoding="utf-8") == "synthetic sentinel"
    assert "is not Atlas's" in result.stdout
    assert not (root / ".atlas-venv" / ".atlas-owned").exists()


def test_a_broken_marked_env_is_moved_aside_not_deleted_and_nothing_is_switched_over(tmp_path):
    """A marked but broken set-up is kept under a new name; a failed install never replaces it."""
    root = _launcher_copy(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    env = root / ".atlas-venv"
    (env / "bin").mkdir(parents=True)
    (env / ".atlas-owned").write_text("", encoding="utf-8")
    (env / "bin" / "python3").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (env / "bin" / "python3").chmod(0o755)
    (env / "owner-note.txt").write_text("synthetic sentinel", encoding="utf-8")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name in ("python3", "python3.11", "python3.12", "python3.13", "python3.14"):
        (fake_bin / name).write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (fake_bin / name).chmod(0o755)
    result = _run_launcher(root, home, f"{fake_bin}:/usr/bin:/bin")
    kept = list(root.glob(".atlas-venv.broken-*"))
    assert len(kept) == 1 and (kept[0] / "owner-note.txt").read_text(encoding="utf-8") == "synthetic sentinel"
    assert not env.exists()
    assert "Python 3.11 or newer is needed" in result.stdout
