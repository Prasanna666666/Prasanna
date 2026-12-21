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
    assert text.index("git pull --ff-only") < text.index("core/tools/atlas_web.py")
    assert ".atlas_docs_folder" in text
    assert "--no-index" not in text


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
