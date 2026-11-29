"""Stage 7: signed update, atomic install, automatic rollback; the data folder is never touched."""

from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core.updater import Installer, UpdateError, parse_version, verify_release

pytestmark = pytest.mark.criterion(15)
SIGNER = Ed25519PrivateKey.generate()


def bundle(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buffer.getvalue()


def release(version: str, artefact: bytes, signer: Ed25519PrivateKey = SIGNER):
    manifest = json.dumps({"version": version, "sha256": hashlib.sha256(artefact).hexdigest(), "size": len(artefact)}).encode()
    return verify_release(manifest, signer.sign(manifest), SIGNER.public_key())


def good(version: str, tag: bytes = b"ok") -> tuple:
    art = bundle({"Atlas.app/Contents/MacOS/Atlas": tag, "Atlas.app/Contents/Info.plist": version.encode()})
    return release(version, art), art


def test_a_signed_update_installs_atomically_and_keeps_the_previous_version(tmp_path):
    inst = Installer(tmp_path)
    r1, a1 = good("1.0.0")
    assert inst.install(r1, a1, lambda p: (p / "Atlas.app/Contents/MacOS/Atlas").exists()) == "1.0.0" and inst.current_version() == "1.0.0"
    r2, a2 = good("1.1.0", b"new")
    assert inst.install(r2, a2, lambda p: True) == "1.1.0" and inst.current_version() == "1.1.0"
    assert (tmp_path / "versions" / "1.0.0").is_dir() and (tmp_path / "previous").resolve().name == "1.0.0"  # the old one is still there
    assert (tmp_path / "current" / "Atlas.app/Contents/MacOS/Atlas").read_bytes() == b"new"


def test_an_unsigned_wrongly_signed_or_altered_release_is_refused_before_anything_is_unpacked(tmp_path):
    art = bundle({"a": b"x"})
    manifest = json.dumps({"version": "9.9.9", "sha256": hashlib.sha256(art).hexdigest(), "size": len(art)}).encode()
    attacker = Ed25519PrivateKey.generate()
    with pytest.raises(UpdateError) as e:
        verify_release(manifest, attacker.sign(manifest), SIGNER.public_key())
    assert e.value.code == "bad_signature"
    with pytest.raises(UpdateError) as e2:
        verify_release(manifest.replace(b"9.9.9", b"9.9.8"), SIGNER.sign(manifest), SIGNER.public_key())  # altered after signing
    assert e2.value.code == "bad_signature"
    inst = Installer(tmp_path)
    r, _ = good("1.0.0")
    with pytest.raises(UpdateError) as e3:
        inst.install(r, bundle({"evil": b"y"}), lambda p: True)  # an artefact that is not the one the manifest names
    assert e3.value.code == "artefact_does_not_match_manifest" and inst.current_version() is None and not list((tmp_path / "versions").iterdir())


@pytest.mark.parametrize(
    ("manifest", "code"),
    [
        (b"not json", "bad_manifest"),
        (json.dumps({"version": "x", "sha256": "0" * 64, "size": 1}).encode(), "bad_version"),
        (json.dumps({"version": "1.0.0", "sha256": "zz", "size": 1}).encode(), "bad_manifest"),
        (json.dumps({"version": "1.0.0", "sha256": "0" * 64, "size": 0}).encode(), "bad_manifest"),
    ],
)
def test_a_malformed_manifest_is_a_code(manifest, code):
    with pytest.raises(UpdateError) as e:
        verify_release(manifest, SIGNER.sign(manifest), SIGNER.public_key())
    assert e.value.code == code


def test_never_backwards_by_accident_and_a_version_is_never_overwritten(tmp_path):
    inst = Installer(tmp_path)
    r2, a2 = good("1.1.0")
    inst.install(r2, a2, lambda p: True)
    for older in ("1.0.0", "1.1.0"):
        r, a = good(older, b"other")
        with pytest.raises(UpdateError) as e:
            inst.install(r, a, lambda p: True)
        assert e.value.code == "not_newer"
    assert parse_version("1.10.0") > parse_version("1.9.9") and inst.current_version() == "1.1.0"


def test_an_unhealthy_new_version_rolls_back_by_itself_and_the_data_folder_is_untouched(tmp_path):
    data = tmp_path / "Application Support" / "core"
    data.mkdir(parents=True)
    (data / "tasks.db").write_bytes(b"owner data")
    before = hashlib.sha256((data / "tasks.db").read_bytes()).hexdigest()
    inst = Installer(tmp_path / "app")
    r1, a1 = good("1.0.0")
    inst.install(r1, a1, lambda p: True)
    r2, a2 = good("1.1.0", b"broken")
    with pytest.raises(UpdateError) as e:
        inst.install(r2, a2, lambda p: (p / "Atlas.app/Contents/MacOS/Atlas").read_bytes() != b"broken")
    assert e.value.code == "unhealthy_rolled_back" and inst.current_version() == "1.0.0"
    assert hashlib.sha256((data / "tasks.db").read_bytes()).hexdigest() == before and sorted(p.name for p in data.iterdir()) == ["tasks.db"]


def test_a_crash_while_unpacking_leaves_the_old_version_current_and_no_half_version(tmp_path):
    inst = Installer(tmp_path)
    r1, a1 = good("1.0.0")
    inst.install(r1, a1, lambda p: True)
    r2, _ = good("1.1.0")
    corrupt = a1[: len(a1) // 2]  # a truncated archive that nevertheless matches a (forged) hash would still fail to unpack
    forged = release("1.1.0", corrupt)
    with pytest.raises(UpdateError) as e:
        inst.install(forged, corrupt, lambda p: True)
    assert e.value.code == "bad_artefact" and inst.current_version() == "1.0.0" and not (tmp_path / "versions" / "1.1.0").exists()
    (tmp_path / "versions" / ".staging-1.2.0").mkdir()
    assert not list((Installer(tmp_path).root / "versions").glob(".staging-*"))  # a leftover from a crash is cleaned at the next start
    assert r2.version == "1.1.0"


@pytest.mark.parametrize("name", ["../escape.txt", "/abs/path.txt", "a/../../escape.txt"])
def test_an_artefact_that_writes_outside_its_own_folder_is_refused(tmp_path, name):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(zipfile.ZipInfo(name), b"x")
    art = buffer.getvalue()
    inst = Installer(tmp_path / "app")
    with pytest.raises(UpdateError) as e:
        inst.install(release("1.0.0", art), art, lambda p: True)
    assert e.value.code == "unsafe_artefact" and not (tmp_path / "escape.txt").exists() and inst.current_version() is None


def test_a_symbolic_link_inside_an_artefact_is_refused(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        info = zipfile.ZipInfo("link")
        info.external_attr = 0o120777 << 16
        z.writestr(info, "/etc/passwd")
    art = buffer.getvalue()
    with pytest.raises(UpdateError) as e:
        Installer(tmp_path).install(release("1.0.0", art), art, lambda p: True)
    assert e.value.code == "unsafe_artefact"


def test_an_explicit_rollback_returns_to_the_previous_version_and_can_itself_be_undone(tmp_path):
    inst = Installer(tmp_path)
    with pytest.raises(UpdateError) as e:
        inst.rollback()
    assert e.value.code == "nothing_to_roll_back_to"
    for v in ("1.0.0", "1.1.0"):
        r, a = good(v, v.encode())
        inst.install(r, a, lambda p: True)
    assert inst.rollback() == "1.0.0" and inst.current_version() == "1.0.0"
    assert inst.rollback() == "1.1.0"  # and forward again
    assert Path(tmp_path / "current").is_symlink()


def test_a_failed_or_raising_health_check_never_leaves_an_unhealthy_version_current(tmp_path):
    """ATLAS-UPD-042: a false and a raising health check are treated alike, on a first install and on an upgrade."""

    def boom(_path):
        raise RuntimeError("launch failed")

    for check in (lambda p: False, boom):
        first = Installer(tmp_path / f"first-{id(check)}")
        r, a = good("1.0.0")
        with pytest.raises(UpdateError) as e:
            first.install(r, a, check)
        assert e.value.code == "unhealthy_first_install" and first.current_version() is None and not (first.root / "versions" / "1.0.0").exists()
        upgrade = Installer(tmp_path / f"up-{id(check)}")
        upgrade.install(r, a, lambda p: True)
        r2, a2 = good("1.1.0", b"new")
        with pytest.raises(UpdateError) as e2:
            upgrade.install(r2, a2, check)
        assert e2.value.code == "unhealthy_rolled_back" and upgrade.current_version() == "1.0.0"


def test_a_signed_zip_bomb_or_deceptive_size_metadata_is_refused_and_the_old_version_is_untouched(tmp_path, monkeypatch):
    """ATLAS-UPD-043: declared sizes, the aggregate, the compression ratio and the bytes actually written are all bounded; staging is cleaned."""
    from atlas_core import updater

    inst = Installer(tmp_path)
    r1, a1 = good("1.0.0")
    inst.install(r1, a1, lambda p: True)
    monkeypatch.setattr(updater, "MAX_EXPANDED_BYTES", 5 * (1 << 20))
    monkeypatch.setattr(updater, "MAX_MEMBER_BYTES", 4 * (1 << 20))

    def deflated(files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(name, data)
        return buffer.getvalue()

    bombs = {
        "ratio": deflated({"a": b"\0" * (3 << 20)}),  # 3 MiB of zeros compresses to ~3 KB
        "member": deflated({"a": b"x" * ((4 << 20) + 1)}),
        "aggregate": deflated({f"f{i}": bytes(range(256)) * 4096 for i in range(6)}),
    }
    for name, art in bombs.items():
        r, a = release("1.1.0", art), art
        with pytest.raises(UpdateError) as e:
            inst.install(r, a, lambda p: True)
        assert e.value.code == "unsafe_artefact", name
        assert inst.current_version() == "1.0.0" and not list((tmp_path / "versions").glob(".staging-*"))
    # deceptive metadata: the declared size says small, the real stream is bigger
    art = deflated({"a": b"y" * (3 << 20)})
    real_check = updater._check_sizes
    monkeypatch.setattr(updater, "_check_sizes", lambda members: None)  # as if the header lied
    monkeypatch.setattr(updater, "MAX_EXPANDED_BYTES", 1 << 20)
    with pytest.raises(UpdateError) as e:
        inst.install(release("1.2.0", art), art, lambda p: True)
    assert e.value.code == "unsafe_artefact" and inst.current_version() == "1.0.0" and real_check


# ---- UC-L17: an additive-schema check at rollback, and a verified backup before every install ------------------------------------------------------------
DATA = {"tasks": 2, "designation": 2, "records": 1}


def schema_release(version: str, schemas, tag: bytes = b"ok", signer: Ed25519PrivateKey = SIGNER):
    art = bundle({"Atlas.app/Contents/MacOS/Atlas": tag + version.encode()})
    body = {"version": version, "sha256": hashlib.sha256(art).hexdigest(), "size": len(art)}
    if schemas is not None:
        body["schemas"] = schemas
    manifest = json.dumps(body).encode()
    return manifest, signer.sign(manifest), art


def install_all(inst: Installer, releases) -> None:
    for version, schemas in releases:
        manifest, sig, art = schema_release(version, schemas)
        inst.install(verify_release(manifest, sig, SIGNER.public_key()), art, lambda p: True)


def write_folder(folder: Path, parts) -> Path:
    folder.mkdir()
    for name, data in zip(("manifest.json", "manifest.sig", "artefact.zip"), parts, strict=True):
        (folder / name).write_bytes(data)
    return folder


def test_a_rollback_to_a_version_that_does_not_understand_the_datas_schemas_is_refused_and_nothing_switches(tmp_path):
    inst = Installer(tmp_path)
    install_all(inst, (("1.0.0", {"tasks": 1, "designation": 2, "records": 1}), ("1.1.0", {"tasks": 2, "designation": 2, "records": 1})))
    with pytest.raises(UpdateError) as e:
        inst.rollback(DATA)  # the data's task store is at schema 2; 1.0.0 understands only 1
    assert e.value.code == "schema_newer_than_target" and inst.current_version() == "1.1.0"
    assert os.readlink(tmp_path / "previous").endswith("1.0.0")  # nothing switched
    assert inst.rollback({"tasks": 1, "designation": 2}) == "1.0.0"  # data the target understands: allowed


def test_a_rollback_to_a_version_whose_schemas_were_never_recorded_or_that_lacks_a_store_is_refused(tmp_path):
    inst = Installer(tmp_path / "a")
    install_all(inst, (("1.0.0", None), ("1.1.0", DATA)))
    with pytest.raises(UpdateError) as e:
        inst.rollback(DATA)
    assert e.value.code == "schema_unknown" and inst.current_version() == "1.1.0"
    other = Installer(tmp_path / "b")
    install_all(other, (("1.0.0", {"tasks": 2}), ("1.1.0", DATA)))
    with pytest.raises(UpdateError) as e:
        other.rollback(DATA)  # 1.0.0 has no records store at all
    assert e.value.code == "schema_newer_than_target" and other.current_version() == "1.1.0"


@pytest.mark.parametrize("schemas", [[1], {"Tasks": 1}, {"tasks": -1}, {"tasks": True}, {"tasks": "2"}, {"../x": 1}])
def test_a_malformed_schema_map_in_a_signed_manifest_is_refused(schemas):
    manifest, sig, _art = schema_release("1.0.0", schemas)
    with pytest.raises(UpdateError) as e:
        verify_release(manifest, sig, SIGNER.public_key())
    assert e.value.code == "bad_manifest"


def test_the_owners_rollback_checks_the_running_cores_schemas(tmp_path):
    from atlas_core.app import current_schemas
    from atlas_core.updater import UpdateOperations

    inst = Installer(tmp_path)
    older = {**current_schemas(), "tasks": current_schemas()["tasks"] - 1}
    install_all(inst, (("1.0.0", older), ("1.1.0", current_schemas())))
    with pytest.raises(UpdateError) as e:
        UpdateOperations(inst, SIGNER.public_key()).rollback()  # without the data's schemas there is no rollback at all
    assert e.value.code == "schema_unknown" and inst.current_version() == "1.1.0"
    with pytest.raises(UpdateError) as e:
        UpdateOperations(inst, SIGNER.public_key(), data_schemas=current_schemas).rollback()  # the running Core's stores are newer than 1.0.0 understands
    assert e.value.code == "schema_newer_than_target" and inst.current_version() == "1.1.0"


def test_an_update_is_installed_only_after_a_verified_backup_and_a_failed_backup_installs_nothing(tmp_path):
    from atlas_core.updater import UpdateOperations

    calls = []
    ops = UpdateOperations(Installer(tmp_path / "root"), SIGNER.public_key(), data_schemas=lambda: DATA)
    first = write_folder(tmp_path / "r1", schema_release("1.0.0", DATA))
    with pytest.raises(UpdateError) as e:
        ops.install_from(first)  # no backup set up: no install
    assert e.value.code == "backup_not_set_up" and ops.status()["installed"] is None
    ops.backup = lambda: (calls.append("backup"), False)[1]
    with pytest.raises(UpdateError) as e:
        ops.install_from(first)
    assert e.value.code == "backup_failed" and ops.status()["installed"] is None and not (tmp_path / "root" / "versions" / "1.0.0").exists()
    ops.backup = lambda: (calls.append("backup"), True)[1]
    assert ops.install_from(first) == {"installed": "1.0.0", "restart_needed": True}
    calls.clear()
    with pytest.raises(UpdateError) as e:
        ops.install_from(write_folder(tmp_path / "r0", schema_release("0.9.0", DATA)))
    assert e.value.code == "not_newer" and calls == []  # a release refused anyway costs no backup
    ops.install_from(write_folder(tmp_path / "r2", schema_release("1.1.0", DATA)))
    assert calls == ["backup"]
    assert ops.rollback() == {"installed": "1.0.0", "restart_needed": True}  # the data is understood by 1.0.0


def test_an_update_that_cannot_read_the_memory_store_is_refused_before_backup(tmp_path):
    from atlas_core.app import current_schemas
    from atlas_core.memory import SCHEMA_VERSION
    from atlas_core.updater import UpdateOperations

    schemas = current_schemas()
    assert schemas["memory"] == SCHEMA_VERSION
    old_schemas = {name: version for name, version in schemas.items() if name != "memory"}
    installer = Installer(tmp_path / "app")
    backups = []
    ops = UpdateOperations(installer, SIGNER.public_key(), data_schemas=current_schemas, backup=lambda: (backups.append(True), True)[1])
    assert ops.install_from(write_folder(tmp_path / "r1", schema_release("1.0.0", schemas)))["installed"] == "1.0.0"
    backups.clear()

    incomplete = write_folder(tmp_path / "r2", schema_release("1.1.0", old_schemas))
    with pytest.raises(UpdateError) as stale:
        ops.install_from(incomplete)
    assert stale.value.code == "schema_newer_than_target"

    unspecified = write_folder(tmp_path / "r3", schema_release("1.2.0", None))
    with pytest.raises(UpdateError) as unknown:
        ops.install_from(unspecified)
    assert unknown.value.code == "schema_unknown"
    assert backups == []
    assert installer.current_version() == "1.0.0"
