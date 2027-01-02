"""PRD-3-04, portable part: the boot service definition, the relay-address wait and first-owner enrolment under apps/host. No launchd and no Mac here."""

from __future__ import annotations

import base64
import plistlib
import sys
import tempfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_client import atlas_client

from atlas_core.launcher import CoreProcess

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "host"))
import first_owner
import install_service
import run_core

FACTORY = "core_factory:build_config"


def test_the_agent_starts_at_login_restarts_only_after_a_crash_and_holds_no_secret(tmp_path):
    out = tmp_path / "app.atlas.core.plist"
    args = ["--data-dir", str(tmp_path / "core"), "--relay-bind", "100.64.0.1:8765", "--output", str(out)]
    assert install_service.main(args) == 0
    document = plistlib.loads(out.read_bytes())
    assert document["RunAtLoad"] is True and document["KeepAlive"] == {"Crashed": True} and document["EnvironmentVariables"] == {}
    assert Path(document["ProgramArguments"][0]).is_absolute() and document["ProgramArguments"][1].endswith("run_core.py")
    assert out.stat().st_mode & 0o077 == 0
    assert install_service.main(args) == 1  # an existing definition is not replaced without --force
    assert install_service.install_path(Path("/h")) == Path("/h/Library/LaunchAgents/app.atlas.core.plist")


@pytest.mark.parametrize("bind", ["0.0.0.0:8765", "8.8.8.8:8765", "example.com:8765"])
def test_a_public_or_wildcard_relay_address_is_refused_before_anything_is_written(bind, tmp_path):
    out = tmp_path / "agent.plist"
    with pytest.raises(SystemExit):
        install_service.main(["--data-dir", str(tmp_path), "--relay-bind", bind, "--output", str(out)])
    assert not out.exists()
    with pytest.raises(SystemExit):
        run_core.parse(["--data-dir", str(tmp_path), "--relay-bind", bind])


def test_the_wrapper_waits_a_bounded_time_for_the_address_and_passes_the_core_its_options(tmp_path):
    seen = iter([False, False, True])
    assert run_core.wait_for("100.64.0.1", 60, present=lambda _: next(seen), sleep=lambda _: None) is True
    assert run_core.wait_for("100.64.0.1", 0, present=lambda _: False, sleep=lambda _: None) is False
    assert run_core.address_present("127.0.0.1") is True
    command = run_core.serve_command("/py", tmp_path, "127.0.0.1:8765", ["--documents-source", "documents=/d"])
    assert command[1:3] == ["-m", "atlas_core.serve"] and command[-4:] == ["--relay-bind", "127.0.0.1:8765", "--documents-source", "documents=/d"]


def test_the_mac_apps_key_becomes_owner_once_and_then_works_without_a_code():
    data = Path(tempfile.mkdtemp(prefix="atl")) / "c"  # short: a Unix socket path is limited
    key, other = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    assert first_owner.run(data, "owner-mac-synthetic", public, config_factory=FACTORY) is True
    second = base64.b64encode(other.public_key().public_bytes_raw()).decode()
    assert first_owner.run(data, "owner-mac-second", second, config_factory=FACTORY) is False  # an owner exists: refused
    core = CoreProcess(data, data / "core.sock", config_factory=FACTORY, allow_custom_factory=True)  # as after a reboot
    core.start()
    try:
        owner = atlas_client.AtlasClient(str(data / "core.sock"), key, "owner-mac-synthetic")
        assert owner._json("GET", "/v1/devices") == {"devices": []}
    finally:
        core.stop()
