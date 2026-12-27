"""The owner's backup, verify, drill and restore commands: passphrase on stdin only, keys through the platform seam, one short line of codes, and the same refusals as the library."""

from __future__ import annotations

import io
import json
import os
import threading
import time
from functools import partial
from pathlib import Path

import pytest
from conftest import KEY
from test_models import KEY as MANIFEST_KEY
from test_models import entry_dict
from test_operations_api import NOTE, OpsWorld

from atlas_core import keyrestore
from atlas_core.host import load_manifest
from atlas_core.maintenance import BUNDLE_ITEMS, KEY_ITEMS, import_installed_model, run
from atlas_core.models import MANIFEST_VERSION, ModelStore, canonical

pytestmark = pytest.mark.criterion(15)
PASS = "correct horse battery staple"
ITEM_KEYS = {
    "task-store": KEY + "t",
    "designation-store": KEY + "d",
    "edits-store": KEY + "e",
    "finance-records": KEY + "f",
    "health-records": KEY + "h",
    "documents-index": KEY + "o",
    "mail-index": KEY + "m",
    "model-record": "6b" * 32,
}


def cli(argv, passphrase=PASS):
    out, written = io.StringIO(), {}
    code = run(argv, stdin=io.StringIO(passphrase + "\n"), out=out, read_key=ITEM_KEYS.__getitem__, write_keys=written.update)
    return code, out.getvalue(), written


@pytest.fixture
def made(tmp_path):
    (tmp_path / "a").mkdir()
    world = OpsWorld(tmp_path / "a")
    core = world.build()
    core.start()
    world.client().act("notes.create", NOTE)
    from atlas_core.records import Record
    from atlas_core.recordstore import RecordStore

    for domain, key, fields in (
        ("finance", "f", {"amount": "9.99", "currency": "EUR", "kind": "expense"}),
        ("health", "h", {"measure": "weight", "value": "70", "unit": "kg"}),
    ):
        store = RecordStore(world.tmp / "core" / f"{domain}-records.db", KEY + key, frozenset({domain}))
        store.create(Record(f"{domain}-1", domain, "2026-10-01", "synthetic", fields))
        store.close()
    code, text, _ = cli(["backup", str(world.tmp / "core"), str(tmp_path / "backups")])
    world.close()
    assert code == 0 and text.startswith("backup: ok atlas-backup-")
    return tmp_path, next((tmp_path / "backups").iterdir())


def test_backup_verify_drill_and_restore_through_the_commands(made):
    tmp, folder = made
    assert cli(["verify", str(folder)], passphrase="")[1].startswith("verify: ok") and "authenticated" in cli(["verify", str(folder)])[1]
    data = tmp / "live"
    data.mkdir()
    code, text, _ = cli(["drill", str(folder), str(data)])
    assert (code, text) == (0, "drill: ok\n") and (data / "restore-drill.json").exists()
    code, text, written = cli(["restore", str(folder), str(tmp / "new")])
    assert code == 0 and "grants not restored" in text and (tmp / "new" / "edits.db").exists()
    from atlas_core.recordstore import RecordStore

    for domain, key in (("finance", "f"), ("health", "h")):  # the owner's Finance and Health records are backed up and come back under their own keys
        restored = RecordStore(tmp / "new" / f"{domain}-records.db", KEY + key, frozenset({domain}))
        assert [s.record.record_id for s in restored.in_domain(domain)] == [f"{domain}-1"]
        restored.close()
        assert written[f"db:{domain}-records.db"] == KEY + key
    assert (
        written["db:edits.db"] == KEY + "e" and written["documents_index"] == KEY + "o" and set(KEY_ITEMS) | set(BUNDLE_ITEMS) and len(written) >= 5
    )  # the recovered keys go back through the seam


def test_a_wrong_passphrase_a_damaged_backup_and_a_bad_command_are_refused_with_one_code_and_no_secret(made):
    tmp, folder = made
    code, text, written = cli(["restore", str(folder), str(tmp / "x")], passphrase="not the passphrase at all")
    assert (code, text) == (1, "restore: refused bad_passphrase\n") and written == {} and not (tmp / "x").exists()
    (folder / "tasks.db").write_bytes((folder / "tasks.db").read_bytes()[:-50])
    assert cli(["verify", str(folder)], passphrase="")[1] == "verify: refused size_mismatch\n"
    assert cli([])[0] == 64 and cli(["explode", "x"])[0] == 64
    assert cli(["backup", str(tmp / "nope"), str(tmp / "b")])[1].startswith("backup: refused")
    for secret in (PASS, KEY):
        assert secret not in text


def test_the_commands_take_the_passphrase_only_from_standard_input():
    source = (Path(__file__).resolve().parents[1] / "src" / "atlas_core" / "maintenance.py").read_text()
    assert (
        "sys.argv[1:]" in source and "os.environ" not in source and "getenv" not in source and "readline()" in source
    )  # a verb and paths on the command line; the passphrase from standard input only
    assert json.dumps(ITEM_KEYS)  # the fixture's keys are synthetic


def test_the_legacy_finance_database_is_imported_through_the_command_and_the_original_is_untouched(tmp_path):
    import hashlib
    import sqlite3

    from atlas_core.recordstore import RecordStore, StoredRecords

    legacy = tmp_path / "finance.db"
    conn = sqlite3.connect(str(legacy))
    conn.executescript("CREATE TABLE transactions (id INTEGER PRIMARY KEY, day TEXT, amount_minor INTEGER, kind TEXT, category TEXT, note TEXT);")
    conn.execute("INSERT INTO transactions VALUES (1, '2026-10-15', 41230, 'expense', 'rent', 'October')")
    conn.execute("CREATE TABLE statement_files (sha256 TEXT, name TEXT)")
    conn.execute("INSERT INTO statement_files VALUES ('unstructured', 'Do not expose')")
    conn.execute("CREATE TABLE audit_log (detail TEXT)")
    conn.execute("INSERT INTO audit_log VALUES ('Also do not expose')")
    conn.commit()
    conn.close()
    before = legacy.read_bytes()
    stores = []

    def open_sink(data_dir):
        data_dir.mkdir(parents=True, exist_ok=True)
        store = RecordStore(data_dir / "finance-records.db", KEY + "f", frozenset({"finance"}))
        stores.append(store)
        return StoredRecords(store, "finance"), lambda: None

    out = io.StringIO()
    code = run(
        ["import-finance", str(legacy), str(tmp_path / "core"), hashlib.sha256(before).hexdigest()],
        stdin=io.StringIO("\n"),
        out=out,
        read_key=ITEM_KEYS.__getitem__,
        write_keys=lambda b: None,
        open_sink=open_sink,
    )
    assert code == 0 and legacy.read_bytes() == before
    assert out.getvalue() == (
        "import-finance: ok 1 records; 1 files without statement balances and periods kept only in the original;"
        " 1 other legacy rows kept only in the original\n"
    )
    assert stores[0].get("legacy-tx-1").record.fields["amount"] == "412.30"
    stores[0].close()
    out2 = io.StringIO()
    assert (
        run(
            ["import-finance", str(tmp_path / "missing.db"), str(tmp_path / "core")],
            stdin=io.StringIO("\n"),
            out=out2,
            read_key=ITEM_KEYS.__getitem__,
            write_keys=lambda b: None,
            open_sink=open_sink,
        )
        == 1
    )
    assert out2.getvalue() == "import-finance: refused missing_source\n"


def test_reviewed_finance_import_checks_before_opening_a_destination(tmp_path):
    import hashlib
    import sqlite3

    source = tmp_path / "old.db"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions (id INTEGER PRIMARY KEY, day TEXT, amount_minor INTEGER, kind TEXT, category TEXT, note TEXT)")
        db.execute("INSERT INTO transactions VALUES (1, '2026-12-01', 120, 'expense', 'rent', '')")
    db.close()
    reviewed = hashlib.sha256(source.read_bytes()).hexdigest()
    destination = tmp_path / "new"

    def invoke(digest, sink):
        answer = io.StringIO()
        code = run(
            ["import-finance", str(source), str(destination), digest],
            stdin=io.StringIO("\n"),
            out=answer,
            read_key=ITEM_KEYS.__getitem__,
            write_keys=lambda _: None,
            open_sink=sink,
        )
        return code, answer.getvalue()

    def refuse_open(_):
        pytest.fail("opened the live destination before the source passed its review")

    assert invoke("not-a-digest", refuse_open) == (1, "import-finance: refused invalid_review_digest\n")
    with sqlite3.connect(source) as db:
        db.execute("UPDATE transactions SET note='changed after review'")
    db.close()
    assert invoke(reviewed, refuse_open) == (1, "import-finance: refused original_changed\n")
    assert not destination.exists()
    destination.mkdir()
    (destination / "finance-records.db").hardlink_to(source)
    current = hashlib.sha256(source.read_bytes()).hexdigest()
    assert invoke(current, refuse_open) == (1, "import-finance: refused source_is_destination\n")


class _Items:
    """A Keychain stand-in, by service name. `fail_write_at`: the Nth write raises; `fail_delete`: every delete raises; `lie_on`: a staged
    item whose name ends so reads back wrong after any write. With `path`, the items live in a JSON file and `crash_at` kills the process
    (os._exit) at the Nth write, so no exception handler runs: a real interruption. `add_if_absent` counts as a write when it adds."""

    def __init__(self, existing=None, fail_write_at=None, fail_delete=False, lie_on=None, path=None, crash_at=None, pause_at=None, release=None):
        self.path = path
        self.release = release
        self.store = dict(existing or {}) if path is None or not path.exists() else json.loads(path.read_text())
        self.writes, self.fail_write_at, self.fail_delete, self.lie_on, self.crash_at = 0, fail_write_at, fail_delete, lie_on, crash_at
        self.pause_at = pause_at
        self._save()

    def _load(self):  # file-backed items are shared between processes, like the real Keychain: always read the current state
        if self.path is not None and self.path.exists():
            self.store = json.loads(self.path.read_text())

    def _save(self):
        if self.path is not None:
            temp = self.path.with_suffix(f".{os.getpid()}.tmp")
            temp.write_text(json.dumps(self.store))
            os.replace(temp, self.path)

    def read(self, service):
        self._load()
        lie = self.lie_on and self.writes and service.startswith("atlas-staged-") and service.endswith(self.lie_on)
        return "not-what-was-written" if lie else self.store.get(service)

    def write(self, service, value):
        self.writes += 1
        if self.writes == self.crash_at:
            os._exit(9)
        if self.writes == self.fail_write_at:
            raise OSError("keychain write failed")
        if self.writes == self.pause_at:  # a live restore, mid-transaction: says so, then holds until the test releases it
            self.path.with_suffix(".paused").touch()
            deadline = time.monotonic() + 30
            while not self.release.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
        self._load()
        self.store[service] = value
        self._save()

    def add_if_absent(self, service, value):
        self._load()
        if service not in self.store:
            self.write(service, value)

    def delete(self, service):
        if self.fail_delete:
            raise OSError("keychain delete failed")
        self._load()
        self.store.pop(service, None)
        self._save()

    def live(self):
        return {k: v for k, v in self.store.items() if not k.startswith("atlas-staged-") and k != "atlas-restore-journal"}


def test_finance_sink_opens_only_enrolled_existing_encrypted_store(tmp_path):
    from atlas_core.maintenance import open_owner_finance_sink
    from atlas_core.migration import MigrationError
    from atlas_core.recordstore import RecordStore

    active, other, lock = tmp_path / "active", tmp_path / "other", tmp_path / "account.lock"
    active.mkdir()
    key = ITEM_KEYS["finance-records"]
    items = _Items({keyrestore.OWNER_ITEM: str(active.resolve()), "finance-records": key})
    for candidate, reason in ((other, "not_owner"), (active, "finance_store_unavailable")):
        with pytest.raises(MigrationError, match=reason):
            open_owner_finance_sink(candidate, items, lock)
    target = active / "finance-records.db"
    assert not other.exists() and not target.exists() and items.writes == 0
    RecordStore(target, key, frozenset({"finance"})).close()
    interrupted = _Items(items.store | {keyrestore.JOURNAL_ITEM: "pending restore"})
    with pytest.raises(MigrationError, match="restore_in_progress"):
        open_owner_finance_sink(active, interrupted, lock)
    wrong = _Items(items.store | {"finance-records": "wrong synthetic key"})
    with pytest.raises(MigrationError, match="finance_store_unavailable"):
        open_owner_finance_sink(active, wrong, lock)
    sink, close = open_owner_finance_sink(active, items, lock)
    try:
        assert sink.records == {} and items.writes == 0
        with pytest.raises(keyrestore.KeyRestoreError, match="busy"), keyrestore.guard(lock, wait=0):
            pytest.fail("the finance sink released the account lock before its transaction")
    finally:
        close()
    with keyrestore.guard(lock, wait=0):
        assert interrupted.writes == wrong.writes == 0


@pytest.fixture
def signed_model_installation(tmp_path):
    data = tmp_path / "core"
    models = data / "models"
    folder = models / "primary-1"
    folder.mkdir(parents=True)
    weights = folder / "w.safetensors"
    weights.write_bytes(b"weights")
    document = canonical({"manifest_version": MANIFEST_VERSION, "entries": [entry_dict(files={weights.name: b"weights"})]})
    (models / "manifest.json").write_bytes(document)
    (models / "manifest.sig").write_bytes(MANIFEST_KEY.sign(document))
    public_key = tmp_path / "manifest.pub"
    public_key.write_bytes(MANIFEST_KEY.public_key().public_bytes_raw())
    items = _Items({keyrestore.OWNER_ITEM: str(data.resolve()), "atlas-model-record": ITEM_KEYS["model-record"]})
    return data, weights, public_key, items


def model_import_cli(data, public_key, items):
    source, output = io.StringIO("unused"), io.StringIO()
    code = run(
        ["import-model", str(data), "primary-1", str(public_key)],
        stdin=source,
        out=output,
        read_key=ITEM_KEYS.__getitem__,
        write_keys=lambda bundle: pytest.fail("model import must use the existing key"),
        model_import=partial(import_installed_model, items=items, lock=data.parent / "keys.lock"),
    )
    assert source.tell() == 0
    return code, output.getvalue()


def test_offline_import_registers_a_model_the_production_host_can_load(signed_model_installation):
    data, weights, public_key, items = signed_model_installation
    assert model_import_cli(data, public_key, items) == (0, "import-model: ok\n")
    manifest = load_manifest(data / "models", public_key)
    reopened = ModelStore(data / "models", manifest, bytes.fromhex(ITEM_KEYS["model-record"]))
    assert reopened.is_imported("primary-1")
    verified = reopened.verify_for_load("primary-1")
    assert verified.root == weights.parent and reopened.full_hashes == 0
    assert weights.read_bytes() == b"weights" and weights.stat().st_mode & 0o222 == 0
    assert items.writes == 0


@pytest.mark.parametrize("reason", ["bad_signature", "digest_mismatch", "not_owner", "model_key_unavailable", "target_in_use"])
def test_offline_import_refuses_invalid_or_busy_installations(signed_model_installation, reason):
    data, weights, public_key, items = signed_model_installation
    if reason == "bad_signature":
        (data / "models/manifest.sig").write_bytes(bytes(64))
    elif reason == "digest_mismatch":
        weights.write_bytes(b"updated")
    elif reason == "not_owner":
        items.store[keyrestore.OWNER_ITEM] = str(data.parent / "another")
    elif reason == "model_key_unavailable":
        del items.store["atlas-model-record"]

    reservation = keyrestore.reserve(data) if reason == "target_in_use" else None
    try:
        assert model_import_cli(data, public_key, items) == (1, f"import-model: refused {reason}\n")
    finally:
        if reservation is not None:
            os.close(reservation)
    assert not (data / "models/primary-1.import.json").exists()
    assert weights.stat().st_mode & 0o222
    assert items.writes == 0


GONE = "/nonexistent/atlas-old-installation"  # the previous installation's folder, no longer on disk: replacing its keys orphans nothing
OLD = {"atlas-task-store": "old-task-key", "atlas-documents-index": "old-docs-key", "atlas-unrelated": "kept", "atlas-installation": GONE}
NEW = {"atlas-task-store": "new-task-key", "atlas-edits-store": "new-edits-key", "atlas-documents-index": "new-docs-key"}
BUNDLE = {"db:tasks.db": "new-task-key", "db:edits.db": "new-edits-key", "documents_index": "new-docs-key"}


def _after(target):
    return {**OLD, **NEW, "atlas-installation": str(target.resolve())}


def test_recovered_keys_are_installed_as_one_unit_and_leave_nothing_staged(tmp_path):
    from atlas_core.maintenance import provision_staged

    items = _Items(OLD)
    provision_staged(items, BUNDLE, tmp_path / "restored")
    assert items.store == _after(tmp_path / "restored")  # no staged item, no journal, and the restored folder now owns the keys


@pytest.mark.parametrize("failure", [{"fail_write_at": 3}, {"lie_on": "edits-store"}, {"fail_write_at": 3, "fail_delete": True}, {"fail_write_at": 5}])
def test_a_failure_before_the_commit_point_never_touches_a_live_key_even_when_clean_up_fails(tmp_path, failure):
    """UC-040: staging writes only inactive items of this transaction, so a staging failure (or a failed read-back, or a clean-up whose
    deletes fail too) leaves every live key exactly as it was; leftover inactive items and the journal are removed by the next recovery."""
    from atlas_core import keyrestore
    from atlas_core.maintenance import provision_staged

    items = _Items(OLD, **failure)
    with pytest.raises(Exception):  # noqa: B017 - an OSError or the read-back error, by case
        provision_staged(items, BUNDLE, tmp_path / "restored")
    assert items.live() == OLD
    items.fail_delete = False
    keyrestore.recover(items)
    assert items.store == OLD


_CRASHING_RUN = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from test_maintenance import _Items, BUNDLE
from atlas_core.maintenance import provision_staged
items = _Items(path=Path(sys.argv[1]), crash_at=int(sys.argv[2]))
provision_staged(items, BUNDLE, Path(sys.argv[4]), Path(sys.argv[5]))
"""


# writes: 1 journal added, 2-4 staged keys, 5 journal `committing` (the commit point), then per key a live write and a journal update
# (6-7, 8-9, 10-11), 12 the owner record; the journal is then deleted.
@pytest.mark.parametrize(
    ("crash_at", "outcome"),
    [(1, "none"), (3, "discarded"), (5, "discarded"), (6, "completed"), (7, "completed"), (9, "completed"), (12, "completed")],
)
def test_a_process_killed_at_any_key_write_is_finished_or_undone_by_the_next_recovery(tmp_path, crash_at, outcome):
    """UC-040: the process is killed (os._exit, no handler runs) at every kind of step: adding the journal, staging, writing the commit
    point, promoting a key, recording a promotion and moving ownership. The next start's recovery leaves one consistent set: the old keys
    and owner if the commit point was not written, the complete new set and the new owner if it was."""
    import subprocess
    import sys

    from atlas_core import keyrestore

    store, target = tmp_path / "keychain.json", tmp_path / "restored"
    _Items(OLD, path=store)
    lock = tmp_path / "account.lock"
    run = [sys.executable, "-c", _CRASHING_RUN, str(store), str(crash_at), str(Path(__file__).parent), str(target), str(lock)]
    done = subprocess.run(run, check=False, capture_output=True)
    assert done.returncode == 9, done.stderr
    items = _Items(path=store)
    with keyrestore.guard(lock):
        assert keyrestore.recover(items) == outcome
    assert items.store == (OLD if outcome != "completed" else _after(target))


def test_a_staged_key_that_is_missing_and_never_promoted_is_an_error_not_a_finished_restore(tmp_path):
    """UC-040: recovery tells a verified promotion (recorded in the journal) from a missing staged item, and never takes the second for the
    first: it refuses, leaving that live key untouched and the journal in place for diagnosis."""
    from atlas_core import keyrestore
    from atlas_core.maintenance import provision_staged

    items = _Items(OLD, fail_write_at=6)  # stop at the first promotion, past the commit point
    with pytest.raises(keyrestore.KeyCommitIncomplete):
        provision_staged(items, BUNDLE, tmp_path / "restored")
    staged = [k for k in items.store if k.startswith("atlas-staged-")]
    items.fail_write_at, items.store = None, {k: v for k, v in items.store.items() if k != staged[0]}
    with pytest.raises(keyrestore.KeyRestoreError, match="staged_missing"):
        keyrestore.recover(items)
    assert "atlas-restore-journal" in items.store and items.live()["atlas-installation"] == GONE


def test_restores_are_serialized_account_wide(tmp_path):
    """UC-040: a restore first finishes or undoes an earlier interrupted one (whichever folder it targeted), and one whose journal another
    restore added first is refused before it writes any key."""
    from atlas_core import keyrestore
    from atlas_core.maintenance import provision_staged

    items = _Items(OLD, fail_write_at=3, fail_delete=True)
    with pytest.raises(OSError):
        provision_staged(items, BUNDLE, tmp_path / "first")
    items.fail_write_at, items.fail_delete = None, False
    provision_staged(items, BUNDLE, tmp_path / "second")  # the first restore's staging is undone, then this one completes
    assert items.store == _after(tmp_path / "second")

    class Racing(_Items):
        def add_if_absent(self, service, value):
            if service == "atlas-restore-journal":
                self.store[service] = '{"tx": "abcdefabcdefabcd", "state": "staging", "services": ["atlas-task-store"], "target": "/elsewhere", "promoted": []}'
            super().add_if_absent(service, value)

    racing = Racing(OLD)
    with pytest.raises(keyrestore.KeyRestoreError, match="restore_in_progress"):
        provision_staged(racing, BUNDLE, tmp_path / "third")
    assert racing.live() == OLD


@pytest.mark.parametrize("owner", [None, "existing"])
def test_a_restore_never_replaces_keys_another_installation_still_needs(tmp_path, owner):
    """UC-040: the live keys are account-wide, so a restore into a different folder is refused while the owning folder still holds files,
    and when live keys exist with no recorded owner (they may protect a working folder). No key is written either way."""
    from atlas_core import keyrestore
    from atlas_core.maintenance import provision_staged

    working = tmp_path / "working"
    working.mkdir()
    (working / "tasks.db").write_bytes(b"encrypted under old-task-key")
    keys = {k: v for k, v in OLD.items() if k != "atlas-installation"}
    items = _Items(keys if owner is None else {**keys, "atlas-installation": str(working.resolve())})
    before = dict(items.store)
    with pytest.raises(keyrestore.KeyRestoreError, match="owner_unknown" if owner is None else "another_installation"):
        provision_staged(items, BUNDLE, tmp_path / "restored")
    assert items.store == before and items.writes == 0


_LIVE_RESTORE = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from test_maintenance import _Items, BUNDLE
from atlas_core.maintenance import provision_staged
items = _Items(path=Path(sys.argv[1]), pause_at=int(sys.argv[2]), release=Path(sys.argv[6]))
provision_staged(items, BUNDLE, Path(sys.argv[4]), Path(sys.argv[5]))
"""


@pytest.mark.parametrize("pause_at", [3, 7])  # mid-staging, and mid-commit after the commit point
def test_a_start_during_a_live_restore_waits_for_it_and_never_recovers_its_transaction(tmp_path, pause_at):
    """UC-040: a restore in another process is still running (paused while staging, or while promoting). A Core starting meanwhile waits on the
    account-wide lock instead of taking the live journal for an interrupted one: it neither undoes the staging nor races the commit, and
    afterwards reads the complete new set as the restored folder's owner."""
    import subprocess
    import sys

    from atlas_core import keyrestore

    store, target, lock = tmp_path / "keychain.json", tmp_path / "restored", tmp_path / "account.lock"
    target.mkdir()
    _Items(OLD, path=store)
    release = store.with_suffix(".release")
    run = [sys.executable, "-c", _LIVE_RESTORE, str(store), str(pause_at), str(Path(__file__).parent), str(target), str(lock), str(release)]
    restore = subprocess.Popen(run, stderr=subprocess.PIPE)
    marker = store.with_suffix(".paused")
    deadline = time.monotonic() + 30
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert marker.exists(), "the restore reached its pause"
    items = _Items(path=store)
    outcome: dict = {}

    def start_core() -> None:  # the Core's start, which must wait for the restore's account lock
        try:
            outcome["keys"] = keyrestore.open_keys(items, target, lock, lambda: {k: items.read(k) for k in NEW})
        except BaseException as error:  # reported to the test thread below
            outcome["error"] = error

    starting = threading.Thread(target=start_core, daemon=True)
    starting.start()
    starting.join(0.5)
    assert starting.is_alive(), "the start must not finish while the live restore still holds the lock"
    release.touch()  # the restore may now finish its transaction
    starting.join(30)
    assert not starting.is_alive() and "error" not in outcome, outcome.get("error")
    assert restore.wait(timeout=30) == 0, restore.stderr.read() if restore.stderr else ""
    assert outcome["keys"] == NEW  # it waited for the live restore, then read the new set
    assert items.store == _after(target)


def test_a_start_of_a_folder_that_does_not_own_the_keys_is_refused_before_any_key_is_read(tmp_path):
    """UC-040: the live keys belong to a folder that still holds files, so another folder's start is refused (`not_owner`) without reading a
    key; a new, empty folder takes over only from an owner that no longer holds files; and the owner itself starts normally."""
    from atlas_core import keyrestore

    owner, other, lock = tmp_path / "owner", tmp_path / "other", tmp_path / "account.lock"
    owner.mkdir()
    (owner / "tasks.db").write_bytes(b"under old-task-key")
    items = _Items({k: v for k, v in OLD.items() if k != "atlas-installation"})  # an installation from before ownership was recorded
    keyrestore.open_keys(items, owner, lock, lambda: None)  # its start records it as the owner
    reads = []
    with pytest.raises(keyrestore.KeyRestoreError, match="not_owner"):
        keyrestore.open_keys(items, other, lock, lambda: reads.append("read"))
    assert reads == [] and items.store["atlas-installation"] == str(owner.resolve())
    other.mkdir()
    (other / "core.lock").touch()  # a starting Core's own folder lock is not data
    (owner / "tasks.db").unlink()
    keyrestore.open_keys(items, other, lock, lambda: reads.append("read"))
    assert reads == ["read"] and items.store["atlas-installation"] == str(other.resolve())


def test_selected_backup_verifies_offline_without_touching_live_keys_or_files(tmp_path):
    from kit.db import connect

    from atlas_core.backup import create_backup

    live = tmp_path / "synthetic"
    live.mkdir()
    key = ITEM_KEYS["task-store"]
    conn = connect(live / "tasks.db", key)
    try:
        conn.execute("CREATE TABLE example (name TEXT NOT NULL)")
        conn.execute("INSERT INTO example VALUES ('private synthetic row')")
        conn.commit()
    finally:
        conn.close()
    folder = create_backup(live, tmp_path / "backups", db_keys={"tasks.db": key}, keys={}, passphrase=PASS)
    recorded = {p.name: p.read_bytes() for p in folder.iterdir()}
    assert cli(["verify", str(folder)], passphrase="") == (0, "verify: ok\n", {})
    assert cli(["verify", str(folder)]) == (0, "verify: ok authenticated\n", {})
    assert cli(["verify", str(folder)], passphrase="another synthetic phrase") == (1, "verify: refused bad_passphrase\n", {})
    assert recorded == {p.name: p.read_bytes() for p in folder.iterdir()}


def test_selected_backup_refuses_linked_or_unbounded_manifest(tmp_path):
    from atlas_core.backup import MAX_MANIFEST_BYTES, verify_backup

    folder = tmp_path / "selected"
    folder.mkdir()
    path = folder / "manifest.json"
    target = tmp_path / "owner-file"
    target.write_text("synthetic untouched")
    path.symlink_to(target)
    assert verify_backup(folder).problems == ("bad_manifest",)
    path.unlink()
    path.write_bytes(b" " * (MAX_MANIFEST_BYTES + 1))
    assert verify_backup(folder).problems == ("bad_manifest",)
    assert target.read_text() == "synthetic untouched"


def test_rehearsal_restores_encrypted_data_into_disposable_storage_only(tmp_path, monkeypatch):
    from kit.db import connect

    from atlas_core.backup import create_backup

    live, temp = tmp_path / "live", tmp_path / "scratch"
    live.mkdir()
    temp.mkdir()
    monkeypatch.setenv("TMPDIR", str(temp))
    conn = connect(live / "tasks.db", KEY)
    conn.execute("CREATE TABLE example (name TEXT NOT NULL)")
    conn.execute("INSERT INTO example VALUES ('private synthetic row')")
    conn.commit()
    conn.close()
    folder = create_backup(live, tmp_path / "backups", db_keys={"tasks.db": KEY}, keys={}, passphrase=PASS)
    recorded = {p: p.read_bytes() for root in (folder, live) for p in root.iterdir()}
    checked = []
    from atlas_core import backup, maintenance

    manifests = []
    read_manifest = backup._load_manifest

    def record_manifest_read(source):
        manifests.append(source)
        return read_manifest(source)

    monkeypatch.setattr(backup, "_load_manifest", record_manifest_read)
    real_restore = maintenance.restore_backup

    def observe_copy(source, phrase, target, *, provision_keys):
        result = real_restore(source, phrase, target, provision_keys=provision_keys)
        conn = connect(target / "tasks.db", KEY)
        try:
            checked.extend(conn.execute("SELECT name FROM example").fetchone())
        finally:
            conn.close()
        return result

    monkeypatch.setattr(maintenance, "restore_backup", observe_copy)
    assert cli(["rehearse", str(folder)]) == (0, "rehearse: ok\n", {})
    assert checked == ["private synthetic row"] and manifests == [folder]
    assert cli(["rehearse", str(folder)], passphrase="")[1] == "rehearse: refused recovery_phrase_required\n"
    assert cli(["rehearse", str(folder)], passphrase=PASS + " incorrect")[1] == "rehearse: refused bad_passphrase\n"
    assert cli(["rehearse", str(folder), str(live)])[0] == 64
    assert {p: p.read_bytes() for root in (folder, live) for p in root.iterdir()} == recorded
    assert not list(temp.iterdir())


def _journal_fixture(tmp_path, **override):
    return {
        "tx": "abcdefabcdefabcd",
        "state": "committing",
        "services": ["atlas-task-store", "atlas-edits-store"],
        "target": str(tmp_path.resolve()),
        "promoted": [],
    } | override


@pytest.mark.parametrize(
    "override",
    [
        {"tx": "pending"},
        {"state": "completed"},
        {"target": "relative/atlas"},
        {"target": "/tmp/path/../elsewhere"},
        {"target": "/tmp/invalid-\ud800"},
        {"services": ["atlas-unknown"]},
        {"services": ["atlas-task-store", "atlas-task-store"]},
        {"services": []},
        {"promoted": ["atlas-edits-store"]},
        {"promoted": ["atlas-task-store", "atlas-edits-store", "atlas-model-record"]},
        {"state": "staging", "promoted": ["atlas-task-store"]},
    ],
)
def test_bad_restore_journal_is_preserved_and_no_live_or_staged_item_is_touched(tmp_path, override):
    state = {
        **OLD,
        keyrestore.JOURNAL_ITEM: json.dumps(_journal_fixture(tmp_path, **override)),
        "atlas-staged-abcdefabcdefabcd-task-store": "staged fixture value",
    }
    items = _Items(state.copy())
    with pytest.raises(keyrestore.KeyRestoreError, match="journal_unreadable"):
        keyrestore.recover(items)
    assert items.store == state and items.writes == 0


def test_duplicate_journal_identity_is_not_silently_resolved(tmp_path):
    raw = json.dumps(_journal_fixture(tmp_path))[:-1] + ', "state": "staging"}'
    items = _Items({**OLD, keyrestore.JOURNAL_ITEM: raw})
    with pytest.raises(keyrestore.KeyRestoreError, match="journal_unreadable"):
        keyrestore.recover(items)
    assert items.store == {**OLD, keyrestore.JOURNAL_ITEM: raw}


def test_only_the_backup_key_set_can_be_staged(tmp_path):
    items = _Items(OLD.copy())
    with pytest.raises(keyrestore.KeyRestoreError, match="unsafe_restore_scope"):
        keyrestore.provision(items, {"atlas-unrelated": "not a backup key"}, tmp_path, tmp_path / "lock")
    assert items.store == OLD and items.writes == 0


@pytest.mark.parametrize("kind", ["symlink", "fifo", "shared", "hard_link"])
def test_account_lock_requires_private_owned_regular_file(tmp_path, kind):
    canary = tmp_path / "unrelated"
    canary.write_text("unchanged", encoding="utf-8")
    canary.chmod(0o600)
    lock = tmp_path / "account.lock"
    if kind == "symlink":
        lock.symlink_to(canary)
    elif kind == "fifo":
        os.mkfifo(lock, 0o600)
    elif kind == "shared":
        lock.write_text("", encoding="utf-8")
        lock.chmod(0o664)
    else:
        os.link(canary, lock)
    with pytest.raises(keyrestore.KeyRestoreError, match="unsafe_lock"), keyrestore.guard(lock, wait=0):
        pytest.fail("the unsafe account lock was acquired")
    assert canary.read_text(encoding="utf-8") == "unchanged"


@pytest.mark.parametrize("change", ["different staged value", "different promoted value", "missing promoted value"])
def test_restore_never_advances_if_the_recovery_key_no_longer_matches(tmp_path, change):
    from atlas_core.maintenance import provision_staged

    lock = tmp_path / "lock"
    staged = change == "different staged value"
    items = _Items(OLD.copy(), fail_write_at=6 if staged else 8)
    with pytest.raises(keyrestore.KeyCommitIncomplete):
        provision_staged(items, BUNDLE, tmp_path / "restored", lock)
    journal = json.loads(items.store[keyrestore.JOURNAL_ITEM])
    assert len(journal["key_proof"]) == len(BUNDLE) and "new-task-key" not in items.store[keyrestore.JOURNAL_ITEM]
    if staged:
        address = f"atlas-staged-{journal['tx']}-edits-store"  # not the first key
        items.store[address] = "changed staged fixture"
    elif change == "missing promoted value":
        del items.store["atlas-task-store"]
    else:
        items.store["atlas-task-store"] = "changed live fixture"
    before, writes = items.store.copy(), items.writes
    items.fail_write_at = None
    with keyrestore.guard(lock), pytest.raises(keyrestore.KeyRestoreError, match=r"key_proof_mismatch|promoted_missing"):
        keyrestore.recover(items)
    assert items.store == before and items.writes == writes
    assert items.store[keyrestore.OWNER_ITEM] == GONE


def test_a_valid_legacy_journal_without_fingerprints_can_still_finish(tmp_path):
    record = _journal_fixture(tmp_path, promoted=["atlas-task-store"])
    tx = record["tx"]
    items = _Items(
        {
            **OLD,
            keyrestore.JOURNAL_ITEM: json.dumps(record),
            "atlas-task-store": "new-task-key",
            f"atlas-staged-{tx}-edits-store": "new-edits-key",
        }
    )
    assert keyrestore.recover(items) == "completed"
    assert items.store["atlas-task-store"] == "new-task-key"
    assert items.store["atlas-edits-store"] == "new-edits-key"
    assert items.store[keyrestore.OWNER_ITEM] == str(tmp_path.resolve())


def test_recovery_refuses_a_replacement_folder_and_keeps_the_verified_restore(tmp_path):
    from atlas_core.maintenance import provision_staged

    target, saved = tmp_path / "restored", tmp_path / "original-restored"
    lock = tmp_path / "account.lock"
    reservation = keyrestore.reserve(target)
    try:
        items = _Items(OLD.copy(), fail_write_at=6)
        with keyrestore.bind_reserved_target(target, reservation), pytest.raises(keyrestore.KeyCommitIncomplete):
            provision_staged(items, BUNDLE, target, lock, require_reservation=True)
    finally:
        os.close(reservation)
    target.rename(saved)
    other = keyrestore.reserve(target)
    try:
        items.fail_write_at = None
        before = items.store.copy()
        with keyrestore.guard(lock), pytest.raises(keyrestore.KeyRestoreError, match="restore_target_changed"):
            keyrestore.recover(items)
        assert items.store == before
    finally:
        os.close(other)
    target.rename(tmp_path / "unrelated")
    saved.rename(target)
    with keyrestore.guard(lock):
        assert keyrestore.recover(items) == "completed"
    assert items.store == _after(target)


def test_required_key_provision_checks_the_already_held_reservation(tmp_path):
    from atlas_core.maintenance import provision_staged

    target, other = tmp_path / "restored", tmp_path / "other"
    lock = tmp_path / "account.lock"
    items = _Items(OLD.copy())
    other_reservation = keyrestore.reserve(other)
    restored_reservation = keyrestore.reserve(target)
    try:
        with pytest.raises(keyrestore.KeyRestoreError, match="restore_target_changed"):
            provision_staged(items, BUNDLE, target, lock, require_reservation=True)
        with pytest.raises(keyrestore.KeyRestoreError, match="restore_target_changed"), keyrestore.bind_reserved_target(target, other_reservation):
            pytest.fail("another folder's lock cannot authorize this restore")
        assert items.store == OLD
        with keyrestore.bind_reserved_target(target, restored_reservation):
            provision_staged(items, BUNDLE, target, lock, require_reservation=True)
    finally:
        os.close(other_reservation)
        os.close(restored_reservation)
    assert items.store == _after(target)


def test_a_finance_import_snapshots_the_existing_store_before_it_commits(tmp_path):
    # UC-L18: the destination store is copied to a verified pre-migration snapshot before the commit writes to it.
    import hashlib
    import sqlite3

    from atlas_core.recordstore import RecordStore, StoredRecords

    legacy = tmp_path / "finance.db"
    conn = sqlite3.connect(str(legacy))
    conn.executescript("CREATE TABLE transactions (id INTEGER PRIMARY KEY, day TEXT, amount_minor INTEGER, kind TEXT, category TEXT, note TEXT);")
    conn.execute("INSERT INTO transactions VALUES (1, '2026-10-15', 41230, 'expense', 'rent', 'October')")
    conn.commit()
    conn.close()
    before = legacy.read_bytes()
    core = tmp_path / "core"
    core.mkdir()
    existing = core / "finance-records.db"
    seeded = RecordStore(existing, KEY + "f", frozenset({"finance"}))
    seeded.close()
    existing_bytes = existing.read_bytes()
    from kit.db import connect as _connect

    seeded_check = _connect(existing, KEY + "f")
    seeded_records = seeded_check.execute("SELECT count(*) FROM records").fetchone()[0]
    seeded_check.close()

    def open_sink(data_dir):
        store = RecordStore(data_dir / "finance-records.db", KEY + "f", frozenset({"finance"}))
        return StoredRecords(store, "finance"), store.close

    out = io.StringIO()
    code = run(
        ["import-finance", str(legacy), str(core), hashlib.sha256(before).hexdigest()],
        stdin=io.StringIO("\n"),
        out=out,
        read_key=ITEM_KEYS.__getitem__,
        write_keys=lambda b: None,
        open_sink=open_sink,
    )
    snapshots = sorted(core.glob("finance-records.pre-migration-*.db"))
    assert code == 0 and len(snapshots) == 1
    assert snapshots[0].read_bytes() != existing_bytes  # online backup re-encrypts pages; the content, not the bytes, must match
    from kit.db import connect

    copy = connect(snapshots[0], KEY + "f")
    try:
        assert copy.execute("SELECT count(*) FROM records").fetchone()[0] == seeded_records  # the store as it was before the import wrote
    finally:
        copy.close()
    assert snapshots[0].stat().st_mode & 0o777 == 0o600
    assert legacy.read_bytes() == before


def test_a_snapshot_never_removes_a_file_it_did_not_create(tmp_path, monkeypatch):
    # Audit finding 25 (21 Dec): a snapshot name already in use must make the copy fail, and the existing file must survive.
    import datetime as real_datetime

    from atlas_core import maintenance
    from atlas_core.maintenance import MigrationError

    destination = tmp_path / "finance-records.db"
    destination.write_bytes(b"current store")
    fixed = real_datetime.datetime(2026, 12, 21, 9, 0, 0, 123456, tzinfo=real_datetime.UTC)

    class FixedClock(real_datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(maintenance, "datetime", FixedClock)
    taken = tmp_path / "finance-records.pre-migration-20261221T090000123456Z.db"
    taken.write_bytes(b"someone else's file")
    with pytest.raises(MigrationError) as refused:
        maintenance._snapshot_before_migration(destination)
    assert refused.value.args == ("backup_failed",)
    assert taken.read_bytes() == b"someone else's file"


def test_every_command_the_dispatcher_accepts_is_listed_in_the_usage_text():
    """The module usage text is the owner's command reference: a command handled by `run` must be documented there."""
    import re

    from atlas_core import maintenance

    usage = maintenance.__doc__ or ""
    listed = set(re.findall(r"^\s{4}([a-z][a-z0-9-]+)", usage, re.M))
    dispatched = set(maintenance.PACK_CHECK_COMMANDS) | set(maintenance._VAULT_ARGS) | set(maintenance._VAULT_ORIGINAL_RECOVERY)
    dispatched |= set(maintenance._CATALOGUE_SET_COMMANDS) | set(maintenance._FINANCE_PREVIEWS) | set(maintenance._ORIGINAL_RECOVERY_COMMANDS)
    dispatched |= {
        "backup",
        "verify",
        "rehearse",
        "drill",
        "restore",
        "restore-replacement",
        "import-finance",
        "inspect-legacy-migration",
        "install-model-pack",
        "replace-model-pack",
        "switch-model-generation",
        "import-model",
        "configure-backup-phrase",
    }
    missing = sorted(dispatched - listed)
    assert missing == [], f"not in the usage text: {missing}"


def test_the_drill_command_records_a_passed_drill_that_the_finance_and_health_gate_reads(made):
    from datetime import datetime, timedelta

    from atlas_core.backup import DRILL_FILE, drill_passed, drill_proof, manifest_digest

    tmp, folder = made
    data = tmp / "live"
    data.mkdir()
    assert not drill_passed(data)  # no drill yet: the gate stays closed
    code, text, _ = cli(["drill", str(folder), str(data)])
    assert (code, text) == (0, "drill: ok\n")
    marker = json.loads((data / DRILL_FILE).read_text())
    assert marker["manifest_sha256"] == manifest_digest(folder)  # the drill is bound to this backup
    now = datetime.fromisoformat(marker["at"])
    digest, at = drill_proof(data, lambda: now + timedelta(days=1))
    assert digest == marker["manifest_sha256"] and at == now
    assert drill_passed(data, lambda: now + timedelta(days=89))  # the 90-day window is open
    assert not drill_passed(data, lambda: now + timedelta(days=91))  # and closes again after it


def test_a_refused_drill_records_nothing_and_leaves_the_gate_closed(made):
    from atlas_core.backup import DRILL_FILE, drill_passed

    tmp, folder = made
    data = tmp / "live"
    data.mkdir()
    code, text, _ = cli(["drill", str(folder), str(data)], passphrase="a wrong recovery phrase")
    assert code != 0 and text.startswith("drill: refused ") and not (data / DRILL_FILE).exists()
    assert not drill_passed(data)
