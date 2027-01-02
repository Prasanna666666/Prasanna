"""First-use local pack import publishes verified weights, never a partial store."""

import os
from io import StringIO

from test_models import KEY, RECORD_KEY, entry_dict

from atlas_core import keyrestore
from atlas_core.intelligence import RuntimeFailure
from atlas_core.maintenance import install_owner_model_pack, run
from atlas_core.model_pack import install_fresh_model_pack
from atlas_core.models import Manifest, ModelStore, canonical


def test_model_pack_command_first_install_and_failures(tmp_path):
    class Keys:
        def __init__(self):
            self.values = {}

        def read(self, name):
            return self.values.get(name)

    items = Keys()
    source = tmp_path / "source"
    model = source / "primary-1"
    model.mkdir(parents=True)
    data = tmp_path / "data"
    data.mkdir()
    target = data / "models"
    target.mkdir()
    key = tmp_path / "pinned.pub"
    key.write_bytes(KEY.public_key().public_bytes_raw())
    document = canonical({"manifest_version": 1, "entries": [entry_dict(runtime="mlx")]})
    (source / "manifest.json").write_bytes(document)
    signature = source / "manifest.sig"
    signature.write_bytes(KEY.sign(document))
    weights = model / "w.safetensors"
    weights.write_bytes(b"weights")
    config = model / "config.json"
    config.write_bytes(b"{}")
    extra = model / "extra.txt"
    extra.write_bytes(b"never copied")

    def invoke(override=None):
        output = StringIO()
        status = run(
            ["install-model-pack", str(data), str(source), str(key)],
            stdin=StringIO(),
            out=output,
            read_key=lambda _: "",
            write_keys=lambda _: None,
            pack_install=override or (lambda dest, chosen, trusted: install_owner_model_pack(dest, chosen, trusted, items=items, lock=tmp_path / "lock")),
        )
        return status, output.getvalue()

    assert invoke() == (1, "install-model-pack: refused not_owner\n")
    items.values[keyrestore.OWNER_ITEM] = str(data.resolve())
    assert invoke() == (1, "install-model-pack: refused model_key_unavailable\n")
    items.values["atlas-model-record"] = RECORD_KEY.hex()
    lock = keyrestore.reserve(data)
    try:
        assert invoke() == (1, "install-model-pack: refused target_in_use\n")
    finally:
        os.close(lock)

    signature.write_bytes(bytes(64))
    assert invoke() == (1, "install-model-pack: refused bad_signature\n")
    signature.write_bytes(KEY.sign(document))
    config.unlink()
    outside = tmp_path / "outside.json"
    outside.write_bytes(b"{}")
    config.symlink_to(outside)
    assert invoke() == (1, "install-model-pack: refused digest_mismatch\n")
    config.unlink()
    config.write_bytes(b"[]")  # same size, wrong digest
    assert invoke() == (1, "install-model-pack: refused digest_mismatch\n")
    assert not list(target.iterdir())
    assert not list(data.glob(".model-import-*"))

    config.write_bytes(b"{}")

    def reject_verified_candidate(stage):
        assert stage.parent != data and stage.name == "models"
        assert (stage / model.name / "w.safetensors").read_bytes() == b"weights"
        assert not list(target.iterdir())
        raise RuntimeFailure("synthetic_verification_failure")

    assert invoke(lambda dest, chosen, trusted: install_fresh_model_pack(
        chosen, dest, trusted, RECORD_KEY, verify_staged=reject_verified_candidate,
    )) == (1, "install-model-pack: refused offline_inference_unavailable (synthetic_verification_failure)\n")  # fmt: skip
    assert not list(target.iterdir()) and not list(data.glob(".model-import-*"))
    assert invoke() == (0, "install-model-pack: ok 1\n")
    loaded = ModelStore(target, Manifest.from_files(target, key), RECORD_KEY).verify_for_load("primary-1")
    assert loaded.root == target / model.name
    assert not (loaded.root / extra.name).exists()
    assert (loaded.root / weights.name).stat().st_mode & 0o222 == 0
    assert weights.read_bytes() == b"weights" and weights.stat().st_mode & 0o200
    assert invoke() == (1, "install-model-pack: refused model_store_not_empty\n")


def test_candidate_replacement_and_switch_keep_a_valid_other_generation(tmp_path):
    import shutil
    import sys

    import pytest

    from atlas_core.model_pack import RECOVERY_MODEL_DIRECTORY, ModelRejected, swap_to_verified_alternate

    if not (sys.platform == "darwin" or sys.platform.startswith("linux")):
        pytest.skip("Only the supported atomic exchange platforms are covered")
    key = tmp_path / "signer.pub"
    key.write_bytes(KEY.public_key().public_bytes_raw())
    data = tmp_path / "data"
    data.mkdir()

    def pack(path, label):
        raw = entry_dict(runtime="mlx")
        raw["model_id"] = label
        doc = canonical({"manifest_version": 1, "entries": [raw]})
        (path / label).mkdir(parents=True)
        (path / "manifest.json").write_bytes(doc)
        (path / "manifest.sig").write_bytes(KEY.sign(doc))
        (path / label / "w.safetensors").write_bytes(b"weights")
        (path / label / "config.json").write_bytes(b"{}")
        return path

    def id_of(path):
        (entry,) = Manifest.from_files(path, key).entries()
        return entry.model_id

    active = data / "models"
    alternate = data / RECOVERY_MODEL_DIRECTORY
    install_fresh_model_pack(pack(tmp_path / "first", "primary-1"), data, key, RECORD_KEY)
    candidate = pack(tmp_path / "replacement", "primary-2")

    def reject(stage):
        assert id_of(stage) == "primary-2"
        raise RuntimeFailure("unconfirmed_fixture")

    with pytest.raises(RuntimeFailure, match="unconfirmed_fixture"):
        install_fresh_model_pack(candidate, data, key, RECORD_KEY, verify_staged=reject, replacement=True)
    assert id_of(active) == "primary-1" and not alternate.exists()
    checked = []
    try:
        install_fresh_model_pack(candidate, data, key, RECORD_KEY, verify_staged=lambda root: checked.append(id_of(root)), replacement=True)
    except ModelRejected as error:
        if error.reason != "model_swap_unavailable":
            raise
        assert id_of(active) == "primary-1" and id_of(alternate) == "primary-2"
        pytest.skip("This filesystem safely refused directory exchange")
    assert checked == ["primary-2"] and id_of(active) == "primary-2" and id_of(alternate) == "primary-1"
    with pytest.raises(ModelRejected, match="model_alternate_exists"):
        install_fresh_model_pack(candidate, data, key, RECORD_KEY, verify_staged=lambda _: None, replacement=True)
    swap_to_verified_alternate(data, key, RECORD_KEY, lambda stage: checked.append(id_of(stage)))
    assert checked == ["primary-2", "primary-1"] and id_of(active) == "primary-1" and id_of(alternate) == "primary-2"

    def replace_active_directory_while_checking(stage):
        assert id_of(stage) == "primary-2"
        clone = data / "retained-first"
        active.rename(clone)
        shutil.copytree(clone, active)

    with pytest.raises(ModelRejected, match="model_generation_changed"):
        swap_to_verified_alternate(data, key, RECORD_KEY, replace_active_directory_while_checking)
    assert id_of(active) == "primary-1" and id_of(alternate) == "primary-2"
    assert id_of(data / "retained-first") == "primary-1"


def test_reviewed_model_header_refuses_another_valid_signed_pack_before_activation(tmp_path):
    import hashlib

    import pytest

    from atlas_core.model_pack import preflight_model_pack
    from atlas_core.models import ModelRejected

    source = tmp_path / "source"
    assets = source / "primary-1"
    assets.mkdir(parents=True)
    for name, value in {"w.safetensors": b"weights", "config.json": b"{}"}.items():
        (assets / name).write_bytes(value)
    key = tmp_path / "trusted.pub"
    key.write_bytes(KEY.public_key().public_bytes_raw())
    destination = tmp_path / "data"
    destination.mkdir()

    def sign_revision(revision):
        document = canonical({"manifest_version": 1, "entries": [entry_dict(runtime="mlx", upstream_revision=revision)]})
        signature = KEY.sign(document)
        (source / "manifest.json").write_bytes(document)
        (source / "manifest.sig").write_bytes(signature)
        return hashlib.sha256(key.read_bytes() + signature + document).hexdigest()

    original = sign_revision("r1")
    assert preflight_model_pack(source, key, verify_digests=True, expected=original) == 1
    other = sign_revision("r2")
    assert preflight_model_pack(source, key, verify_digests=True, expected=other) == 1

    with pytest.raises(ModelRejected, match="reviewed_pack_changed"):
        install_fresh_model_pack(source, destination, key, RECORD_KEY, expected=original)
    assert list(destination.iterdir()) == []
    assert install_fresh_model_pack(source, destination, key, RECORD_KEY, expected=other) == 1


def test_fresh_setup_does_not_replace_an_empty_store_created_during_validation(tmp_path):
    import pytest

    from atlas_core.models import ModelRejected

    source = tmp_path / "source"
    assets = source / "primary-1"
    assets.mkdir(parents=True)
    (assets / "w.safetensors").write_bytes(b"weights")
    (assets / "config.json").write_bytes(b"{}")
    key = tmp_path / "trusted.pub"
    key.write_bytes(KEY.public_key().public_bytes_raw())
    document = canonical({"manifest_version": 1, "entries": [entry_dict(runtime="mlx")]})
    (source / "manifest.json").write_bytes(document)
    (source / "manifest.sig").write_bytes(KEY.sign(document))

    data = tmp_path / "data"
    data.mkdir()
    target = data / "models"
    observed = []

    def competing_store(staged):
        assert (staged / "manifest.json").read_bytes() == document
        target.mkdir()
        observed.append(target.stat().st_ino)

    with pytest.raises(ModelRejected, match="model_store_not_empty"):
        install_fresh_model_pack(source, data, key, RECORD_KEY, verify_staged=competing_store)
    assert target.stat().st_ino == observed[0] and list(target.iterdir()) == []
    assert list(data.iterdir()) == [target]
