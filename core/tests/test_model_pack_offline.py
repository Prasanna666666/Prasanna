"""Pure backend regression for signed, atomic local model pack installation."""

import hashlib
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core.maintenance import run
from atlas_core.model_pack import install_fresh_model_pack
from atlas_core.models import Manifest, ModelRejected, ModelStore, canonical

RECORD_KEY = b"k" * 32


def _make_pack(root: Path, models: dict[str, bytes], *, role: str = "primary", licence: bytes | None = b"licence"):
    root.mkdir()
    key = Ed25519PrivateKey.generate()
    trust = root.parent / "manifest.pub"
    trust.write_bytes(key.public_key().public_bytes_raw())
    entries = []
    for model_id, weights in models.items():
        model = root / model_id
        model.mkdir()
        (model / "w.safetensors").write_bytes(weights)
        files = [{"path": "w.safetensors", "sha256": hashlib.sha256(weights).hexdigest(), "size": len(weights)}]
        if licence is not None:
            (model / "LICENSE.txt").write_bytes(licence)
            files.append({"path": "LICENSE.txt", "sha256": hashlib.sha256(licence).hexdigest(), "size": len(licence)})
        entries.append({
            "model_id": model_id, "role": role, "runtime": "mlx", "capabilities": ["text"], "developer": "Example Lab",
            "developer_jurisdiction": "US", "upstream_id": "example/model", "upstream_revision": "r1", "licence_name": "Apache-2.0",
            "licence_sha256": hashlib.sha256(licence or b"licence").hexdigest(), "lineage_disclosure": "Synthetic test data",
            "quantisation": "4-bit", "conversion_chain": "Synthetic", "context_tokens": 32768, "resident_bytes": len(weights),
            "files": files,
        })  # fmt: skip
    document = canonical({"manifest_version": 1, "entries": entries})
    (root / "manifest.json").write_bytes(document)
    (root / "manifest.sig").write_bytes(key.sign(document))
    return trust


def _expect_refusal(reason: str, folder: Path, data: Path, trust: Path):
    try:
        install_fresh_model_pack(folder, data, trust, RECORD_KEY)
    except ModelRejected as error:
        assert error.reason == reason
    else:
        raise AssertionError(f"Expected {reason}")


def test_pack_backend_publishes_all_or_nothing():
    with TemporaryDirectory() as work:
        tmp_path = Path(work)
        data = tmp_path / "atlas"
        data.mkdir()
        folder = tmp_path / "signed-pack"
        trust = _make_pack(folder, {"primary-1": b"real", "primary-2": b"good"})
        file = folder / "primary-2" / "w.safetensors"
        file.write_bytes(b"evil")
        _expect_refusal("digest_mismatch", folder, data, trust)
        # A first model was processed successfully, but no file, manifest, or record was published.
        assert not list(data.iterdir())
        file.write_bytes(b"good")
        assert install_fresh_model_pack(folder, data, trust, RECORD_KEY) == 2
        store = data / "models"
        models = ModelStore(store, Manifest.from_files(store, trust), RECORD_KEY)
        for model_id, weights in (("primary-1", b"real"), ("primary-2", b"good")):
            verified = models.verify_for_load(model_id)
            installed = verified.root / file.name
            assert installed.read_bytes() == weights
            assert installed.stat().st_mode & 0o222 == 0
        assert file.read_bytes() == b"good" and file.stat().st_mode & 0o200
        _expect_refusal("model_store_not_empty", folder, data, trust)
        assert (models.verify_for_load("primary-1").root / file.name).read_bytes() == b"real"


def test_pack_rejects_wrong_pinned_key_and_linked_weights():
    with TemporaryDirectory() as work:
        tmp_path = Path(work)
        data = tmp_path / "atlas"
        data.mkdir()
        folder = tmp_path / "signed-pack"
        trust = _make_pack(folder, {"primary-1": b"good"})
        wrong = tmp_path / "other.pub"
        wrong.write_bytes(Ed25519PrivateKey.generate().public_key().public_bytes_raw())
        _expect_refusal("bad_signature", folder, data, wrong)
        assert not list(data.iterdir())
        weights = folder / "primary-1" / "w.safetensors"
        outside = tmp_path / "outside.safetensors"
        weights.rename(outside)
        weights.symlink_to(outside)
        _expect_refusal("digest_mismatch", folder, data, trust)
        assert not list(data.iterdir())
        assert outside.read_bytes() == b"good"


def test_research_only_pack_does_not_block_installing_a_pack_for_everyday_questions():
    with TemporaryDirectory() as work:
        tmp_path = Path(work)
        data = tmp_path / "atlas"
        data.mkdir()
        target = data / "models"
        target.mkdir()
        research = tmp_path / "research"
        trust = _make_pack(research, {"deep-1": b"approved deep weights"}, role="deep")
        _expect_refusal("no_everyday_model", research, data, trust)
        assert list(data.iterdir()) == [target] and not list(target.iterdir())

        everyday = tmp_path / "everyday"
        trust = _make_pack(everyday, {"text-1": b"approved everyday weights"}, role="text_fallback")
        assert install_fresh_model_pack(everyday, data, trust, RECORD_KEY) == 1
        manifest = Manifest.from_files(target, trust)
        assert ModelStore(target, manifest, RECORD_KEY).verify_for_load("text-1").root == target / "text-1"


def test_initial_pack_check_never_uses_keychain_or_writes_a_store():
    with TemporaryDirectory() as temp:
        _check_without_store(Path(temp))


def _check_without_store(tmp_path):
    pack = tmp_path / "selected-pack"
    trust = _make_pack(pack, {"primary-1": b"weights"})

    def check(command="check-model-pack"):
        out = StringIO()

        def unexpected(*_):
            raise AssertionError("preflight must not touch the model store or Keychain")

        code = run([command, str(pack), str(trust)], stdin=StringIO(), out=out, read_key=unexpected, write_keys=unexpected, pack_install=unexpected)
        return code, out.getvalue()

    assert check() == (0, "check-model-pack: ok 1\n")
    assert {p.name for p in tmp_path.iterdir()} == {"selected-pack", "manifest.pub"}
    release = "verify-release-model-pack"
    asset = pack / "primary-1/w.safetensors"
    assert check(release) == (0, f"{release}: ok 1\n")
    asset.write_bytes(b"damaged")
    assert check() == (0, "check-model-pack: ok 1\n")
    assert check(release) == (1, f"{release}: refused digest_mismatch\n")
    assert {p.name for p in tmp_path.iterdir()} == {"selected-pack", "manifest.pub"}
    asset.write_bytes(b"truncated")
    assert check() == (1, "check-model-pack: refused digest_mismatch\n")
    (pack / "manifest.sig").write_bytes(bytes(64))
    assert check() == (1, "check-model-pack: refused bad_signature\n")


def test_release_bundle_contains_only_verified_assets_and_survives_loss_of_source(tmp_path):
    from atlas_core.model_pack import preflight_model_pack, stage_release_model_pack

    source = tmp_path / "approved"
    key = _make_pack(source, {"primary-1": b"weights"})
    (source / "not-on-manifest").write_bytes(b"not part of the release")
    target = tmp_path / "OfflinePack"
    asset = source / "primary-1/w.safetensors"
    asset.write_bytes(b"changed")
    with pytest.raises(ModelRejected, match="digest_mismatch"):
        stage_release_model_pack(source, target, key)
    assert not target.exists() and not list(tmp_path.glob(".release-pack-*"))
    asset.write_bytes(b"weights")
    assert stage_release_model_pack(source, target, key) == 1
    assert not (target / "not-on-manifest").exists()
    asset.unlink()
    assert preflight_model_pack(target, key, verify_digests=True) == 1
    data = tmp_path / "data"
    data.mkdir()
    assert install_fresh_model_pack(target, data, key, RECORD_KEY) == 1
    with pytest.raises(ModelRejected, match="release_pack_already_exists"):
        stage_release_model_pack(source, target, key)


def test_low_space_preflight_and_install_leave_existing_data_untouched(tmp_path, monkeypatch):
    from types import SimpleNamespace

    pack = tmp_path / "approved"
    key = _make_pack(pack, {"primary-1": b"approved bytes"})
    data = tmp_path / "data"
    data.mkdir()
    (data / "keep.txt").write_text("keep")
    monkeypatch.setattr("atlas_core.model_pack.shutil.disk_usage", lambda _: SimpleNamespace(free=1))
    out = StringIO()

    def unexpected(*_):
        pytest.fail("preflight cannot open keys or install")

    assert (
        run(
            ["check-model-pack", str(pack), str(key), str(data)],
            stdin=StringIO(),
            out=out,
            read_key=unexpected,
            write_keys=unexpected,
            pack_install=unexpected,
        )
        == 1
    )
    assert out.getvalue() == "check-model-pack: refused insufficient_space\n"
    with pytest.raises(ModelRejected, match="insufficient_space"):
        install_fresh_model_pack(pack, data, key, RECORD_KEY)
    assert set(data.iterdir()) == {data / "keep.txt"}
    assert (data / "keep.txt").read_text() == "keep"


@pytest.mark.parametrize(
    ("denial", "answer", "exit_code"),
    [("launcher", "Four.", 0), ("launcher", " ", 1), ("seccomp", "Four.", 1)],
)
def test_release_inference_uses_disposable_readonly_installed_weights(tmp_path, monkeypatch, denial, answer, exit_code):
    from atlas_core import release_smoke

    pack = tmp_path / "bundle"
    trust = _make_pack(pack, {"approved": b"approved weights"})
    model_paths = []
    events = []

    class Engine:
        network_denied = denial

        def __init__(self, engine, *, owner_scope):
            assert engine == "mlx"
            assert not owner_scope.sources
            self.state = Path(owner_scope.state)

        def load(self, path):
            model = Path(path)
            assert model.resolve().parent == self.state / "models" / ".load"
            assert model != pack / "approved"
            assert (model / "w.safetensors").read_bytes() == b"approved weights"
            assert not ((model / "w.safetensors").stat().st_mode & 0o222)
            model_paths.append(model)
            events.append("load")

        def stream(self, prompt, limit):
            assert prompt == "What is two plus two? Answer briefly." and limit == 24
            events.append("stream")
            yield answer

        def close(self):
            events.append("close")

    monkeypatch.setattr(release_smoke, "IsolatedEngine", Engine)
    if exit_code:
        with pytest.raises(release_smoke.RuntimeFailure):
            release_smoke.verify_offline_generation(pack, trust)
    else:
        assert release_smoke.verify_offline_generation(pack, trust) == 1
    assert events == (["load", "stream", "close"] if denial == "launcher" else ["load", "close"])
    assert not model_paths[0].exists()
    assert (pack / "approved/w.safetensors").read_bytes() == b"approved weights"


def test_desktop_preflight_refuses_same_size_corruption_before_stopping_core(tmp_path, monkeypatch):
    from types import SimpleNamespace

    data = tmp_path / "atlas"
    data.mkdir()
    marker = data / "keep.txt"
    marker.write_bytes(b"unchanged")
    pack = tmp_path / "bundle"
    trust = _make_pack(pack, {"approved": b"signed bytes"})
    monkeypatch.setattr("atlas_core.model_pack.shutil.disk_usage", lambda _: SimpleNamespace(free=256 * 1024**2))
    args = ["check-model-pack", str(pack), str(trust), str(data)]

    def unexpected(*_):
        pytest.fail("preflight cannot access the Keychain or install a model")

    def desktop_check():
        out = StringIO()
        code = run(args, stdin=StringIO(), out=out, read_key=unexpected, write_keys=unexpected, pack_install=unexpected)
        return code, out.getvalue()

    assert desktop_check() == (0, "check-model-pack: ok 1\n")
    (pack / "approved/w.safetensors").write_bytes(b"forged bytes")
    assert desktop_check() == (1, "check-model-pack: refused digest_mismatch\n")
    assert list(data.iterdir()) == [marker] and marker.read_bytes() == b"unchanged"


@pytest.mark.parametrize("existing", ["model-file", "symlink"])
def test_desktop_preflight_protects_the_existing_model_store(tmp_path, existing):
    pack = tmp_path / "signed"
    trust = _make_pack(pack, {"approved": b"model bytes"})
    data = tmp_path / "data"
    data.mkdir()
    model = data / "models"
    if existing == "symlink":
        model.symlink_to(tmp_path / "not-an-atlas-store", target_is_directory=True)
    else:
        model.mkdir()
        (model / "saved.safetensors").write_bytes(b"preserve this")
    out = StringIO()

    def unexpected(*_):
        pytest.fail("this check must not read keys or install a pack")

    args = ["check-model-pack", str(pack), str(trust), str(data)]
    assert run(args, stdin=StringIO(), out=out, read_key=unexpected, write_keys=unexpected, pack_install=unexpected) == 1
    assert out.getvalue() == "check-model-pack: refused model_store_not_empty\n"
    if model.is_symlink():
        assert model.readlink() == tmp_path / "not-an-atlas-store"
    else:
        assert (model / "saved.safetensors").read_bytes() == b"preserve this"


def test_release_pack_checks_free_space_before_staging_any_assets(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from atlas_core import model_pack

    source = tmp_path / "source"
    key = _make_pack(source, {"primary-1": b"approved"})
    target = tmp_path / "OfflinePack"
    monkeypatch.setattr(model_pack.shutil, "disk_usage", lambda _: SimpleNamespace(free=1))

    def unexpected(*_):
        pytest.fail("low-space release preflight may not start staging files")

    monkeypatch.setattr(model_pack, "TemporaryDirectory", unexpected)
    with pytest.raises(ModelRejected, match="insufficient_space"):
        model_pack.stage_release_model_pack(source, target, key)
    assert not target.exists() and (source / "primary-1/w.safetensors").read_bytes() == b"approved"


def test_release_publication_does_not_replace_a_concurrently_created_empty_directory(tmp_path, monkeypatch):
    from atlas_core import model_pack

    source = tmp_path / "source"
    key = _make_pack(source, {"primary-1": b"approved"})
    target = tmp_path / "OfflinePack"
    initial_mode = 0o700
    preflight = model_pack.preflight_model_pack
    identity = []

    def competing_publish(*args, **kwargs):
        count = preflight(*args, **kwargs)
        target.mkdir(mode=initial_mode)
        identity.append(target.stat().st_ino)
        return count

    monkeypatch.setattr(model_pack, "preflight_model_pack", competing_publish)
    with pytest.raises(ModelRejected, match="release_pack_already_exists"):
        model_pack.stage_release_model_pack(source, target, key)
    assert target.stat().st_ino == identity[0] and list(target.iterdir()) == []
    assert not list(tmp_path.glob(".release-pack-*"))


def test_fresh_install_flushes_staged_tree_before_publishing_and_syncs_parent_after(tmp_path, monkeypatch):
    from atlas_core import model_pack

    source = tmp_path / "source"
    key = _make_pack(source, {"primary-1": b"approved"})
    data = tmp_path / "data"
    data.mkdir()
    target = data / "models"
    sync = model_pack._sync_model_parent
    order = []

    def report(folder):
        sync(folder)
        order.append((folder, target.exists()))

    monkeypatch.setattr(model_pack, "_sync_model_parent", report)
    assert model_pack.install_fresh_model_pack(source, data, key, RECORD_KEY) == 1
    assert (target / "primary-1/w.safetensors").read_bytes() == b"approved"
    assert order[-1] == (data, True)
    assert not any(exists for _, exists in order[:-1])
    assert {"primary-1", "models"} <= {path.name for path, _ in order[:-1]}


def test_release_pack_needs_the_actual_signed_model_licence_not_just_metadata(tmp_path):
    from atlas_core.model_pack import preflight_model_pack, stage_release_model_pack

    source = tmp_path / "source"
    key = _make_pack(source, {"primary-1": b"signed fixture weights"}, licence=None)
    target = tmp_path / "OfflinePack"
    assert preflight_model_pack(source, key, verify_digests=True) == 1
    with pytest.raises(ModelRejected, match="release_licence_unverified"):
        stage_release_model_pack(source, target, key)
    assert not target.exists()


@pytest.mark.parametrize("licence", [b" ", b"notice\x00tail", b"\xff"])
def test_signed_invalid_text_never_enters_distributable_model_pack(tmp_path, licence):
    from atlas_core.model_pack import preflight_model_pack, stage_release_model_pack

    source = tmp_path / "source"
    key = _make_pack(source, {"primary-1": b"signed fixture weights"}, licence=licence)
    target = tmp_path / "OfflinePack"
    with pytest.raises(ModelRejected, match="release_licence_unverified"):
        preflight_model_pack(source, key, release=True)
    with pytest.raises(ModelRejected, match="release_licence_unverified"):
        stage_release_model_pack(source, target, key)
    assert not target.exists()


def test_release_licence_stays_with_verified_archive_and_is_rechecked_after_staging(tmp_path):
    from atlas_core.model_pack import preflight_model_pack, stage_release_model_pack

    source = tmp_path / "source"
    key = _make_pack(source, {"primary-1": b"signed fixture weights"})
    target = tmp_path / "OfflinePack"
    assert stage_release_model_pack(source, target, key) == 1
    archived = target / "primary-1/LICENSE.txt"
    assert archived.read_bytes() == b"licence"
    archived.write_bytes(b"changed")
    with pytest.raises(ModelRejected, match="digest_mismatch"):
        preflight_model_pack(target, key, release=True)


def test_release_pack_refuses_an_asset_replaced_at_its_path_before_verification_returns(tmp_path, monkeypatch):
    from atlas_core import model_pack

    source = tmp_path / "source"
    key = _make_pack(source, {"primary-1": b"signed fixture weights"})
    weights = source / "primary-1/w.safetensors"
    source_replacement = tmp_path / "substitute.safetensors"
    source_replacement.write_bytes(weights.read_bytes())
    original_hash = model_pack._bounded_asset_hash

    def replace_one(fd, size):
        result = original_hash(fd, size)
        if size == len(b"signed fixture weights"):
            source_replacement.replace(weights)
        return result

    monkeypatch.setattr(model_pack, "_bounded_asset_hash", replace_one)
    with pytest.raises(ModelRejected, match="digest_mismatch"):
        model_pack.preflight_model_pack(source, key, release=True)


def test_release_preflight_refuses_a_symlink_in_place_of_the_pinned_public_key(tmp_path):
    from atlas_core.model_pack import preflight_model_pack

    source = tmp_path / "source"
    key = _make_pack(source, {"primary-1": b"approved"})
    actual = tmp_path / "actual.pub"
    key.rename(actual)
    key.symlink_to(actual)
    with pytest.raises(ModelRejected, match="bad_model_pack"):
        preflight_model_pack(source, key, release=True)
