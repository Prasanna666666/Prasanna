"""Owner recovery preparation: signed status adapter and an actual disposable backup rehearsal."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import atlas_recovery_prepare as prepare
import atlas_recovery_web as web
import pytest
from conftest import KEY
from kit.db import connect

from atlas_core.backup import manifest_digest
from atlas_core.backup_schedule import BackupSchedule, KeyedBackups

PHRASE = "synthetic recovery phrase for tests"


@pytest.fixture
def scenario(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    conn = connect(data / "tasks.db", KEY + "t")
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.execute("INSERT INTO t VALUES ('synthetic record')")
    conn.commit()
    conn.close()
    dest = tmp_path / "backup"
    dest.mkdir()

    def clock():
        return datetime(2026, 12, 25, 16, 0, tzinfo=UTC)

    engine = KeyedBackups(data, {"tasks.db": KEY + "t"}, {"model_record": "6b" * 32}, lambda: PHRASE, clock)
    schedule = BackupSchedule(data, engine, clock)
    schedule.configure({"destination": str(dest)})
    assert schedule.backup_now()["last_outcome"] == "backed_up"
    folder = next(dest.glob("atlas-backup-*"))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    return data, folder, scratch, schedule


def _fingerprints(folder):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.iterdir() if path.is_file()}


def test_replacement_preparation_reports_the_authenticated_exact_manifest_and_reconciled_rows(scenario):
    data, folder, scratch, _ = scenario
    before = _fingerprints(folder)
    live_before = _fingerprints(data)
    result = prepare.prepare(folder, PHRASE, scratch_parent=scratch)
    assert result.ok and result.manifest_sha256 == manifest_digest(folder)
    assert ("tasks.db", "t", 1) in result.rows
    assert any(name == "tasks.db" and size > 0 for name, size in result.files)
    report = prepare.display(result)
    assert result.manifest_sha256 in report
    assert "tasks.db / t: 1" in report and "No keys were installed" in report
    assert "real replacement hardware" in report.lower()
    assert PHRASE not in report and KEY not in report and "synthetic record" not in report
    assert not list(scratch.iterdir())
    assert _fingerprints(folder) == before and _fingerprints(data) == live_before


def test_wrong_phrase_and_damaged_backup_never_claim_counts_or_fingerprint(scenario):
    data, folder, scratch, _ = scenario
    live_before = _fingerprints(data)
    wrong = prepare.prepare(folder, "incorrect synthetic phrase", scratch_parent=scratch)
    assert not wrong.ok and not wrong.manifest_sha256 and not wrong.rows and not wrong.files
    assert not list(scratch.iterdir())
    path = folder / "tasks.db"
    path.write_bytes(path.read_bytes() + b"damage")
    damaged = prepare.prepare(folder, PHRASE, scratch_parent=scratch)
    assert not damaged.ok and not damaged.manifest_sha256 and not damaged.rows
    report = prepare.display(damaged)
    assert "unavailable" in report and PHRASE not in report
    assert not list(scratch.iterdir()) and _fingerprints(data) == live_before


def test_manifest_changed_between_review_and_rehearsal_is_not_reported(scenario, monkeypatch):
    _, folder, scratch, _ = scenario
    digest = manifest_digest(folder)
    values = iter([digest, "0" * 64])
    monkeypatch.setattr(prepare, "manifest_digest", lambda _path: next(values))
    result = prepare.prepare(folder, PHRASE, scratch_parent=scratch)
    assert result.code == "backup_changed"
    assert not result.ok and not result.rows and not result.manifest_sha256
    assert not list(scratch.iterdir())


def test_no_backup_or_phrase_is_an_explicit_unavailable_result(tmp_path):
    assert prepare.prepare(tmp_path / "absent", PHRASE).code == "backup_unavailable"
    assert prepare.prepare(tmp_path, "").code == "recovery_phrase_required"


class LocalLink:
    """The website speaks to the existing Core seam, not to an arbitrary folder or key reader."""

    def __init__(self, schedule):
        self.schedule = schedule
        self.calls = []

    def fetch(self, path):
        self.calls.append(("GET", path))
        assert path == "/v1/backup"
        return self.schedule.status()

    def post(self, path, body):
        self.calls.append(("POST", path))
        assert path == "/v1/backup/verify" and body == {}
        return self.schedule.verify_now()


def test_owner_page_verifies_current_backup_via_existing_core_status(scenario):
    data, folder, _, schedule = scenario
    link = LocalLink(schedule)
    job = web.Verification()
    shown = web.get(link, job).decode()
    assert "Integrity checked only" in shown and "Verify newest backup" in shown
    assert "Exact manifest fingerprint</dt><dd>Unavailable" in shown
    assert manifest_digest(folder) not in shown and PHRASE not in shown
    assert link.calls == [("GET", "/v1/backup")]
    code, response = web.verify(link, job)
    assert code == 202 and b"Verification in progress" in response
    assert job.wait(5)
    response = web.get(link, job)
    assert b"Verification completed" in response and b"This is not a new restore drill" in response
    assert link.calls[-3:] == [("GET", "/v1/backup"), ("POST", "/v1/backup/verify"), ("GET", "/v1/backup")]
    assert not (data / "restore-drill.json").exists()


def test_unavailable_destination_cannot_verify_or_claim_old_evidence(scenario):
    _, folder, _, schedule = scenario
    folder.parent.rename(folder.parent.with_name("disconnected"))
    link = LocalLink(schedule)
    job = web.Verification()
    assert web.verify(link, job)[0] == 202
    assert job.wait(5)
    result = web.get(link, job)
    assert b"Previous evidence is not current" in result and b"Nothing was restored" in result
    assert ("POST", "/v1/backup/verify") not in link.calls
    assert b"Unavailable" in web.get(None, web.Verification())


def test_current_verification_failure_never_appears_as_restore_verified(scenario):
    _, folder, _, schedule = scenario
    path = folder / "tasks.db"
    path.write_bytes(path.read_bytes() + b"damage")
    link = LocalLink(schedule)
    job = web.Verification()
    assert web.verify(link, job)[0] == 202
    assert job.wait(5)
    result = web.get(link, job)
    assert b"Verification did not complete" in result
    assert b"No current verified recovery evidence" in result
    assert b"Restore drill verified" not in result
