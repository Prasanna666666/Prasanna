"""SCR-07: the launcher's shell lines are run, not only read, with folder names that hold spaces and shell characters, in a throwaway copy.

The first test records what the launcher passes to Python. The second is a dry run: the real launcher, the real setup step and the real
website, with a synthetic home folder. Nothing is installed, no browser is opened (the link is written to a file) and no Mac behaviour is
claimed. Here the Core refuses to start (it needs the Mac's providers), so the website runs without it."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import pytest

CORE = Path(__file__).resolve().parents[1]
LAUNCHER = CORE.parent / "scripts" / "start_atlas.command"
ODD = "My Papers (2026) & $HOME `x`; 'quoted'"


def _root(tmp_path: Path, python: str) -> Path:
    """A throwaway repository root (its own name has a space) with a stand-in for the private environment's python3."""
    root = tmp_path / "copy of repo"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / LAUNCHER.name).write_bytes(LAUNCHER.read_bytes())
    stub = root / ".atlas-venv" / "bin" / "python3"
    stub.parent.mkdir(parents=True)
    stub.write_text(python, encoding="utf-8")
    stub.chmod(0o755)
    return root


def _env(home: Path, **extra: str) -> dict[str, str]:
    kept = {key: value for key, value in os.environ.items() if key != "ATLAS_RECORDS_DIR"}
    return {**kept, "HOME": str(home), "ATLAS_NO_UPDATE": "1", "ATLAS_NO_SETUP": "1", **extra}


def _recorded(tmp_path: Path, home: Path, **env: str) -> tuple[list[str], str]:
    record = tmp_path / "argv.json"
    stub = f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -c \'import json,sys; json.dump(sys.argv[1:], open({json.dumps(str(record))}, "w"))\' "$@"\n'
    root = tmp_path / "copy of repo"
    if not root.exists():
        _root(tmp_path, stub)
    done = subprocess.run(
        ["bash", str(root / "scripts" / LAUNCHER.name)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=_env(home, **env),
        timeout=60,
        check=False,
    )
    assert done.returncode == 0 and done.stderr == "", done.stderr
    return json.loads(record.read_text(encoding="utf-8")), done.stdout


def test_folders_with_spaces_and_shell_characters_reach_python_as_single_arguments(tmp_path):
    home = tmp_path / "synthetic home"
    docs, photos, records = tmp_path / ODD, tmp_path / "Holiday photos", tmp_path / "plain records"
    home.mkdir()
    (home / ".atlas_docs_folder").write_text(str(docs), encoding="utf-8")
    (home / ".atlas_photos_folder").write_text(str(photos), encoding="utf-8")
    argv, output = _recorded(tmp_path, home, ATLAS_RECORDS_DIR=str(records))
    core_data = f"{home}/Library/Application Support/Atlas/Core"
    assert argv == [
        "core/tools/atlas_core_setup.py", "--core-data", core_data, "--",
        "--docs", str(docs), "--photos", str(photos), "--records", str(records), "--open",
    ]  # fmt: skip
    assert f"Using folder: {docs}\n" in output and f"Using photo folder: {photos}\n" in output


def test_with_nothing_saved_the_first_run_makes_the_default_folder_and_asks_for_setup(tmp_path):
    home = tmp_path / "synthetic home"
    home.mkdir()
    argv, _ = _recorded(tmp_path, home)
    assert argv[-4:] == ["--docs", f"{home}/Atlas Documents", "--open", "--setup"] and (home / "Atlas Documents").is_dir()
    assert "--records" not in argv and "--photos" not in argv and "" not in argv


def _wait_for(path: Path, process: subprocess.Popen, output: Path) -> str:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8").endswith("\n"):
            return path.read_text(encoding="utf-8").strip()
        assert process.poll() is None, output.read_text(encoding="utf-8")
        time.sleep(0.1)
    raise AssertionError(output.read_text(encoding="utf-8"))


def _request(port: int, method: str, path: str, cookie: str = "", form: dict[str, str] | None = None) -> tuple[int, dict[str, str], str]:
    connection = HTTPConnection("127.0.0.1", port, timeout=30)
    headers = {"Cookie": cookie} if cookie else {}
    body = None
    if form is not None:
        headers["Content-Type"], body = "application/x-www-form-urlencoded", urlencode(form)
    connection.request(method, path, body, headers)
    reply = connection.getresponse()
    text = reply.read().decode()
    connection.close()
    return reply.status, dict(reply.getheaders()), text


@pytest.mark.skipif(sys.platform != "linux", reason="on a Mac the real Core would use the owner's Keychain; this dry run must not")
def test_a_dry_run_opens_settings_first_and_the_saved_folder_is_used_next_time(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    python_path = os.pathsep.join(str(p) for p in (CORE / "src", CORE.parent / "kit" / "src", CORE / "client"))
    root = _root(tmp_path, f'#!/bin/sh\nPYTHONPATH={shlex.quote(python_path)} exec {shlex.quote(sys.executable)} "$@"\n')
    tools = root / "core" / "tools"
    tools.mkdir(parents=True)
    (tools / "atlas_core_setup.py").symlink_to(CORE / "tools" / "atlas_core_setup.py")  # the real setup step
    (tools / "atlas_web.py").write_text(  # the real website; only the port differs, so a running copy of Atlas is not disturbed
        f"import sys\nsys.path.insert(0, {json.dumps(str(CORE / 'tools'))})\nimport atlas_web\natlas_web.PORT = {port}\nraise SystemExit(atlas_web.main())\n",
        encoding="utf-8",
    )
    home, docs = tmp_path / "synthetic home", tmp_path / ODD
    home.mkdir()
    docs.mkdir()
    link_file, browser = tmp_path / "opened-link", tmp_path / "browser.sh"
    browser.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$1\" > {shlex.quote(str(link_file))}\n", encoding="utf-8")
    browser.chmod(0o755)

    def start(name: str) -> tuple[subprocess.Popen, Path, str]:
        link_file.unlink(missing_ok=True)
        output = tmp_path / name
        with output.open("w", encoding="utf-8") as sink:
            process = subprocess.Popen(
                ["bash", str(root / "scripts" / LAUNCHER.name)], stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                env=_env(home, BROWSER=f"{browser} %s", PYTHONUNBUFFERED="1"), start_new_session=True,
            )  # fmt: skip
        return process, output, _wait_for(link_file, process, output)

    def stop(process: subprocess.Popen) -> None:
        os.killpg(process.pid, signal.SIGTERM)  # the launcher and everything it started
        process.wait(timeout=30)

    def follow(link: str) -> tuple[str, str]:
        parts = urlsplit(link)
        status, headers, _ = _request(port, "GET", f"{parts.path}?{parts.query}")
        assert status == 303
        return headers["Location"], headers["Set-Cookie"].split(";")[0]

    process, _, link = start("first.log")
    try:
        assert urlsplit(link).path == "/settings"
        location, cookie = follow(link)
        assert location == "/settings"
        status, _, page = _request(port, "GET", location, cookie)
        assert status == 200 and f"title='{home}/Atlas Documents'" in page
        status, headers, _ = _request(port, "POST", "/setup/save", cookie, {"docs": str(docs), "photos": ""})
        assert status == 303 and "Saved." in headers["Location"].replace("%20", " ")
        assert (home / ".atlas_docs_folder").read_text(encoding="utf-8") == str(docs)
    finally:
        stop(process)

    process, output, link = start("second.log")
    try:
        assert urlsplit(link).path == "/"  # the first-run link is used only while nothing is saved
        location, cookie = follow(link)
        status, _, page = _request(port, "GET", "/settings", cookie)
        assert status == 200 and "My Papers (2026) &amp; $HOME `x`; &#x27;quoted&#x27;'" in page
        assert f"Using folder: {docs}\n" in output.read_text(encoding="utf-8")
    finally:
        stop(process)


def test_a_set_up_that_cannot_install_is_not_switched_over_and_says_so(tmp_path):
    """SCR-07: the real one-time set-up runs the launcher's real install line on a copy of the source; with no package index it must fail,
    print its one plain line, and leave no environment behind. Offline and synthetic: nothing is downloaded, nothing in the checkout changes."""
    root = tmp_path / "copy of repo"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / LAUNCHER.name).write_bytes(LAUNCHER.read_bytes())
    for folder in ("kit", "core"):
        shutil.copytree(
            CORE.parent / folder,
            root / folder,
            ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", ".pytest_cache", ".venv", ".atlas-venv*"),
        )
    home = tmp_path / "synthetic home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "ATLAS_NO_UPDATE": "1", "PIP_NO_INDEX": "1", "PIP_RETRIES": "0", "PIP_TIMEOUT": "5",
           "PIP_DISABLE_PIP_VERSION_CHECK": "1"}  # fmt: skip
    env.pop("ATLAS_NO_SETUP", None)
    done = subprocess.run(
        ["bash", str(root / "scripts" / LAUNCHER.name)], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=600, check=False
    )
    assert done.returncode == 1
    assert "Set-up did not finish (check your internet connection). Nothing was switched over." in done.stdout
    assert not (root / ".atlas-venv").exists()
    assert not (home / ".atlas_docs_folder").exists()
