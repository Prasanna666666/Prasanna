"""PRD-3-05: off this machine the relay is reached on a private address over TLS with a pinned certificate; removing the device ends its access;
a lost or wrong certificate sends nothing."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import ssl
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core.relay import Relay, own_certificate
from atlas_core.serve import _start_relay

HELPER = Path(__file__).parent / "relay_netns_fixture.py"


def _namespaces_work() -> bool:
    return (
        sys.platform.startswith("linux")
        and shutil.which("unshare") is not None
        and subprocess.run(["unshare", "-n", "true"], capture_output=True, check=False).returncode == 0
    )


def test_atlas_makes_one_certificate_per_address_and_keeps_its_key_private(tmp_path):
    certificate, key, digest = own_certificate(tmp_path, "10.1.2.3")
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert own_certificate(tmp_path, "10.1.2.3") == (certificate, key, digest)  # reused across restarts, so paired devices keep working
    assert own_certificate(tmp_path, "10.1.2.4")[2] != digest
    der = ssl.PEM_cert_to_DER_cert(certificate.read_text())
    assert hashlib.sha256(der).hexdigest() == own_certificate(tmp_path, "10.1.2.4")[2]


def test_loopback_stays_plain_and_a_public_address_gets_no_certificate_or_listener(tmp_path):
    local = _start_relay("127.0.0.1:0", tmp_path / "s", identity_dir=tmp_path)
    try:
        assert local is not None and local.tls is None and local.pinned_sha256 is None
    finally:
        local.close()
    assert _start_relay("8.8.8.8:8443", tmp_path / "s", identity_dir=tmp_path) is None
    assert list(tmp_path.glob("relay-*.pem")) == []


def test_the_pairing_offer_carries_the_certificate_digest_only_when_atlas_made_it(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        owner = world.client()
        assert "tls_certificate_sha256" not in owner.open_pairing_offer()
        core.device_operations.relay_certificate_sha256 = "a" * 64
        assert owner.open_pairing_offer()["tls_certificate_sha256"] == "a" * 64
    finally:
        world.close()


def test_a_client_refuses_a_relay_whose_certificate_is_not_the_pinned_one(tmp_path):
    certificate, key, digest = own_certificate(tmp_path, "127.0.0.1")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    relay = Relay("127.0.0.1", 0, tmp_path / "absent.sock", tls=context)
    relay.start()
    try:
        client = atlas_client.AtlasClient("unused", Ed25519PrivateKey.generate(), "phone-0001-synthetic")
        port = relay.server_address[1]
        with pytest.raises(atlas_client.ClientError) as wrong:
            client.over_relay("127.0.0.1", port, "0" * 64).sync([])
        assert wrong.value.code == "connection"
        with pytest.raises(atlas_client.ClientError) as right:
            client.over_relay("127.0.0.1", port, digest).sync([])
        assert right.value.code != "connection"  # TLS accepted; the answer is the relay's own (no Core behind it)
    finally:
        relay.close()


@pytest.mark.skipif(not _namespaces_work(), reason="needs a private network namespace (Linux, privileged)")
def test_a_device_on_a_private_address_pairs_over_pinned_tls_and_loses_access_when_removed(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    core.start()
    folder = tmp_path / "identity"
    folder.mkdir()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    child = subprocess.Popen(
        ["unshare", "-n", sys.executable, str(HELPER), str(world.sock), str(folder)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True
    )

    def ask(**command):
        child.stdin.write(json.dumps(command) + "\n")
        child.stdin.flush()
        return json.loads(child.stdout.readline())

    try:
        started = json.loads(child.stdout.readline())
        assert started["tls"] is True and len(started["pinned"]) == 64
        core.device_operations.relay_certificate_sha256 = started["pinned"]
        owner = world.client()
        offer = owner.open_pairing_offer()
        plain = ask(op="plain")
        assert plain.get("received", "") == "", plain  # nothing is served to a client that does not speak TLS
        device = "phone-off-host-000001"
        assert ask(op="pair", device=device, code=offer["code"], pin=offer["tls_certificate_sha256"], now=world.clock().isoformat()) == {"ok": True}
        assert ask(op="sync") == {"ok": True, "value": []}
        assert [d["device_id"] for d in owner._json("GET", "/v1/devices")["devices"]] == [device]
        owner.revoke_device(device)
        assert ask(op="sync") == {"ok": False, "code": "forbidden"}
    finally:
        child.stdin.close()
        child.wait(timeout=20)
        world.close()
