"""macOS host security and permission contracts, exercised with a fake Keychain and local folders."""

from __future__ import annotations

import hashlib
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from conftest import KEY, Clock
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_models import entry_dict

from atlas_core.access import GRANTED, MISSING, UNKNOWN
from atlas_core.designation import AnchorError, DesignationStore, Intent, OnboardingDecision
from atlas_core.host import HostEnv, HostOptions, HostUnavailable, build_config, load_manifest
from atlas_core.macos import FolderPermissions, KeychainAnchor, KeychainError, KeychainItems
from atlas_core.models import canonical


class FakeSecurity:
    """Behaves like the parts of `security` this code uses, over a dict; records every command line it was given."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.argvs: list[list[str]] = []
        self.fail = False

    def __call__(self, argv, input=None, **kw):
        self.argvs.append(list(argv))
        done = subprocess.CompletedProcess(argv, 0, "", "")
        if self.fail:
            done.returncode = 1
            return done
        if argv[1] == "find-generic-password":
            key = (argv[argv.index("-a") + 1], argv[argv.index("-s") + 1])
            if key in self.items:
                done.stdout = self.items[key] + "\n"
            else:
                done.returncode = 44
        elif argv[1] == "delete-generic-password":
            key = (argv[argv.index("-a") + 1], argv[argv.index("-s") + 1])
            done.returncode = 0 if self.items.pop(key, None) is not None else 44
        elif argv[1] == "-i":
            parts = shlex.split(input)
            assert parts[0] == "add-generic-password"
            key = (parts[parts.index("-a") + 1], parts[parts.index("-s") + 1])
            if "-U" in parts or key not in self.items:  # without -U an existing item is refused, as the real tool does
                self.items[key] = parts[parts.index("-w") + 1]
        return done


# ---- Keychain items and the anchor -------------------------------------------------------------------------------------------------------------------------------------------
def test_each_store_gets_its_own_random_key_created_once_and_never_on_a_command_line():
    sec = FakeSecurity()
    items = KeychainItems("owner", sec)
    first = {n: items.secret(n) for n in ("task-store", "designation-store", "documents-index")}
    assert len(set(first.values())) == 3 and all(len(v) == 64 and int(v, 16) >= 0 for v in first.values())
    assert {n: items.secret(n) for n in first} == first  # created once, then read back
    assert not any(v in " ".join(argv) for argv in sec.argvs for v in first.values())  # the value only travels on standard input


def test_first_provisioning_never_overwrites_a_key_a_competing_start_added_in_between():
    """Two starts race: both find no key, one adds, the other's add must not replace it. Both end up with the same stored key, and the data it protects is not orphaned."""
    sec = FakeSecurity()
    items = KeychainItems("owner", sec)
    real_read = items.read
    reads = []

    def read_then_lose_the_race(service):
        value = real_read(service)
        if not reads:  # our lookup found nothing; before our add, the competitor provisions its key
            sec.items[("owner", service)] = "c" * 64
        reads.append(service)
        return value

    items.read = read_then_lose_the_race
    assert items.secret("task-store") == "c" * 64
    assert sec.items[("owner", "atlas-task-store")] == "c" * 64  # not overwritten
    assert not any("-U" in " ".join(argv) for argv in sec.argvs)


def test_an_existing_key_is_returned_unchanged_and_no_write_is_issued():
    sec = FakeSecurity()
    sec.items[("owner", "atlas-task-store")] = "e" * 64
    assert KeychainItems("owner", sec).secret("task-store") == "e" * 64
    assert not [a for a in sec.argvs if a[1] == "-i"]


def test_a_failing_keychain_is_a_content_free_error():
    sec = FakeSecurity()
    sec.fail = True
    with pytest.raises(KeychainError) as e:
        KeychainItems("owner", sec).secret("task-store")
    assert str(e.value) in ("read", "write", "verify")


def test_the_keychain_anchor_follows_the_two_phase_rules_and_survives_a_restart():
    sec = FakeSecurity()
    anchor = KeychainAnchor(KeychainItems("owner", sec))
    assert anchor.read() is None
    anchor.initialize(0, "genesis")
    anchor.prepare(1, "h1", Intent("documents", "owner_withdrawn", "request-00001"))
    with pytest.raises(AnchorError, match="pending"):
        anchor.prepare(2, "h2", None)  # one unresolved change at a time
    again = KeychainAnchor(KeychainItems("owner", sec))  # a new process, the same Keychain
    record = again.read()
    assert (
        record
        and (record.seq, record.head) == (0, "genesis")
        and record.pending
        and record.pending.intent == Intent("documents", "owner_withdrawn", "request-00001")
    )
    again.commit(1, "h1")
    with pytest.raises(AnchorError, match="backwards"):
        again.prepare(1, "h1", None)
    again.prepare(2, "h2", None)
    again.abort()
    assert again.read().pending is None and again.read().seq == 1
    again.reset()
    assert again.read() is None


def test_an_unavailable_keychain_makes_the_anchor_refuse_with_oserror_so_the_store_fails_closed():
    sec = FakeSecurity()
    anchor = KeychainAnchor(KeychainItems("owner", sec))
    anchor.initialize(0, "g")
    sec.fail = True
    for call in (anchor.read, lambda: anchor.prepare(1, "h", None), lambda: anchor.commit(1, "h")):
        with pytest.raises(OSError, match="anchor unavailable"):
            call()


def test_a_designation_store_runs_on_the_keychain_anchor_and_detects_a_restored_older_database(tmp_path):
    sec, clock = FakeSecurity(), Clock()
    anchor = KeychainAnchor(KeychainItems("owner", sec))
    store = DesignationStore(tmp_path / "d.db", KEY, clock, anchor=anchor)
    store.apply(OnboardingDecision(enable=frozenset({"documents"})), "request-000001")
    snapshot = (tmp_path / "d.db").read_bytes()
    store.withdraw("documents", "request-000002")
    store.close()
    (tmp_path / "d.db").write_bytes(snapshot)  # the owner (or an attacker) restores the older database where documents is still enabled
    restored = DesignationStore(tmp_path / "d.db", KEY, clock, anchor=KeychainAnchor(KeychainItems("owner", sec)))
    assert restored.grants_for("documents") == [] or all(
        g["revoked"] for g in restored.grants_for("documents")
    )  # the Keychain record says it was withdrawn: no grant is honoured


# ---- the folder-permission probe ------------------------------------------------------------------------------------------------------------------------------------------------
def test_a_listable_folder_is_evidence_of_access_a_refusal_of_its_absence_and_anything_else_is_no_evidence(tmp_path, monkeypatch):
    docs, photos, gone = tmp_path / "docs", tmp_path / "photos", tmp_path / "gone"
    docs.mkdir()
    photos.mkdir()
    probe = FolderPermissions({"documents": docs, "photos": photos, "other": gone})
    assert probe.current("documents").state == GRANTED
    assert probe.current("other").state == UNKNOWN and probe.current("nothing-configured").state == UNKNOWN
    real = os.scandir

    def refuse(path, *a, **k):
        if Path(path) == photos:
            raise PermissionError(1, "Operation not permitted")  # what macOS gives for a folder TCC has not allowed
        return real(path, *a, **k)

    monkeypatch.setattr("atlas_core.macos.os.scandir", refuse)
    evidence = probe.current("photos")
    assert evidence.state == MISSING and evidence.source_type == "photos" and probe.current("documents").state == GRANTED


def test_the_probe_asks_the_system_every_time_and_keeps_no_cache(tmp_path, monkeypatch):
    folder = tmp_path / "f"
    folder.mkdir()
    probe = FolderPermissions({"documents": folder})
    assert probe.current("documents").state == GRANTED
    folder.rmdir()
    assert probe.current("documents").state == UNKNOWN  # the folder went: no stale "granted"


# ---- the host assembly -----------------------------------------------------------------------------------------------------------------------------------------------------------
def signed_manifest(models: Path, pub: Path) -> None:
    from atlas_core.models import MANIFEST_VERSION

    key = Ed25519PrivateKey.generate()
    models.mkdir(parents=True, exist_ok=True)
    doc = canonical({"manifest_version": MANIFEST_VERSION, "entries": [entry_dict("primary-1", {"w.safetensors": b"w"}, runtime="mlx")]})
    (models / "manifest.json").write_bytes(doc)
    (models / "manifest.sig").write_bytes(key.sign(doc))
    pub.write_bytes(key.public_key().public_bytes_raw())


def _folders(permissions):
    """The folder provider under whatever wrappers the host put on (the native sources' provider, the own-store provider)."""
    while not isinstance(permissions, FolderPermissions):
        permissions = permissions._inner
    return permissions


def test_the_host_refuses_a_second_data_folder_while_the_owning_one_holds_files_and_reads_no_key(tmp_path):
    """UC-040: the Keychain keys are account-wide; the first start records its folder as their owner. A start of another folder, while the
    owner still holds its stores, is refused with its own error (serve exit 8) before any key is read or created."""
    from atlas_core import serve
    from atlas_core.host import NotKeyOwner

    sec = FakeSecurity()
    build_config(tmp_path / "first", tmp_path / "s", None, HostOptions(), HostEnv("darwin", sec, "owner", runtime=object()))
    assert any(f.name.endswith(".db") for f in (tmp_path / "first").iterdir())  # the owner holds its stores
    before, reads = dict(sec.items), len(sec.argvs)
    with pytest.raises(NotKeyOwner):
        build_config(tmp_path / "second", tmp_path / "s2", None, HostOptions(), HostEnv("darwin", sec, "owner", runtime=object()))
    asked = [a[a.index("-s") + 1] for a in sec.argvs[reads:] if "-s" in a]
    assert sec.items == before and not any(name.startswith("atlas-") and name not in ("atlas-installation", "atlas-restore-journal") for name in asked)
    assert serve.EXIT_NOT_KEY_OWNER == 8 and not (tmp_path / "second").exists()


def test_a_missing_or_badly_signed_manifest_means_no_models_never_an_unsigned_one(tmp_path):
    assert load_manifest(tmp_path, None).entries() == []
    signed_manifest(tmp_path, tmp_path / "pub.key")
    assert len(load_manifest(tmp_path, tmp_path / "pub.key").entries()) == 1
    (tmp_path / "manifest.json").write_bytes((tmp_path / "manifest.json").read_bytes() + b" ")  # altered after signing
    assert load_manifest(tmp_path, tmp_path / "pub.key").entries() == []
    (tmp_path / "pub.key").write_bytes(b"short")
    assert load_manifest(tmp_path, tmp_path / "pub.key").entries() == []


def test_the_host_refuses_off_a_mac_and_when_the_keychain_fails(tmp_path):
    with pytest.raises(HostUnavailable, match="macOS"):
        build_config(tmp_path, tmp_path / "s", "x" * 20, HostOptions(), HostEnv("linux"))
    sec = FakeSecurity()
    sec.fail = True
    with pytest.raises(HostUnavailable, match="Keychain"):
        build_config(tmp_path, tmp_path / "s", "x" * 20, HostOptions(), HostEnv("darwin", sec, "owner"))


def test_a_value_that_is_not_plain_is_encoded_before_it_reaches_the_security_command_parser_and_decoded_on_read():
    """A real macOS run showed `security -i` does not parse single quotes or `$` as a shell does; only letters, digits `.`, `_`, `-` go through as they are."""
    sent: list[str] = []
    stored: dict[str, str] = {}

    def runner(command, input=None, **kwargs):
        if input:
            sent.append(input)
            service = input.split(" -s ")[1].split(" ")[0]
            stored[service] = input.rsplit(" -w ", 1)[1].strip()
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 0, stored["svc"] + "\n", "")

    box = KeychainItems("owner", runner=runner)
    hostile = 'it\'s a $(whoami) "value" with spaces; and `ticks`'
    box.write("svc", hostile)
    assert hostile not in sent[0] and "$(" not in sent[0] and "'" not in sent[0].split(" -w ")[1]  # nothing the parser could misread
    assert box.read("svc") == hostile
    box.write("svc", "a" * 64)  # a hex store key travels unchanged
    assert sent[1].rstrip().endswith(" -w " + "a" * 64) and box.read("svc") == "a" * 64


OTHER = (
    b"From: Eve <eve@example.invalid>\nSubject: SWAPPED-IN-BODY-4417\nMessage-ID: <other@example.invalid>\nDate: Sat, 14 Mar 2026 09:30:00 +0000\n\n"
    b"SWAPPED-IN-BODY-4417 belongs to a different message.\n"
)


def _mixed(attachment_first: bool = False, padding: int = 20_000) -> bytes:
    text = b"Content-Type: text/plain; charset=utf-8\n\nThe total due is 1250.50 euro.\n"
    attach = (
        b'Content-Type: application/pdf\nContent-Disposition: attachment; filename="a.pdf"\nContent-Transfer-Encoding: base64\n\n'
        + (b"QUJD" * 19 + b"\n") * (padding // 77)  # filler, so the sentinel lies well beyond the first chunk of the attachment
        + SENT
        + b"\n"
    )
    parts = [attach, text] if attachment_first else [text, attach]
    body = b"".join(b"--B\n" + part + b"\n" for part in parts) + b"--B--\n"
    return (
        b"From: Alice <alice@example.invalid>\nSubject: With attachment\nMessage-ID: <big@example.invalid>\nDate: Sat, 14 Mar 2026 09:30:00 +0000\nMIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=B\n\n"
        + body
    )


class _Reads:
    """Records every byte the reader gets from the operating system."""

    def __init__(self, monkeypatch):
        self.chunks: list[bytes] = []
        real = os.read

        def read(fd, n):
            data = real(fd, n)
            self.chunks.append(data)
            return data

        monkeypatch.setattr("atlas_core.macos.os.read", read)

    @property
    def everything(self) -> bytes:
        return b"".join(self.chunks)


def _small_attachment_after_short_text() -> bytes:
    """A short text body immediately followed by a SMALL attachment: both lie inside one 4 KiB window, which is where a fixed-size read-ahead would swallow attachment bytes."""
    return (
        b"From: Alice <alice@example.invalid>\nSubject: Short\nMessage-ID: <short@example.invalid>\nDate: Sat, 14 Mar 2026 09:30:00 +0000\nMIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=B\n\n"
        b"--B\nContent-Type: text/plain; charset=utf-8\n\nThe total due is 1250.50 euro.\n--B\n"
        b'Content-Type: application/pdf\nContent-Disposition: attachment; filename="a.pdf"\nContent-Transfer-Encoding: base64\n\n' + SENT + b"\n--B--\n"
    )


def _count_prefix(message: bytes) -> int:
    return len(str(len(message)).encode()) + 1  # the byte-count line before the message


  from atlas_core.backup import BackupError
    from atlas_core.maintenance import BACKUP_PHRASE_ITEM, configure_backup_phrase

    data = tmp_path / "atlas"
    lock = tmp_path / "account-lock"
    security = FakeSecurity()
    env = HostEnv("darwin", security, "owner", runtime=object(), restore_lock=lock)
    config = build_config(data, tmp_path / "socket", None, env=env)
    items = KeychainItems("owner", security)
    try:
        assert config.backups is not None
        assert items.read(BACKUP_PHRASE_ITEM) is None
        folder = tmp_path / "backups"
        with pytest.raises(BackupError) as missing:
            config.backups.make(folder)
        assert missing.value.code == "recovery_phrase_not_set" and not folder.exists()
        phrase = "synthetic testing recovery phrase"
        configure_backup_phrase(data, phrase, items=items, lock=lock)
        configure_backup_phrase(data, phrase, items=items, lock=lock)
        with pytest.raises(BackupError) as rotation:
            configure_backup_phrase(data, "different synthetic recovery phrase", items=items, lock=lock)
        assert rotation.value.code == "phrase_already_configured"
        from atlas_core.tasks import TaskStore

        tasks = TaskStore(data / "tasks.db", config.task_key)
        tasks.close()
        folder.mkdir()
        bundle = config.backups.make(folder)
        assert config.backups.verify(bundle).authenticated
    finally:
        for closer in config.closers:
            closer()


def test_signed_host_pressure_pauses_background_indexing_and_resumes_after_recovery(tmp_path):
    import json

    from test_operations_api import OpsWorld

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents")
        docs = core.indexes["documents"]
        path = "/v1/app/host-pressure"

        def send(level, owner=True):
            body = json.dumps({"pressure": level}).encode()
            client, key = ("client-mac-0001", world.key) if owner else ("phone-device-0001", world.device_key)
            signed = sign_request(key, client, "POST", path, body, world.clock(), version="1.1")
            return core.api.handle(Request("POST", path, signed, body)).status

        assert send("critical", owner=False) == 403
        assert send("malformed") == 400
        assert docs.coverage()["total"] == 0
        assert send("critical") == 200 and core.gateway._host_background_hold is True
        core.tick()
        assert docs.coverage()["paused"] == "memory_pressure" and docs.coverage()["total"] == 0
        assert send("normal") == 200 and core.gateway._host_background_hold is False
        core.tick()
        assert docs.coverage()["paused"] is None and docs.coverage()["total"] > 0
    finally:
        world.close()


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://search.example.invalid/?q={query}",
        "https://user:secret@search.example.invalid/?q={query}",
        "https://search.example.invalid/?q={query}&key=secret",
        "https://search.example.invalid/?q={query}#other",
        "https://search.example.invalid/{query}",
        "https://{query}.example.invalid/",
    ],
)
def test_public_search_host_rejects_bad_endpoint_before_opening_stores(tmp_path, endpoint):
    sec = FakeSecurity()
    with pytest.raises(HostUnavailable, match="endpoint configuration is invalid"):
        build_config(tmp_path / "data", tmp_path / "s", None, HostOptions(public_search_url=endpoint), HostEnv("darwin", sec, "owner"))
    assert not (tmp_path / "data").exists()


def test_public_search_host_has_no_default_and_only_configures_explicit_endpoint(tmp_path):
    sec = FakeSecurity()
    env = HostEnv("darwin", sec, "owner", runtime=object())
    config = build_config(tmp_path / "data", tmp_path / "s", None, HostOptions(), env)
    assert config.egress is None and not config.live_network and config.web_public_pages is not None and config.web_engine is None
    for close in config.closers:
        close()
    options = HostOptions(public_search_url="https://search.example.invalid/?q={query}")
    configured = build_config(tmp_path / "data", tmp_path / "s", None, options, env)
    try:
        assert configured.live_network and configured.web_public_pages is not None and configured.egress is not None and configured.web_engine is None
    finally:
        for close in configured.closers:
            close()


mp_path):
    from atlas_core.macos import KeychainSecrets, connector_installation_scope

    keychain = KeychainItems("owner", FakeSecurity())
    keychain.write("atlas-connector-home", "old unscoped secret")
    first = tmp_path / "first"
    first.mkdir(mode=0o700)
    original_scope = connector_installation_scope(first)
    current = KeychainSecrets(keychain, original_scope)
    assert current.get("connector-home") is None
    current.set("connector-home", "current private secret")
    assert connector_installation_scope(first) == original_scope
    assert KeychainSecrets(keychain, connector_installation_scope(first)).get("connector-home") == "current private secret"

    replacement = tmp_path / "replacement"
    replacement.mkdir(mode=0o700)
    (replacement / "connector-installation").write_bytes((first / "connector-installation").read_bytes())
    (replacement / "connector-installation").chmod(0o600)
    second_scope = connector_installation_scope(replacement)
    assert second_scope != original_scope
    newer = KeychainSecrets(keychain, second_scope)
    assert newer.get("connector-home") is None
    newer.set("connector-home", "new independent secret")
    newer.delete("connector-home")
    assert current.get("connector-home") == "current private secret"
    assert keychain.read("atlas-connector-home") == "old unscoped secret"


def test_invalid_local_connector_scope_fails_closed_without_rewriting_it(tmp_path):
    from atlas_core.host import _connector_secrets

    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    fake = FakeSecurity()
    items = KeychainItems("owner", fake)
    marker = data / "connector-installation"
    outside = tmp_path / "other-installation"
    outside.write_bytes(b"a" * 32)
    marker.symlink_to(outside)
    assert _connector_secrets(data, items) is None
    assert marker.is_symlink() and outside.read_bytes() == b"a" * 32
    marker.unlink()
    marker.write_bytes(b"malformed")
    marker.chmod(0o600)
    assert _connector_secrets(data, items) is None
    assert marker.read_bytes() == b"malformed"


def test_replacement_access_anchor_uses_recovered_installation_without_changing_original_anchor(tmp_path):
    from atlas_core.backup import _replacement_access_bundle
    from atlas_core.keyrestore import REPLACEMENT_ANCHOR_FILE, KeyRestoreError, replacement_anchor_namespace

    keychain = KeychainItems("owner", FakeSecurity())
    original = KeychainAnchor(keychain)
    original.initialize(0, "old genesis")
    original.prepare(1, "old grant", None)
    original.commit(1, "old grant")
    before = keychain.read(KeychainAnchor.SERVICE)

    recovered = _replacement_access_bundle(tmp_path, {}, {"db:designation.db": KEY})
    fresh = recovered["db:designation.db"]
    assert recovered["designation_history"] == KEY and fresh != KEY
    scope = replacement_anchor_namespace(tmp_path, fresh)
    assert scope is not None
    replacement = KeychainAnchor(keychain, scope)
    assert replacement.read() is None
    replacement.initialize(0, "new genesis")
    assert KeychainAnchor(keychain, replacement_anchor_namespace(tmp_path, fresh)).read().head == "new genesis"
    assert keychain.read(KeychainAnchor.SERVICE) == before

    with pytest.raises(KeyRestoreError, match="replacement_anchor_invalid"):
        replacement_anchor_namespace(tmp_path, KEY)
    marker = tmp_path / REPLACEMENT_ANCHOR_FILE
    shadow = tmp_path / "shadow"
    marker.rename(shadow)
    marker.symlink_to(shadow)
    with pytest.raises(KeyRestoreError, match="replacement_anchor_invalid"):
        replacement_anchor_namespace(tmp_path, fresh)
    assert keychain.read(KeychainAnchor.SERVICE) == before


def test_packaged_local_model_cannot_select_a_weaker_or_alternate_worker(monkeypatch, tmp_path):
    from atlas_core import host
    from atlas_core.host import LocalRuntimeUnavailable

    selected = []
    real_engine = host.IsolatedEngine

    def remember(name, **options):
        selected.append((name, options["strict_mlx_candidate"]))
        return real_engine(name, **options)

    monkeypatch.setattr(host, "IsolatedEngine", remember)
    opts = HostOptions(documents=None, mail=None, require_strict_local_model=True)
    host._model_configuration(tmp_path, opts, HostEnv())
    assert selected == [("mlx", True)]
    opts.allow_signed_gguf = True
    with pytest.raises(LocalRuntimeUnavailable, match="cannot select an alternate"):
        host._model_configuration(tmp_path, opts, HostEnv())
    assert selected == [("mlx", True)]


def test_command_line_carries_strict_release_policy_independently_of_updates(monkeypatch):
    import io

    from atlas_core import serve

    seen = []

    def fixture(_args, _code, options):
        seen.append((options.require_strict_local_model, options.update_root))
        return 2

    monkeypatch.setattr(serve, "_open_core", fixture)
    monkeypatch.setattr(serve.sys, "stdin", io.StringIO(""))
    assert serve.main(["--data-dir", "/fixture", "--socket", "/fixture/socket", "--require-strict-local-model"]) == 2
    assert seen == [(True, None)]


def test_strict_release_wont_accept_or_locate_an_older_weaker_signed_bundle(monkeypatch, tmp_path):
    import plistlib

    from atlas_core import host

    contents = tmp_path / "Atlas.app/Contents"
    resources = contents / "Resources"
    (resources / "AtlasApp_AtlasKit.bundle").mkdir(parents=True)
    for executable in (contents / "MacOS/Atlas", resources / "python/bin/python3"):
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b"synthetic executable")
        executable.chmod(0o700)
    metadata = {"CFBundleExecutable": "Atlas", "CFBundlePackageType": "APPL", "AtlasRequiresBundledCore": True}
    plist = contents / "Info.plist"
    plist.write_bytes(plistlib.dumps(metadata))
    monkeypatch.setattr(host, "_signed_mac_update", lambda *_: True)
    monkeypatch.setattr(host, "_update_core_help", lambda *_: True)
    assert host._update_bundle_preflight(tmp_path, boot_core=True)
    assert not host._update_bundle_preflight(tmp_path, boot_core=True, require_strict_local_model=True)
    assert not host._update_bundle_preflight(tmp_path, require_strict_local_model=True)
    plist.write_bytes(plistlib.dumps(metadata | {"AtlasRequiresStrictLocalModel": True}))
    assert host._update_bundle_preflight(tmp_path, boot_core=True, require_strict_local_model=True)
    assert host._update_bundle_preflight(tmp_path, require_strict_local_model=True)
