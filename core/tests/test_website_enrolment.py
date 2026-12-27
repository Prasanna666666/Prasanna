"""The website's owner enrolment on the owner's Mac: a fresh data folder enrols the website client once, a restart keeps the same client, a
stale enrolment marker does not stop a re-enrolment, and a wrong signature is still refused. Synthetic only: an in-process Core, temporary folders."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import World

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))

import atlas_core_setup  # noqa: E402
from atlas_client import AtlasClient, ClientError  # noqa: E402
from atlas_core_link import WEBSITE_CLIENT, load_owner_key  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform not in ("linux", "darwin"), reason="peer credentials are implemented for Linux and macOS only")

FAKE_CORE = "import sys\ncode = sys.stdin.readline().strip()\nprint('READY', flush=True)\nsys.stdin.read()\n"


@pytest.fixture
def website(tmp_path):
    """An in-process Core with a durable client registry and an open first-run window, as on a fresh install."""
    world = World(tmp_path, durable_clients=True)
    core = world.build()
    socket_path = core.start()
    script = tmp_path / "fake_core.py"
    script.write_text(FAKE_CORE, encoding="utf-8")
    calls: list[str] = []

    def factory(socket, key, client_id, **kwargs):
        client = AtlasClient(socket_path, key, client_id, clock=world.clock)
        real_enrol = client.enrol_self

        def counted(role="owner", bootstrap_code=None):
            calls.append(client_id)
            return real_enrol(role=role, bootstrap_code=bootstrap_code)

        client.enrol_self = counted
        return client

    def run(core_data: Path):
        """What the launcher does on each start: make the key if missing, start the Core, enrol if needed."""
        core_data.mkdir(parents=True, exist_ok=True)
        process = atlas_core_setup.setup([sys.executable, str(script)], core_data / "core.sock", core_data / "website.key", client_factory=factory)
        process.terminate()
        process.wait()

    yield world, core, run, calls, socket_path
    world.close()


def test_a_fresh_data_folder_enrols_the_website_owner_once(website, tmp_path):
    world, core, run, calls, socket_path = website
    data = tmp_path / "Core"
    run(data)
    assert calls == [WEBSITE_CLIENT]
    assert core.clients.is_owner(WEBSITE_CLIENT) and core.clients.owner_count() == 1
    assert (data / atlas_core_setup.ENROLLED_MARKER).exists()


def test_a_restart_keeps_the_same_client_and_does_not_enrol_again(website, tmp_path):
    world, core, run, calls, socket_path = website
    data = tmp_path / "Core"
    run(data)
    key_before = (data / "website.key").read_bytes()
    calls.clear()
    run(data)
    assert calls == []  # the Core already knows this key: nothing is enrolled again
    assert (data / "website.key").read_bytes() == key_before  # the key is not regenerated
    assert core.clients.is_owner(WEBSITE_CLIENT) and core.clients.owner_count() == 1


def test_a_stale_marker_does_not_stop_enrolment_when_the_core_forgot_the_website(website, tmp_path):
    """The 401 on the owner's Mac: the marker says 'enrolled', but the Core no longer holds this client, so every signed call is refused."""
    world, core, run, calls, socket_path = website
    data = tmp_path / "Core"
    run(data)
    core.clients.remove(WEBSITE_CLIENT)  # the Core's client record is gone; the website's key and marker remain
    calls.clear()
    run(data)
    assert calls == [WEBSITE_CLIENT]
    assert core.clients.is_owner(WEBSITE_CLIENT)


def test_a_wrong_signature_is_still_refused_after_enrolment(website, tmp_path):
    world, core, run, calls, socket_path = website
    data = tmp_path / "Core"
    run(data)
    intruder = AtlasClient(socket_path, Ed25519PrivateKey.generate(), WEBSITE_CLIENT, clock=world.clock)
    with pytest.raises(ClientError) as refused:
        intruder.consent()
    assert refused.value.code == "unauthenticated"
    real = AtlasClient(socket_path, load_owner_key(data / "website.key"), WEBSITE_CLIENT, clock=world.clock)
    assert real.consent()["grants"] == []  # the website's own key still works
