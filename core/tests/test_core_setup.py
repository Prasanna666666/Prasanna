"""The hidden first-run setup for the website's Core link (owner decision 21 Dec 2026). Synthetic only: a fake Core process, a fake client, temporary key files."""

import os
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_setup
from atlas_core_link import LinkError, load_owner_key

# like the real Core (serve.py), it reads the code, closes stdin and keeps serving until it is stopped
FAKE_CORE = "import sys, time\ncode = sys.stdin.readline().strip()\nassert len(code) >= 16\nprint('READY', flush=True)\ntime.sleep(60)\n"


def fake_command(tmp_path, source=FAKE_CORE):
    script = tmp_path / "fake_core.py"
    script.write_text(source, encoding="utf-8")
    return [sys.executable, str(script)]


def test_the_owner_key_is_made_once_private_and_never_overwritten(tmp_path):
    key = tmp_path / "website.key"
    assert atlas_core_setup.write_owner_key(key) is True
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    first = key.read_bytes()
    assert len(first) == 32
    assert atlas_core_setup.write_owner_key(key) is False
    assert key.read_bytes() == first
    load_owner_key(key)  # the website can read it back


def test_a_symlink_in_place_of_the_key_is_refused(tmp_path):
    real = tmp_path / "elsewhere.key"
    real.write_bytes(os.urandom(32))
    link = tmp_path / "website.key"
    link.symlink_to(real)
    with pytest.raises(FileExistsError):
        atlas_core_setup.write_owner_key(link)
    assert real.read_bytes() != b""  # the target is untouched


def test_the_core_starts_only_when_it_reports_ready(tmp_path):
    process, code = atlas_core_setup.start_core(fake_command(tmp_path))
    try:
        assert len(code) >= 16 and process.poll() is None
    finally:
        process.terminate()
        process.wait()


def test_a_core_that_does_not_report_ready_is_refused(tmp_path):
    with pytest.raises(LinkError, match="did not start"):
        atlas_core_setup.start_core(fake_command(tmp_path, "import sys\nsys.stdin.read()\n"), timeout=5)


def test_the_code_is_never_written_to_disk_or_printed(tmp_path, capfd):
    process, code = atlas_core_setup.start_core(fake_command(tmp_path))
    process.terminate()
    process.wait()
    out, err = capfd.readouterr()
    assert code not in out and code not in err
    assert code not in [p.read_text(errors="ignore") for p in tmp_path.iterdir() if p.is_file()]


def test_first_run_enrols_the_website_with_the_code_and_later_runs_do_not(tmp_path):
    seen, enrolled = [], []

    class FakeClient:
        def __init__(self, socket_path, key, client_id, **kwargs):
            seen.append(("init", client_id))

        def get(self, target):
            from atlas_client import ClientError

            if enrolled:
                return {"grants": [], "sources": [], "explanation": {}}  # the Core knows this key as owner
            raise ClientError("forbidden", "not enrolled yet")

        def enrol_self(self, role="owner", bootstrap_code=None):
            seen.append(("enrol", bool(bootstrap_code)))
            enrolled.append(True)
            return {}

    key = tmp_path / "website.key"
    socket = tmp_path / "core.sock"
    first = atlas_core_setup.setup(fake_command(tmp_path), socket, key, client_factory=FakeClient)
    first.terminate()
    first.wait()
    assert ("enrol", True) in seen and ("init", "atlas-website") in seen
    seen.clear()
    second = atlas_core_setup.setup(fake_command(tmp_path), socket, key, client_factory=FakeClient)
    second.terminate()
    second.wait()
    assert [s for s in seen if s[0] == "enrol"] == []  # the Core already knows the key: nothing is enrolled again


def test_if_the_core_cannot_start_the_website_still_runs_on_the_exported_files(tmp_path, monkeypatch, capsys):
    launched = []
    monkeypatch.setattr(atlas_core_setup.subprocess, "call", lambda args, **kwargs: launched.append(args) or 0)
    failing = [sys.executable, "-c", "import sys; sys.exit(3)"]
    monkeypatch.setattr(atlas_core_setup, "core_command", lambda python, data, sock, docs=None, photos=None: failing)
    status = atlas_core_setup.run(sys.executable, tmp_path / "core", ["--docs", "x"])
    assert status == 0
    assert launched and "--core-socket" not in launched[0]
    assert "exported files" in capsys.readouterr().out


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_a_failed_enrolment_is_retried_with_the_same_key_on_the_next_run(tmp_path):
    key = tmp_path / "website.key"
    socket = tmp_path / "core.sock"
    attempts, enrolled = [], []

    class FlakyClient:
        def __init__(self, socket_path, key_value, client_id, **kwargs):
            pass

        def get(self, target):
            from atlas_client import ClientError

            if enrolled:
                return {"grants": [], "sources": [], "explanation": {}}
            raise ClientError("forbidden", "not enrolled yet")

        def enrol_self(self, role="owner", bootstrap_code=None):
            attempts.append(bootstrap_code)
            if len(attempts) == 1:
                raise OSError("synthetic enrolment failure")
            enrolled.append(True)
            return {}

    with pytest.raises(OSError):
        atlas_core_setup.setup(fake_command(tmp_path), socket, key, client_factory=FlakyClient)
    assert key.exists() and not (tmp_path / atlas_core_setup.ENROLLED_MARKER).exists()
    process = atlas_core_setup.setup(fake_command(tmp_path), socket, key, client_factory=FlakyClient)
    process.terminate()
    process.wait()
    assert len(attempts) == 2 and (tmp_path / atlas_core_setup.ENROLLED_MARKER).exists()
    attempts.clear()
    again = atlas_core_setup.setup(fake_command(tmp_path), socket, key, client_factory=FlakyClient)
    again.terminate()
    again.wait()
    assert attempts == []  # enrolled once: no more enrolment


def test_a_core_that_starts_but_cannot_be_enrolled_is_stopped_and_reaped(tmp_path):
    pid_file = tmp_path / "pid.txt"
    source = f"import os, sys, time\nsys.stdin.readline()\nopen({str(pid_file)!r}, 'w').write(str(os.getpid()))\nprint('READY', flush=True)\ntime.sleep(60)\n"

    class RefusingClient:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, target):
            from atlas_client import ClientError

            raise ClientError("forbidden", "not enrolled yet")

        def enrol_self(self, role="owner", bootstrap_code=None):
            raise OSError("synthetic refusal")

    with pytest.raises(OSError):
        atlas_core_setup.setup(fake_command(tmp_path, source), tmp_path / "core.sock", tmp_path / "website.key", client_factory=RefusingClient)
    pid = int(pid_file.read_text())
    assert not _alive(pid)  # stopped and reaped, not left running


def test_a_silent_core_times_out_and_is_stopped(tmp_path):
    pid_file = tmp_path / "pid.txt"
    source = f"import os, sys, time\nsys.stdin.readline()\nopen({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n"
    started = time.monotonic()
    with pytest.raises(LinkError, match="did not start"):
        atlas_core_setup.start_core(fake_command(tmp_path, source), timeout=1.0)
    assert time.monotonic() - started < 10  # the deadline is enforced, not waited out
    assert not _alive(int(pid_file.read_text()))


def test_a_partial_line_without_a_newline_cannot_hang_the_start(tmp_path):
    source = "import sys, time\nsys.stdin.readline()\nsys.stdout.write('REA')\nsys.stdout.flush()\ntime.sleep(60)\n"
    started = time.monotonic()
    with pytest.raises(LinkError, match="did not start"):
        atlas_core_setup.start_core(fake_command(tmp_path, source), timeout=1.0)
    assert time.monotonic() - started < 10


def test_an_enrolment_made_before_a_crash_is_recorded_not_repeated(tmp_path):
    enrolled = []

    class AlreadyOwner:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, target):
            return {"grants": [], "sources": [], "explanation": {}}  # the owner-only read succeeds

        def enrol_self(self, role="owner", bootstrap_code=None):
            enrolled.append(True)
            raise AssertionError("must not enrol again")

    key = tmp_path / "website.key"
    process = atlas_core_setup.setup(fake_command(tmp_path), tmp_path / "core.sock", key, client_factory=AlreadyOwner)
    process.terminate()
    process.wait()
    assert enrolled == [] and (tmp_path / atlas_core_setup.ENROLLED_MARKER).exists()
