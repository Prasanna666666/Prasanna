"""Checks that only mean something against the real operating system: they run on a macOS runner and are skipped everywhere else.

They use the real `security` tool and the real Keychain, with service names that carry a random suffix and are deleted afterwards, so they touch nothing of the owner's.
"""

from __future__ import annotations

import subprocess
import sys
import uuid

import pytest

from atlas_core.designation import AnchorRecord
from atlas_core.host import KEY_NAMES
from atlas_core.keyrestore import JOURNAL_ITEM, OWNER_ITEM
from atlas_core.macos import KeychainAnchor, KeychainError, KeychainItems
from atlas_core.tasks import KeychainKeyProvider

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="needs the real macOS Keychain")


@pytest.fixture
def items():
    made: list[str] = []
    box = KeychainItems()
    yield box, made
    for service in made:
        box.delete(service)


def test_a_value_written_to_the_real_keychain_reads_back_and_deletes(items):
    box, made = items
    service = f"atlas-ci-{uuid.uuid4().hex}"
    made.append(service)
    assert box.read(service) is None
    value = "v" * 64 + " with spaces and 'quotes' and $dollars"
    box.write(service, value)
    assert box.read(service) == value
    box.write(service, "second")  # -U updates in place
    assert box.read(service) == "second"
    box.delete(service)
    assert box.read(service) is None
    box.delete(service)  # deleting what is not there is not an error


def test_a_store_key_is_created_once_256_bits_and_stays_the_same(items):
    box, made = items
    name = f"ci-{uuid.uuid4().hex}"
    made.append(f"atlas-{name}")
    first = box.secret(name)
    assert len(first) == 64 and int(first, 16) >= 0
    assert box.secret(name) == first
    assert KeychainItems().secret(name) == first  # a new object (a restart) sees the same key


def test_the_value_never_appears_in_the_process_list_while_it_is_stored(items):
    box, made = items
    service = f"atlas-ci-{uuid.uuid4().hex}"
    made.append(service)
    sentinel = "SENTINEL-" + uuid.uuid4().hex
    box.write(service, sentinel)
    listing = subprocess.run(["/bin/ps", "-axww", "-o", "command="], capture_output=True, text=True, check=False).stdout
    assert sentinel not in listing


def test_the_designation_anchor_round_trips_through_the_real_keychain_and_survives_a_restart(items):
    box, made = items
    made.append(KeychainAnchor.SERVICE)
    box.delete(KeychainAnchor.SERVICE)
    anchor = KeychainAnchor(box)
    assert anchor._load() is None
    record = AnchorRecord(7, "ab" * 32, None)
    anchor._save(record)
    assert KeychainAnchor(KeychainItems())._load() == record
    anchor._save(None)
    assert KeychainAnchor(KeychainItems())._load() is None


def test_the_task_store_key_provider_provisions_reads_and_never_replaces_the_real_item():
    account = f"atlas-ci-{uuid.uuid4().hex}"
    provider = KeychainKeyProvider(account=account)
    items = KeychainItems(account=account)
    try:
        with pytest.raises(Exception, match="not been provisioned"):
            provider.get()
        assert provider.provision() is True
        key = provider.get()
        assert len(key) == 64
        assert provider.provision() is False  # never replaces an existing key
        assert provider.get() == key
    finally:
        items.delete("atlas-task-key")


def test_an_unreadable_keychain_fails_closed_with_no_output_of_the_tool():
    box = KeychainItems(account="x", runner=lambda *a, **k: subprocess.CompletedProcess(a, 36, "SECRET-OUTPUT", "SECRET-ERROR"))
    with pytest.raises(KeychainError) as e:
        box.read("atlas-anything")
    assert "SECRET" not in str(e.value)


# --- the whole production Core as a real child process on macOS: real Keychain, real sockets, real folders -------------------------------------------------------


def test_the_production_core_starts_enrols_indexes_withdraws_stops_and_restarts_on_a_real_mac(tmp_path):
    import shutil
    import tempfile
    import time
    from pathlib import Path

    from atlas_client import AtlasClient
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_macos import signed_manifest

    from atlas_core.launcher import CoreProcess

    short = Path(tempfile.mkdtemp(prefix="atl", dir="/tmp"))  # macOS limits a Unix socket path to 104 bytes
    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "invoice.txt").write_text("Invoice ACME-2041: the total due is 1250.50 euro.")
    sock = short / "run" / "core.sock"
    data = tmp_path / "core-data"
    model_key = tmp_path / "manifest.pub"
    model_folder = data / "models/primary-1"
    model_folder.mkdir(parents=True)
    (model_folder / "w.safetensors").write_bytes(b"w")
    signed_manifest(data / "models", model_key)
    signer, owner_id = Ed25519PrivateKey.generate(), "owner-native-0001"
    items = KeychainItems()
    # Mirror the production host inventory exactly; adding a store to KEY_NAMES
    # automatically extends this safety preflight and cleanup.
    created = [f"atlas-{name}" for name in KEY_NAMES] + ["atlas-model-record", KeychainAnchor.SERVICE, OWNER_ITEM, JOURNAL_ITEM]
    for service in created:  # a clean runner has none; do not disturb anyone's real items
        assert items.read(service) is None, "refusing to run against a Mac that already holds Atlas Keychain items"
    cores: list[CoreProcess] = []

    def launch() -> CoreProcess:
        core = CoreProcess(data, sock, extra_args=("--documents-source", f"documents={docs}", "--manifest-pubkey", str(model_key)))
        cores.append(core)
        core.start()
        return core

    try:
        first = launch()
        client = AtlasClient(str(sock), signer, owner_id)
        assert client.enrol_self(bootstrap_code=first.bootstrap_code)["role"] == "owner"
        uninstalled = {"kind": "model", "id": "primary-1", "state": "not_installed", "asks_first": False}
        assert uninstalled in client._json("GET", "/v1/capabilities")["capabilities"]
        grant = client.enable(["documents"])["grants"][0]["grant_id"]
        for _ in range(300):
            if client.index_status()["state"] == "idle":
                break
            time.sleep(0.1)
        assert client.index_status()["state"] == "idle"
        first.stop()
        assert first.process.returncode == 0  # a clean shutdown on SIGTERM
        imported = subprocess.run(
            [sys.executable, "-m", "atlas_core.maintenance", "import-model", str(data), "primary-1", str(model_key)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert (imported.returncode, imported.stdout) == (0, "import-model: ok\n"), imported.stderr
        second = launch()  # restart: no code is needed, the owner and the consent are still there, the Keychain keys open the encrypted stores
        again = AtlasClient(str(sock), signer, owner_id)
        assert {**uninstalled, "state": "available"} in again._json("GET", "/v1/capabilities")["capabilities"]
        state = again.consent()
        assert [g["source_type"] for g in state["grants"]] == ["documents"] and state["grants"][0]["revoked"] is False
        assert again.withdraw(grant)["grants"][0]["revoked"] is True
        second.stop()
        assert second.process.returncode == 0
    finally:
        for core in cores:
            core.stop()
        for service in created:
            items.delete(service)
        shutil.rmtree(short, ignore_errors=True)


def test_connector_credentials_round_trip_through_the_real_keychain_and_a_missing_one_is_no_secret(items):
    from atlas_core.macos import KeychainSecrets

    box, made = items
    name = f"ci-connector-{uuid.uuid4().hex}"
    scope = "e" * 64
    made.append(f"atlas-install-{scope}-{name}")
    secrets = KeychainSecrets(box, scope)
    assert secrets.get(name) is None
    secrets.set(name, '{"address": "http://127.0.0.1:1", "token": "it\'s a $secret"}')
    assert secrets.get(name) == '{"address": "http://127.0.0.1:1", "token": "it\'s a $secret"}'
    secrets.delete(name)
    assert secrets.get(name) is None


def test_signed_model_pack_import_uses_the_real_owner_keys_and_survives_core_restart(tmp_path):
    """Prove native key persistence separately from the real-inference release gate."""
    import tempfile
    from pathlib import Path

    from atlas_client import AtlasClient
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from test_macos import signed_manifest

    from atlas_core.launcher import CoreProcess
    from atlas_core.maintenance import install_owner_model_pack

    data = tmp_path / "core-data"
    source = tmp_path / "signed-pack"
    key = tmp_path / "pinned.pub"
    weights = source / "primary-1" / "w.safetensors"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"w")
    signed_manifest(source, key)
    signature = source / "manifest.sig"
    good_signature = signature.read_bytes()
    signer, owner_id = Ed25519PrivateKey.generate(), "owner-pack-native-0001"
    items = KeychainItems()
    created = [f"atlas-{name}" for name in KEY_NAMES] + ["atlas-model-record", KeychainAnchor.SERVICE, OWNER_ITEM, JOURNAL_ITEM]
    for service in created:
        assert items.read(service) is None, "refusing to run against an existing Atlas Keychain"

    def install():
        result = subprocess.run(
            [sys.executable, "-I", "-m", "atlas_core.maintenance", "install-model-pack", str(data), str(source), str(key)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return result.returncode, result.stdout

    try:
        with tempfile.TemporaryDirectory(prefix="atp", dir="/tmp") as short:
            sock = Path(short) / "run" / "core.sock"
            client = AtlasClient(str(sock), signer, owner_id)
            first = CoreProcess(data, sock, extra_args=("--manifest-pubkey", str(key)))
            try:
                first.start()
                assert client.enrol_self(bootstrap_code=first.bootstrap_code)["role"] == "owner"
                assert not any(row["kind"] == "model" for row in client._json("GET", "/v1/capabilities")["capabilities"])
                assert install() == (1, "install-model-pack: refused target_in_use\n")
            finally:
                first.stop()

            signature.write_bytes(bytes(64))
            assert install() == (1, "install-model-pack: refused bad_signature\n")
            assert not (data / "models").exists()
            signature.write_bytes(good_signature)
            # A correctly signed synthetic byte is still not a working model.
            # The actual installer must refuse it without publishing a store.
            assert install() == (1, "install-model-pack: refused offline_inference_unavailable\n")
            assert not (data / "models").exists()
            # Exercise only native Keychain registration/persistence at the
            # internal seam. This is not a qualifying install or inference pass.
            assert install_owner_model_pack(data, source, key, items=items, quality_gate=False) == 1
            assert install() == (1, "install-model-pack: refused model_store_not_empty\n")
            assert weights.read_bytes() == b"w" and weights.stat().st_mode & 0o200

            second = CoreProcess(data, sock, extra_args=("--manifest-pubkey", str(key)))
            try:
                second.start()
                again = AtlasClient(str(sock), signer, owner_id)
                assert {"kind": "model", "id": "primary-1", "state": "available", "asks_first": False} in again._json("GET", "/v1/capabilities")["capabilities"]
            finally:
                second.stop()
    finally:
        for service in created:
            items.delete(service)
