"""SCR-07: the owner's chosen folders survive a signed update and its rollback, through the Core's owner update routes. SYNTHETIC data only."""

from test_first_use_workflow import _api
from test_operations_api import OpsWorld
from test_updater import SIGNER, schema_release, write_folder

from atlas_core.app import current_schemas
from atlas_core.updater import Installer, UpdateOperations


def test_chosen_folders_and_documents_survive_a_signed_update_and_rollback(tmp_path):
    installer = Installer(tmp_path / "app")
    updates = UpdateOperations(installer, SIGNER.public_key())
    home = tmp_path / "home"
    home.mkdir()
    (home / ".atlas_docs_folder").write_text(str(tmp_path / "chosen documents"), encoding="utf-8")
    (home / ".atlas_photos_folder").write_text(str(tmp_path / "chosen photos"), encoding="utf-8")
    before = {p.name: p.read_bytes() for p in home.iterdir()}
    (tmp_path / "world").mkdir()
    world = OpsWorld(tmp_path / "world", updates=updates)
    core = world.build()
    try:
        owner = _api(world, core)
        updates.backup = lambda: True  # the backup itself is covered by test_updater; the Core attaches its current schemas
        world.docs.mkdir(parents=True, exist_ok=True)
        (world.docs / "kept.txt").write_text("Synthetic document.", encoding="utf-8")
        for version, tag in (("1.0.0", b"one"), ("1.1.0", b"two")):
            folder = write_folder(tmp_path / version, schema_release(version, current_schemas(), tag))
            answer = owner("POST", "/v1/app/updates/install", {"folder": str(folder)})
            assert answer["installed"] == version and answer["restart_needed"], answer
        assert owner("GET", "/v1/app/updates") == {"installed": "1.1.0", "can_roll_back": True}
        assert owner("POST", "/v1/app/updates/rollback", {})["installed"] == "1.0.0"
        assert {p.name: p.read_bytes() for p in home.iterdir()} == before
        assert (world.docs / "kept.txt").read_text(encoding="utf-8") == "Synthetic document."
    finally:
        world.close()
