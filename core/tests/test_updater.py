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


@pytest.mark.parametrize("old_version", [None, 1])
def test_rollback_cannot_switch_to_a_reader_that_does_not_understand_declines(tmp_path, old_version):
    from atlas_core.actions import APPROVAL_SCHEMA_VERSION
    from atlas_core.app import current_schemas

    inst = Installer(tmp_path)
    supported = current_schemas()
    assert supported["approval_journal"] == APPROVAL_SCHEMA_VERSION
    old = {key: version for key, version in supported.items() if key != "approval_journal"}
    if old_version is not None:
        old["approval_journal"] = old_version
    install_all(inst, (("1.0.0", old), ("1.1.0", supported)))
    with pytest.raises(UpdateError) as error:
        inst.rollback(supported)
    assert error.value.code == "schema_newer_than_target" and inst.current_version() == "1.1.0"


def test_failed_candidate_never_activates_or_replaces_the_existing_rollback_target(tmp_path):
    inst = Installer(tmp_path)
    for version in ("1.0.0", "1.1.0"):
        inst.install(*good(version), lambda _: True)
    manifest, signature, artifact = schema_release("1.2.0", DATA)
    checked = verify_release(manifest, signature, SIGNER.public_key())

    observed = []

    def cannot_boot(path):
        observed.append((path.name, path.is_dir(), inst.current_version(), (tmp_path / "previous").resolve().name))
        return False

    with pytest.raises(UpdateError) as error:
        inst.install(checked, artifact, cannot_boot)
    assert error.value.code == "unhealthy_rolled_back"
    assert len(observed) == 1 and observed[0][0].startswith(".staging-1.2.0-")
    assert observed[0][1:] == (True, "1.1.0", "1.0.0")
    assert inst.current_version() == "1.1.0"
    assert not (tmp_path / "versions" / "1.2.0").exists()
    assert inst.schemas_of("1.2.0") is None
    assert inst.rollback() == "1.0.0"
    assert inst.rollback() == "1.1.0"
    assert inst.install(checked, artifact, lambda _: True) == "1.2.0"


def test_interrupted_candidate_probe_leaves_only_recoverable_staging_and_keeps_old_version(tmp_path, monkeypatch):
    from atlas_core import updater

    inst = Installer(tmp_path)
    inst.install(*good("1.0.0"), lambda _: True)
    remove = updater.shutil.rmtree

    def stop_without_cleanup(path):
        monkeypatch.setattr(updater.shutil, "rmtree", lambda *_args, **_kwargs: None)
        assert path.name.startswith(".staging-1.1.0-") and path.stat().st_mode & 0o777 == 0o700
        raise SystemExit

    with pytest.raises(SystemExit):
        inst.install(*good("1.1.0"), stop_without_cleanup)
    monkeypatch.setattr(updater.shutil, "rmtree", remove)
    assert len(list((tmp_path / "versions").glob(".staging-1.1.0-*"))) == 1
    assert not (tmp_path / "versions" / "1.1.0").exists()
    restarted = Installer(tmp_path)
    assert not list((tmp_path / "versions").glob(".staging-1.1.0-*"))
    assert restarted.current_version() == "1.0.0"
    assert restarted.install(*good("1.1.0"), lambda _: True) == "1.1.0"


def test_host_preflight_rejects_incomplete_or_apple_unverified_bundle(tmp_path, monkeypatch):
    import plistlib

    from atlas_core import host
    from atlas_core.host import HostOptions, _updates

    checks = []

    def synthetic_app_signature(path):
        checks.append(path)
        return len(checks) > 1

    monkeypatch.setattr(host, "_signed_mac_update", synthetic_app_signature)
    boots = []

    def synthetic_boot(path):
        boots.append(path)
        return len(boots) > 1

    monkeypatch.setattr(host, "_update_core_help", synthetic_boot)
    key = tmp_path / "release.pub"
    key.write_bytes(SIGNER.public_key().public_bytes_raw())
    updater = _updates(HostOptions(update_root=tmp_path / "app", update_pubkey=key))
    assert updater is not None
    updater.data_schemas = lambda: DATA
    updater.backup = lambda: True
    paths = {
        "Info.plist": plistlib.dumps(
            {"CFBundleExecutable": "Atlas", "CFBundlePackageType": "APPL", "AtlasRequiresBundledCore": True, "CFBundleShortVersionString": "1.0.0"}
        ),
        "MacOS/Atlas": b"synthetic executable not run",
        "Resources/python/bin/python3": b"synthetic runtime not run",
        "Resources/Atlas_AtlasKit.bundle/resource": b"synthetic package resource",
    }

    def encode(with_runtime):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as compressed:
            for path, data in paths.items():
                if path.endswith("python3") and not with_runtime:
                    continue
                member = zipfile.ZipInfo(f"Atlas.app/Contents/{path}")
                member.external_attr = (0o755 if path.endswith(("Atlas", "python3")) else 0o644) << 16
                compressed.writestr(member, data)
        artefact = archive.getvalue()
        manifest = json.dumps({"version": "1.0.0", "sha256": hashlib.sha256(artefact).hexdigest(), "size": len(artefact), "schemas": DATA}).encode()
        return manifest, SIGNER.sign(manifest), artefact

    with pytest.raises(UpdateError) as error:
        updater.install_from(write_folder(tmp_path / "incomplete", encode(False)))
    assert error.value.code == "unhealthy_first_install" and updater.status()["installed"] is None
    assert not checks  # never assess a missing runtime
    complete = write_folder(tmp_path / "complete", encode(True))
    prior_plist = paths["Info.plist"]
    paths["Info.plist"] = plistlib.dumps(plistlib.loads(prior_plist) | {"CFBundleShortVersionString": "9.0.0"})
    with pytest.raises(UpdateError, match="unhealthy_first_install"):
        updater.install_from(write_folder(tmp_path / "mislabelled", encode(True)))
    assert not checks and not boots and updater.status()["installed"] is None
    paths["Info.plist"] = prior_plist
    with pytest.raises(UpdateError, match="unhealthy_first_install"):
        updater.install_from(complete)
    assert updater.status()["installed"] is None
    assert not boots
    with pytest.raises(UpdateError, match="unhealthy_first_install"):
        updater.install_from(complete)
    assert updater.status()["installed"] is None and len(boots) == 1
    result = updater.install_from(complete)
    assert result == {"installed": "1.0.0", "restart_needed": True}
    assert [path.name for path in checks] == ["Atlas.app", "Atlas.app", "Atlas.app"]
    assert updater.verify_selected_app("1.0.0") == result
    assert len(boots) == 2  # locating the installed release only checks integrity; it does not start the helper


def test_signed_update_pins_release_bytes_before_backup_mutation(tmp_path):
    from atlas_core.updater import UpdateOperations

    selected = write_folder(tmp_path / "selected", schema_release("3.1.0", DATA, tag=b"approved"))
    other = schema_release("3.1.0", DATA, tag=b"other")[2]

    def backup():
        (selected / "artefact.zip").write_bytes(other)
        return True

    root = tmp_path / "installed"
    ops = UpdateOperations(Installer(root), SIGNER.public_key(), data_schemas=lambda: DATA, backup=backup)
    assert ops.install_from(selected)["installed"] == "3.1.0"
    assert (root / "current/Atlas.app/Contents/MacOS/Atlas").read_bytes() == b"approved3.1.0"


def test_update_never_opens_a_linked_chosen_folder_or_file(tmp_path):
    from atlas_core.updater import UpdateOperations

    selected = write_folder(tmp_path / "selected", schema_release("3.1.0", DATA))
    alias = tmp_path / "alias"
    alias.symlink_to(selected, target_is_directory=True)
    ops = UpdateOperations(Installer(tmp_path / "installed"), SIGNER.public_key(), data_schemas=lambda: DATA, backup=lambda: pytest.fail("started backup"))
    with pytest.raises(UpdateError, match="bad_release_folder"):
        ops.install_from(alias)
    original = tmp_path / "elsewhere.zip"
    (selected / "artefact.zip").rename(original)
    (selected / "artefact.zip").symlink_to(original)
    with pytest.raises(UpdateError, match="bad_release_folder"):
        ops.install_from(selected)


@pytest.mark.parametrize(
    "entries",
    [
        {"Atlas.app/Contents/A": b"first", "atlas.app/Contents/B": b"case-equivalent parent"},
        {"Atlas.app/café": b"NFC", "Atlas.app/cafe\u0301": b"NFD"},
        {"Atlas.app/Contents/a/../outside": b"noncanonical"},
        {"Atlas.app/Contents/Sub": b"file", "Atlas.app/Contents/Sub/start": b"child"},
    ],
)
def test_even_a_signed_release_with_ambiguous_paths_is_refused_before_backup(tmp_path, entries):
    from atlas_core.updater import UpdateOperations

    data = bundle(entries)
    body = json.dumps({"version": "3.1.0", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "schemas": DATA}).encode()
    folder = write_folder(tmp_path / "release", (body, SIGNER.sign(body), data))
    inst = Installer(tmp_path / "installed")
    ops = UpdateOperations(inst, SIGNER.public_key(), data_schemas=lambda: DATA, backup=lambda: pytest.fail("started backup"))
    with pytest.raises(UpdateError, match="unsafe_artefact"):
        ops.install_from(folder)
    assert inst.current_version() is None


def test_a_rollback_pointer_is_not_an_authorization_to_open_an_outside_or_linked_version(tmp_path):
    root = tmp_path / "root"
    inst = Installer(root)
    install_all(inst, (("1.0.0", DATA), ("1.1.0", DATA)))
    previous = root / "previous"
    previous.unlink()
    outsider = tmp_path / "outside" / "1.0.0"
    outsider.mkdir(parents=True)
    previous.symlink_to(outsider, target_is_directory=True)
    with pytest.raises(UpdateError, match="nothing_to_roll_back_to"):
        inst.rollback(DATA)
    previous.unlink()
    (root / "versions/3.0.0").symlink_to(outsider, target_is_directory=True)
    previous.symlink_to("versions/3.0.0", target_is_directory=True)
    with pytest.raises(UpdateError, match="nothing_to_roll_back_to"):
        inst.rollback(DATA)
    assert inst.current_version() == "1.1.0"


def test_a_filesystem_refusal_at_activation_preserves_both_version_links_and_allows_retry(tmp_path, monkeypatch):
    inst = Installer(tmp_path)
    for version in ("1.0.0", "1.1.0"):
        inst.install(*good(version), lambda _: True)
    point = inst._point

    def refuse(name, version):
        if name == "current" and version == "1.2.0":
            raise OSError("synthetic release activation refused")
        point(name, version)

    manifest, signature, artifact = schema_release("1.2.0", DATA)
    checked = verify_release(manifest, signature, SIGNER.public_key())
    monkeypatch.setattr(inst, "_point", refuse)
    with pytest.raises(UpdateError, match="unhealthy_rolled_back"):
        inst.install(checked, artifact, lambda _: True)
    assert inst.current_version() == "1.1.0"
    assert inst.version_at("previous") == "1.0.0"
    assert not (tmp_path / "versions/1.2.0").exists() and inst.schemas_of("1.2.0") is None
    monkeypatch.setattr(inst, "_point", point)
    assert inst.install(*good("1.2.0"), lambda _: True) == "1.2.0"


def test_live_schema_change_during_candidate_health_check_refuses_activation(tmp_path):
    from atlas_core.updater import UpdateOperations

    root = tmp_path / "installed"
    installer = Installer(root)
    current = dict(DATA)
    ageing = next(iter(current))
    changed = False

    def health(_path):
        if changed:
            current[ageing] += 1
        return True

    ops = UpdateOperations(installer, SIGNER.public_key(), healthy=health, data_schemas=lambda: current, backup=lambda: True)
    first = write_folder(tmp_path / "r1", schema_release("1.0.0", DATA))
    second = write_folder(tmp_path / "r2", schema_release("1.1.0", DATA))
    assert ops.install_from(first)["installed"] == "1.0.0"
    changed = True
    with pytest.raises(UpdateError, match="schema_newer_than_target"):
        ops.install_from(second)
    assert installer.current_version() == "1.0.0"
    assert installer.version_at("previous") is None
    assert {p.name for p in (root / "versions").iterdir()} == {"1.0.0"}
    assert installer.schemas_of("1.1.0") is None


@pytest.mark.parametrize("change", ["bytes", "mode", "injected_file", "link"])
def test_healthy_but_mutated_staging_is_never_activated(tmp_path, change):
    inst = Installer(tmp_path)
    good = bundle({"Atlas.app/Contents/MacOS/Atlas": b"old"})
    inst.install(release("1.0.0", good), good, lambda _: True)
    new = bundle({"Atlas.app/Contents/MacOS/Atlas": b"next"})
    executable = "Atlas.app/Contents/MacOS/Atlas"

    def health(staging):
        target = staging / executable
        if change == "bytes":
            target.write_bytes(b"evil")  # same byte count
        elif change == "mode":
            target.chmod(0o400 if target.stat().st_mode & 0o777 != 0o400 else 0o600)
        elif change == "injected_file":
            (target.parent / "unreviewed").write_bytes(b"extra")
        else:
            target.unlink()
            target.symlink_to(tmp_path / "outside")
        return True

    with pytest.raises(UpdateError) as error:
        inst.install(release("1.1.0", new), new, health)
    assert error.value.code in {"unhealthy_rolled_back", "unsafe_artefact"}
    assert inst.current_version() == "1.0.0" and not (tmp_path / "versions" / "1.1.0").exists()
    assert (tmp_path / "current" / executable).read_bytes() == b"old"
    assert not list((tmp_path / "versions").glob(".staging-*"))


def test_rollback_refuses_a_modified_previously_verified_bundle(tmp_path):
    inst = Installer(tmp_path)
    install_all(inst, (("1.0.0", DATA), ("1.1.0", DATA)))
    executable = "Atlas.app/Contents/MacOS/Atlas"
    target = tmp_path / "versions" / "1.0.0" / executable
    original = target.read_bytes()
    target.write_bytes(b"x" * len(original))
    with pytest.raises(UpdateError, match="rollback_content_changed"):
        inst.rollback(DATA)
    assert inst.current_version() == "1.1.0" and inst.version_at("previous") == "1.0.0"
    target.write_bytes(original)
    assert inst.rollback(DATA) == "1.0.0"


@pytest.mark.parametrize("outcomes", [(0, 0), (1,), (0, 1), (0, "timeout")])
def test_macos_update_requires_integrity_and_a_developer_id_application_certificate(tmp_path, monkeypatch, outcomes):
    from types import SimpleNamespace

    from atlas_core import host

    calls = []

    def fake_run(args, **kw):
        assert kw["check"] is False and kw["timeout"] == 30
        outcome = outcomes[len(calls)]
        calls.append(args)
        if outcome == "timeout":
            raise host.subprocess.TimeoutExpired(args, 30)
        return SimpleNamespace(returncode=outcome)

    monkeypatch.setattr(host.sys, "platform", "darwin")
    monkeypatch.setattr(host.subprocess, "run", fake_run)
    target = tmp_path / "Atlas.app"
    assert host._signed_mac_update(target) == (outcomes == (0, 0))
    assert calls[0] == ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(target)]
    if len(calls) == 2:
        assert calls[1][:3] == ["/usr/bin/codesign", "--verify", "-R"]
        assert 'identifier "invalid.atlas.app"' in calls[1][3] and "anchor apple generic" in calls[1][3]
        assert "1.2.840.113635.100.6.1.13" in calls[1][3]
        assert calls[1][-1] == str(target)


def test_rollback_refuses_a_previous_version_that_fails_the_fresh_bundle_check(tmp_path):
    inst = Installer(tmp_path)
    inst.install(*good("1.0.0"), lambda _: True)
    inst.install(*good("1.1.0"), lambda _: True)
    calls = []

    def refuse(path):
        calls.append(path.name)
        return False

    with pytest.raises(UpdateError, match="rollback_preflight_failed"):
        inst.rollback(healthy=refuse)
    assert calls == ["1.0.0"]
    assert inst.current_version() == "1.1.0" and inst.version_at("previous") == "1.0.0"
    assert inst.rollback(healthy=lambda _: True) == "1.0.0"


def test_owner_locates_only_the_reviewed_intact_selected_bundle_without_writing(tmp_path):
    from test_first_use_workflow import _api
    from test_operations_api import OpsWorld, _release_folder

    from atlas_core.api import Request
    from atlas_core.identity import sign_request
    from atlas_core.updater import UpdateOperations

    signer = Ed25519PrivateKey.generate()
    installed = tmp_path / "install"
    checking = []

    def synthetic_preflight(path):
        checking.append(path.name)
        return True

    ops = UpdateOperations(Installer(installed), signer.public_key(), rollback_healthy=synthetic_preflight)
    world = OpsWorld(tmp_path, updates=ops)
    core = world.build()
    try:
        # Prepare the synthetic installed version without starting a Mac app, and
        # then exercise the actual owner-only locate route independently of installing.
        ops.backup = lambda: True
        assert ops.install_from(Path(_release_folder(tmp_path / "candidate", "1.2.0", signer)))["installed"] == "1.2.0"

        def backup_must_not_run():
            pytest.fail("locate must not write or take a backup")

        ops.backup = backup_must_not_run
        path = "/v1/app/updates/locate"
        selected = {"version": "1.2.0"}
        call = _api(world, core)
        before = ops.status()
        assert call("POST", path, selected) == {"installed": "1.2.0", "restart_needed": True}
        assert checking == ["1.2.0"] and ops.status() == before
        assert call("POST", path, {"version": "1.1.0"})["refused"] == "selected_version_changed"
        assert call("POST", path, {"version": "../1.2.0"}, status=400)["code"] == "invalid_request"
        assert call("POST", path, selected | {"folder": "/tmp"}, status=400)["code"] == "invalid_request"

        # A registered paired fixture must not learn which app was selected.
        message = json.dumps(selected).encode()
        headers = sign_request(world.device_key, "phone-device-0001", "POST", path, message, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", path, headers, message)).status == 403
        target = installed / "versions/1.2.0/Atlas.app/Contents/MacOS/Atlas"
        target.write_bytes(b"modified")
        assert call("POST", path, selected)["refused"] == "rollback_content_changed"
        assert checking == ["1.2.0"] and ops.status() == before
    finally:
        world.close()


@pytest.mark.parametrize("outcome", ["ok", "missing-help", "nonzero", "timeout"])
def test_update_smoke_starts_only_signed_helpers_fixed_help_command_isolated(tmp_path, monkeypatch, outcome):
    from atlas_core import host

    exe = tmp_path / "Atlas.app" / "Contents" / "Resources" / "python" / "bin" / "python3"
    monkeypatch.setattr(host.sys, "platform", "darwin")
    monkeypatch.setenv("ATLAS_INHERITED_TEST_SECRET", "not copied")
    calls = []

    def run(args, **options):
        calls.append(args)
        assert args == [str(exe), "-I", "-B", "-m", "atlas_core.serve", "--help"]
        env = options["env"]
        assert set(env) == {"HOME", "TMPDIR", "PATH", "LC_ALL"}
        assert env["HOME"] == env["TMPDIR"] == options["cwd"]
        assert Path(env["HOME"]).is_dir() and Path(env["HOME"]) != tmp_path
        assert options["stdin"] == host.subprocess.DEVNULL and options["timeout"] == 20
        if outcome == "timeout":
            raise host.subprocess.TimeoutExpired(args, 20)
        result = b"--data-dir and --socket" if outcome != "missing-help" else b"unexpected"
        return host.subprocess.CompletedProcess(args, 1 if outcome == "nonzero" else 0, stdout=result)

    monkeypatch.setattr(host.subprocess, "run", run)
    assert host._update_core_help(exe) == (outcome == "ok")
    assert len(calls) == 1


def test_managed_rollback_and_locate_refuse_a_version_mismatch_before_a_bundle_boot(tmp_path):
    from atlas_core.updater import UpdateOperations

    booted = []
    actual = {"1.0.0": "1.0.0", "1.1.0": "1.1.0"}
    signed = SIGNER.public_key()

    def version_matches(path, expected):
        assert path.is_dir()
        return actual[expected] == expected

    def boot(path):
        booted.append(path.name)
        return True

    ops = UpdateOperations(
        Installer(tmp_path / "versions-root"),
        signed,
        backup=lambda: True,
        data_schemas=lambda: DATA,
        rollback_healthy=boot,
        locate_healthy=lambda _: True,
        version_matches=version_matches,
    )
    ops.install_from(write_folder(tmp_path / "first", schema_release("1.0.0", DATA)))
    ops.install_from(write_folder(tmp_path / "second", schema_release("1.1.0", DATA)))
    previous = ops.status()
    actual["1.0.0"] = "9.0.0"
    with pytest.raises(UpdateError, match="rollback_preflight_failed"):
        ops.rollback()
    actual["1.1.0"] = "9.0.1"
    with pytest.raises(UpdateError, match="selected_app_unverified"):
        ops.verify_selected_app("1.1.0")
    assert ops.status() == previous and booted == []


def test_packaged_update_does_not_replace_running_release_with_an_older_signed_bundle(tmp_path):
    from atlas_core.updater import UpdateOperations

    signer = SIGNER.public_key()
    current = Installer(tmp_path / "app")

    def unexpected():
        pytest.fail("A non-upgrade must be refused before backup")

    operations = UpdateOperations(current, signer, data_schemas=lambda: DATA, backup=unexpected, running_version="2.0.0")
    for version in ("1.9.9", "2.0.0"):
        with pytest.raises(UpdateError, match="not_newer"):
            operations.install_from(write_folder(tmp_path / version, schema_release(version, DATA)))
    assert operations.status() == {"installed": None, "can_roll_back": False}
    operations.backup = lambda: True
    assert operations.install_from(write_folder(tmp_path / "later", schema_release("2.0.1", DATA)))["installed"] == "2.0.1"


def test_invalid_or_symlinked_release_key_keeps_managed_updates_off(tmp_path):
    from atlas_core import host

    valid = tmp_path / "valid.pub"
    valid.write_bytes(SIGNER.public_key().public_bytes_raw())
    symlink = tmp_path / "symlink.pub"
    symlink.symlink_to(valid)
    malformed = tmp_path / "malformed.pub"
    malformed.write_bytes(b"bad")
    shared = tmp_path / "shared.pub"
    shared.write_bytes(valid.read_bytes())
    shared.chmod(0o666)
    for path in (symlink, malformed, shared, tmp_path / "missing"):
        assert host._updates(host.HostOptions(update_root=tmp_path / "app", update_pubkey=path)) is None
    assert not (tmp_path / "app").exists()
    assert host._updates(host.HostOptions(update_root=tmp_path / "app", update_pubkey=valid, running_release_version="2.0.0")) is not None


@pytest.mark.parametrize("cut", ["before_schema_receipt", "before_active_pointer"])
def test_restart_accepts_only_the_same_signed_detached_update_without_overwriting(tmp_path, monkeypatch, cut):
    from atlas_core.updater import UpdateOperations

    root = tmp_path / "versions-root"
    installer = Installer(root)
    install_all(installer, (("1.0.0", DATA), ("1.1.0", DATA)))
    signed = write_folder(tmp_path / "signed-update", schema_release("1.2.0", DATA))
    different = write_folder(tmp_path / "different-update", schema_release("1.2.0", DATA, b"different build"))
    before = root / "versions" / "1.1.0" / "Atlas.app/Contents/MacOS/Atlas"
    owner_data = tmp_path / "private.db"
    owner_data.write_bytes(b"untouched owner database")
    backups = []

    def make_ops(port):
        return UpdateOperations(
            port,
            SIGNER.public_key(),
            backup=lambda: backups.append(owner_data.read_bytes()) is None,
            data_schemas=lambda: DATA,
            healthy=lambda p: (p / "Atlas.app/Contents/MacOS/Atlas").read_bytes() == b"ok1.2.0",
        )

    def interrupted(*args):
        raise SystemExit

    prior = installer._point
    with monkeypatch.context() as patch:
        if cut == "before_schema_receipt":
            patch.setattr(installer, "_record_schemas", interrupted)
        else:

            def stop_before_activate(name, version):
                if name == "current":
                    interrupted()
                prior(name, version)

            patch.setattr(installer, "_point", stop_before_activate)
        with pytest.raises(SystemExit):
            make_ops(installer).install_from(signed)

    restarted = Installer(root)
    recovered = make_ops(restarted)
    detached = root / "versions" / "1.2.0"
    initial_id = detached.stat().st_ino
    assert before.read_bytes() == b"ok1.1.0" and detached.is_dir()
    assert recovered.status() == {"installed": "1.1.0", "can_roll_back": True}
    assert restarted.version_at("previous") == "1.0.0"
    assert not (root / ".switch-in-progress.json").exists()
    with pytest.raises(UpdateError) as changed:
        recovered.install_from(different)
    assert changed.value.code == "version_already_on_disk" and restarted.current_version() == "1.1.0"
    assert recovered.install_from(signed) == {"installed": "1.2.0", "restart_needed": True}
    assert detached.stat().st_ino == initial_id and owner_data.read_bytes() == b"untouched owner database"
    assert len(backups) == 3 and all(item == owner_data.read_bytes() for item in backups)
    reopened = Installer(root)
    assert reopened.current_version() == "1.2.0" and reopened.rollback(DATA) == "1.1.0"


def test_recovery_rechecks_real_installed_bytes_before_adopting_detached_candidate(tmp_path, monkeypatch):
    installer = Installer(tmp_path)
    installer.install(*good("1.0.0"), lambda _: True)

    def interrupted(*args):
        raise SystemExit

    with monkeypatch.context() as patch:
        patch.setattr(installer, "_record_schemas", interrupted)
        with pytest.raises(SystemExit):
            installer.install(*good("1.1.0"), lambda _: True)
    existing = tmp_path / "versions/1.1.0/Atlas.app/Contents/MacOS/Atlas"
    existing.write_bytes(b"modified")
    restarted = Installer(tmp_path)
    with pytest.raises(UpdateError) as exc:
        restarted.install(*good("1.1.0"), lambda _: True)
    assert exc.value.code == "version_already_on_disk" and existing.read_bytes() == b"modified"
    assert restarted.current_version() == "1.0.0"


def test_process_exit_at_update_activation_leaves_recoverable_exact_signed_release(tmp_path):
    import subprocess
    import sys

    from atlas_core.updater import UpdateOperations

    root = tmp_path / "installed"
    install_all(Installer(root), (("1.0.0", DATA),))
    candidate = write_folder(tmp_path / "selected", schema_release("1.1.0", DATA))
    child = """
import json
import os
import sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from atlas_core.updater import Installer, UpdateOperations
installer = Installer(Path(sys.argv[1]))
prior = installer._point
def cut(name, version):
    if name == "current":
        os._exit(73)
    prior(name, version)
installer._point = cut
ops = UpdateOperations(installer, Ed25519PublicKey.from_public_bytes(bytes.fromhex(sys.argv[3])),
                       backup=lambda: True, data_schemas=lambda: json.loads(sys.argv[4]))
ops.install_from(Path(sys.argv[2]))
"""
    status = subprocess.run(
        [sys.executable, "-c", child, str(root), str(candidate), SIGNER.public_key().public_bytes_raw().hex(), json.dumps(DATA)],
        check=False,
        capture_output=True,
        timeout=15,
    )
    assert status.returncode == 73, status.stderr.decode()
    fresh = Installer(root)
    assert fresh.current_version() == "1.0.0"
    assert (root / "versions/1.1.0/Atlas.app/Contents/MacOS/Atlas").read_bytes() == b"ok1.1.0"
    retry = UpdateOperations(fresh, SIGNER.public_key(), backup=lambda: True, data_schemas=lambda: DATA)
    assert retry.install_from(candidate) == {"installed": "1.1.0", "restart_needed": True}
    assert Installer(root).current_version() == "1.1.0"


def test_restart_after_active_pointer_commit_keeps_new_version_and_rollback_target(tmp_path, monkeypatch):
    installer = Installer(tmp_path)
    install_all(installer, (("1.0.0", DATA), ("1.1.0", DATA)))
    prior = installer._point

    def stop_after_current(name, version):
        prior(name, version)
        if name == "current":
            raise SystemExit

    with monkeypatch.context() as patch:
        patch.setattr(installer, "_point", stop_after_current)
        with pytest.raises(SystemExit):
            install_all(installer, (("1.2.0", DATA),))
    assert (tmp_path / ".switch-in-progress.json").exists()
    reopened = Installer(tmp_path)
    assert (reopened.current_version(), reopened.version_at("previous")) == ("1.2.0", "1.1.0")
    assert not (tmp_path / ".switch-in-progress.json").exists()
    assert reopened.rollback(DATA) == "1.1.0"
    assert reopened.version_at("previous") == "1.2.0"


def test_invalid_switch_journal_does_not_change_existing_or_delete_version_trees(tmp_path):
    installer = Installer(tmp_path)
    install_all(installer, (("1.0.0", DATA), ("1.1.0", DATA)))
    journal = tmp_path / ".switch-in-progress.json"
    journal.write_text(json.dumps({"target": "1.2.0", "running": "1.2.0", "earlier": "1.0.0"}), encoding="utf-8")
    with pytest.raises(UpdateError) as err:
        Installer(tmp_path)
    assert err.value.code == "unsafe_artefact"
    assert (installer.current_version(), installer.version_at("previous")) == ("1.1.0", "1.0.0")
    assert {folder.name for folder in (tmp_path / "versions").iterdir()} == {"1.0.0", "1.1.0"}


def test_access_lost_after_previous_pointer_write_recovers_links_and_never_activates(tmp_path, monkeypatch):
    from atlas_core.updater import UpdateOperations

    root = tmp_path / "installed"
    installer = Installer(root)
    ops = UpdateOperations(installer, SIGNER.public_key(), healthy=lambda _: True, data_schemas=lambda: DATA, backup=lambda: True)
    for name in ("1.0.0", "1.1.0"):
        ops.install_from(write_folder(tmp_path / name, schema_release(name, DATA)))
    latest = write_folder(tmp_path / "candidate", schema_release("1.2.0", DATA))
    point = installer._point
    active = True

    def revoke_after_previous(name, version):
        nonlocal active
        point(name, version)
        if name == "previous" and version == "1.1.0":
            active = False

    monkeypatch.setattr(installer, "_point", revoke_after_previous)
    with pytest.raises(UpdateError, match="update_authority_lost"):
        ops.install_from(latest, owner_active=lambda: active)
    assert installer.current_version() == "1.1.0" and installer.version_at("previous") == "1.0.0"
    assert not (root / "versions/1.2.0").exists() and installer.schemas_of("1.2.0") is None
    assert not installer._switch_journal.exists()
    assert Installer(root).current_version() == "1.1.0"
    monkeypatch.setattr(installer, "_point", point)
    assert ops.install_from(latest)["installed"] == "1.2.0"


def test_rollback_rechecks_live_schema_after_native_preflight(tmp_path):
    from atlas_core.updater import UpdateOperations

    installer = Installer(tmp_path / "installed")
    schemas = dict(DATA)
    aged = next(iter(schemas))
    for name in ("1.0.0", "1.1.0"):
        release, signed, payload = schema_release(name, DATA)
        installer.install(verify_release(release, signed, SIGNER.public_key()), payload, lambda _: True)

    def verify(_candidate):
        schemas[aged] += 1
        return True

    ops = UpdateOperations(installer, SIGNER.public_key(), data_schemas=lambda: schemas, rollback_healthy=verify)
    with pytest.raises(UpdateError, match="schema_newer_than_target"):
        ops.rollback()
    assert installer.current_version() == "1.1.0" and installer.version_at("previous") == "1.0.0"
    assert not installer._switch_journal.exists()


def test_release_cannot_overwrite_an_empty_version_directory_created_at_publication(tmp_path, monkeypatch):
    from atlas_core import updater

    installer = Installer(tmp_path)
    installer.install(*good("1.0.0"), lambda _: True)
    competitor = []
    reserve = updater.rename_directory

    def publish(source, target):
        target.mkdir()
        competitor.append(target.stat().st_ino)
        reserve(source, target)

    monkeypatch.setattr(updater, "rename_directory", publish)
    with pytest.raises(UpdateError, match="version_already_on_disk"):
        installer.install(*good("1.1.0"), lambda _: True)
    root = tmp_path / "versions"
    target = root / "1.1.0"
    assert target.stat().st_ino == competitor[0] and list(target.iterdir()) == []
    assert installer.current_version() == "1.0.0" and not list(root.glob(".staging-*"))


def test_error_after_selection_is_unconfirmed_not_a_claim_that_the_previous_release_was_restored(tmp_path, monkeypatch):
    installer = Installer(tmp_path)
    installer.install(*good("1.0.0"), lambda _: True)
    point = installer._point

    def lose_acknowledgement(name, version):
        point(name, version)
        if name == "current" and version == "1.1.0":
            raise OSError("synthetic pointer acknowledgment lost")

    monkeypatch.setattr(installer, "_point", lose_acknowledgement)
    with pytest.raises(UpdateError, match="update_outcome_unconfirmed"):
        installer.install(*good("1.1.0"), lambda _: True)
    reopened = Installer(tmp_path)
    assert reopened.current_version() == "1.1.0" and reopened.version_at("previous") == "1.0.0"
    assert reopened.rollback() == "1.0.0"
