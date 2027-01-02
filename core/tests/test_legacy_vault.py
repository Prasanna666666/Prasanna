"""Private, authenticated, no-overwrite custody of complete legacy catalogues."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
from types import SimpleNamespace

import pytest
from kit.db import connect

from atlas_core import legacy_vault, maintenance
from atlas_core.migration import MigrationError

PHRASE = "synthetic owner's archive phrase"
OLD_KEY = "legacy synthetic key not sent to output"
MARKER = b"synthetic legacy file content never copied into logs"


def _catalogue(path, *, key=None, large=False):
    db = connect(path, key) if key else sqlite3.connect(path)
    try:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.execute("INSERT INTO documents VALUES('1234', ?, 'synthetic')", (MARKER.decode(),))
        db.execute("CREATE TABLE old_unmapped_history(private BLOB)")
        other = b"x" * (legacy_vault.CHUNK + 25) if large else MARKER
        db.execute("INSERT INTO old_unmapped_history VALUES(?)", (other,))
        db.commit()
    finally:
        db.close()


@pytest.mark.parametrize("key", [None, OLD_KEY])
def test_sealed_vault_preserves_all_original_bytes_and_the_existing_legacy_open_key(tmp_path, key):
    source, archive, restored = (tmp_path / name for name in ("source.sqlite", "archive.atlasvault", "recovered.sqlite"))
    _catalogue(source, key=key)
    original = source.read_bytes()
    sealed = legacy_vault.seal_legacy_vault(source, archive, PHRASE, key)
    assert sealed == {
        "legacy_kind": "library",
        "database_sha256": hashlib.sha256(original).hexdigest(),
        "database_bytes": len(original),
        "source_key_preserved": bool(key),
    }
    assert archive.stat().st_mode & 0o777 == 0o600
    assert MARKER not in archive.read_bytes() and OLD_KEY.encode() not in archive.read_bytes()
    assert legacy_vault.verify_legacy_vault(archive, PHRASE) == sealed
    inventory = legacy_vault.inspect_legacy_vault(archive, PHRASE)
    assert inventory["known_tables"] == {"documents": 1} and inventory["other_table_count"] == 1
    assert legacy_vault.recover_legacy_catalogue(archive, restored, PHRASE) == sealed
    assert restored.read_bytes() == original and source.read_bytes() == original
    assert restored.stat().st_mode & 0o777 == 0o600


def test_vault_checks_every_chunk_and_never_leaves_a_partly_restored_database(tmp_path):
    source, archive, destination = (tmp_path / name for name in ("input.sqlite", "archive.atlasvault", "output.sqlite"))
    _catalogue(source, large=True)
    legacy_vault.seal_legacy_vault(source, archive, PHRASE)
    original = archive.read_bytes()
    with pytest.raises(MigrationError, match="vault_authentication_failed"):
        legacy_vault.recover_legacy_catalogue(archive, destination, "another long synthetic archive phrase")
    assert not destination.exists()
    for changed in (original[:-1], original + b"x", original[:-1] + bytes([original[-1] ^ 0x80])):
        archive.write_bytes(changed)
        with pytest.raises(MigrationError, match=r"vault_(truncated|data_mismatch|authentication_failed)"):
            legacy_vault.recover_legacy_catalogue(archive, destination, PHRASE)
        assert not destination.exists()
    assert source.is_file()


def test_vault_never_writes_existing_paths_and_refuses_an_unsettled_catalogue(tmp_path):
    source, archive = (tmp_path / name for name in ("input.sqlite", "archive.atlasvault"))
    _catalogue(source)
    journal = tmp_path / "input.sqlite-wal"
    journal.write_bytes(b"synthetic pending")
    with pytest.raises(MigrationError, match="source_has_pending_journal"):
        legacy_vault.seal_legacy_vault(source, archive, PHRASE)
    assert not archive.exists()
    journal.unlink()
    archive.write_bytes(b"keep me")
    with pytest.raises(MigrationError, match="recovery_destination_exists"):
        legacy_vault.seal_legacy_vault(source, archive, PHRASE)
    assert archive.read_bytes() == b"keep me"


def test_vault_cli_reads_secrets_only_on_stdin_without_keychain_or_source_access(tmp_path):
    source, archive = (tmp_path / name for name in ("input.sqlite", "archive.atlasvault"))
    _catalogue(source, key=OLD_KEY)

    def unexpected(*_):
        raise AssertionError("an offline vault must not touch the live Keychain")

    def command(args, secrets):
        out = io.StringIO()
        status = maintenance.run(args, stdin=io.StringIO(secrets), out=out, read_key=unexpected, write_keys=unexpected)
        value = out.getvalue()
        assert PHRASE not in value and OLD_KEY not in value and str(tmp_path) not in value and MARKER.decode() not in value
        return status, json.loads(value)

    code, report = command(["seal-legacy-vault", str(source), str(archive)], PHRASE + "\n" + OLD_KEY + "\n")
    assert code == 0 and report["source_key_preserved"]
    assert command(["verify-legacy-vault", str(archive)], PHRASE + "\n") == (0, report)
    code, coverage = command(["inspect-legacy-vault", str(archive)], PHRASE + "\n")
    assert code == 0 and coverage["migration_performed"] is False


def test_finance_preview_from_a_raw_export_and_sealed_vault_never_opens_live_storage(tmp_path):
    source, archive = tmp_path / "finance.db", tmp_path / "finance.atlasvault"
    with connect(source, OLD_KEY) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, day TEXT, amount_minor INTEGER, kind TEXT, category TEXT, note TEXT)")
        db.execute("INSERT INTO transactions VALUES(1, '2026-12-01', 100, 'expense', 'rent', ?)", (MARKER.decode(),))
    db.close()
    legacy_vault.seal_legacy_vault(source, archive, PHRASE, OLD_KEY)
    original, sealed = source.read_bytes(), archive.read_bytes()

    def forbidden(*_):
        raise AssertionError("read-only mapping check attempted to open live storage")

    def invoke(verb, path, secret):
        out = io.StringIO()
        code = maintenance.run([verb, str(path)], stdin=io.StringIO(secret + "\n"), out=out, read_key=forbidden, write_keys=forbidden, open_sink=forbidden)
        text = out.getvalue()
        assert all(value not in text for value in (PHRASE, OLD_KEY, str(tmp_path), MARKER.decode()))
        return code, text

    exact = {
        "database_sha256": hashlib.sha256(original).hexdigest(),
        "mapped_rows": 1,
        "unmappable_rows": 0,
        "source_only_rows": 0,
        "mapping_reconciled": True,
        "migration_performed": False,
        "unlinked_statements": 0,
    }
    for verb, path, secret in (("preview-legacy-finance", source, OLD_KEY), ("preview-legacy-finance-vault", archive, PHRASE)):
        code, result = invoke(verb, path, secret)
        assert code == 0 and json.loads(result) == exact
        code, refused = invoke(verb, path, "incorrect synthetic password")
        assert code == 1 and refused.startswith(f"{verb}: refused ")
    assert source.read_bytes() == original and archive.read_bytes() == sealed


def test_reviewed_vault_finance_commit_is_bound_to_export_and_existing_owner(tmp_path):
    from atlas_core import keyrestore
    from atlas_core.recordstore import RecordStore

    source, archive, installed = (tmp_path / name for name in ("finance.db", "finance.atlasvault", "current"))
    with connect(source, OLD_KEY) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, day TEXT, amount_minor INTEGER, kind TEXT, category TEXT, note TEXT)")
        db.execute("INSERT INTO transactions VALUES(1, '2026-12-01', 550, 'expense', 'rent', ?)", (MARKER.decode(),))
    db.close()
    legacy_vault.seal_legacy_vault(source, archive, PHRASE, OLD_KEY)
    original, sealed = source.read_bytes(), archive.read_bytes()
    installed.mkdir()
    target, owner_key = installed / "finance-records.db", "synthetic enrolled finance key"
    RecordStore(target, owner_key, frozenset({"finance"})).close()
    items = SimpleNamespace(read={keyrestore.OWNER_ITEM: str(installed.resolve()), "finance-records": owner_key}.get)
    opened = []

    def open_sink(path):
        opened.append(path)
        return maintenance.open_owner_finance_sink(path, items, tmp_path / "lock")

    def invoke(digest, phrase):
        out = io.StringIO()
        code = maintenance.run(
            ["import-finance-vault", str(archive), str(installed), digest],
            stdin=io.StringIO(phrase + "\n"),
            out=out,
            read_key=items.read,
            write_keys=lambda _: pytest.fail("migration tried to replace a live Keychain secret"),
            open_sink=open_sink,
        )
        assert all(secret not in out.getvalue() for secret in (PHRASE, OLD_KEY, owner_key, MARKER.decode()))
        return code, out.getvalue()

    digest = hashlib.sha256(original).hexdigest()
    assert invoke("a" * 64, PHRASE) == (1, "import-finance-vault: refused original_changed\n")
    assert invoke(digest, "wrong synthetic vault password") == (1, "import-finance-vault: refused vault_authentication_failed\n")
    assert opened == []
    assert invoke(digest, PHRASE) == (0, "import-finance: ok 1 records\n")
    assert opened == [installed] and (source.read_bytes(), archive.read_bytes()) == (original, sealed)
    stored = RecordStore(target, owner_key, frozenset({"finance"}))
    try:
        assert stored.get("legacy-tx-1").record.fields["amount"] == "5.50"
    finally:
        stored.close()


def test_vault_metadata_page_is_explicit_stable_and_never_opens_paths_or_hidden_columns(tmp_path):
    source, archive = (tmp_path / name for name in ("input.sqlite", "archive.atlasvault"))
    db = sqlite3.connect(source)
    db.executescript(
        "CREATE TABLE items(id INTEGER PRIMARY KEY, path TEXT, size INTEGER, kind TEXT, taken_at TEXT, location TEXT);"
        "CREATE TABLE faces(id INTEGER PRIMARY KEY, person TEXT, private_path TEXT);"
    )
    db.executemany(
        "INSERT INTO items VALUES(?, '/private/original', ?, 'photo', ?, 'private place')",
        [(index, index, "A" * 250 if index == 1 else "2026-03-10") for index in range(1, 38)],
    )
    db.execute("INSERT INTO faces VALUES(1, 'private person', '/private/faces')")
    db.commit()
    db.close()
    original = source.read_bytes()
    sealed = legacy_vault.seal_legacy_vault(source, archive, PHRASE)
    digest = str(sealed["database_sha256"])
    first = legacy_vault.browse_legacy_vault(archive, PHRASE, "items", reviewed_digest=digest)
    last = legacy_vault.browse_legacy_vault(archive, PHRASE, "items", 25, reviewed_digest=digest)
    assert first["database_sha256"] == sealed["database_sha256"] == last["database_sha256"]
    assert first["columns"] == ["id", "kind", "size", "taken_at"] and first["fields_not_shown"] == 2
    assert (len(first["rows"]), first["next"], last["previous"], len(last["rows"]), last["next"]) == (25, 25, 0, 12, None)
    assert first["rows"][0][3] == {"text": "A" * 240, "partial": True}
    assert [row[0]["text"] for row in last["rows"]] == [str(i) for i in range(26, 38)]
    assert "private place" not in repr(first) and "/private/" not in repr(first)
    with pytest.raises(MigrationError, match="vault_table_not_readable"):
        legacy_vault.browse_legacy_vault(archive, PHRASE, "faces", reviewed_digest=digest)
    with pytest.raises(MigrationError, match="vault_table_not_readable"):
        legacy_vault.browse_legacy_vault(archive, PHRASE, "items; PRAGMA writable_schema=ON", reviewed_digest=digest)
    with pytest.raises(MigrationError, match="vault_page_changed"):
        legacy_vault.browse_legacy_vault(archive, PHRASE, "items", 50, reviewed_digest=digest)
    assert source.read_bytes() == original


def test_reviewed_vault_writes_refuse_a_different_valid_catalogue_without_leaving_a_copy(tmp_path):
    source, archive, alternate, restored = (tmp_path / name for name in ("source.sqlite", "archive.atlasvault", "alternate.atlasvault", "recovered.sqlite"))
    _catalogue(source)
    original = legacy_vault.legacy_coverage(source)["database_sha256"]
    legacy_vault.seal_legacy_vault(source, archive, PHRASE, reviewed_digest=original)
    with sqlite3.connect(source) as db:
        db.execute("INSERT INTO documents VALUES('later', 'updated catalogue', 'synthetic')")
    current = hashlib.sha256(source.read_bytes()).hexdigest()

    def invoke(verb, source, destination, digest):
        def forbidden(*_):
            raise AssertionError("This operation never touches live grants or keys")

        out = io.StringIO()
        status = maintenance.run(
            [verb, str(source), str(destination), digest],
            stdin=io.StringIO(PHRASE + "\n"),
            out=out,
            read_key=forbidden,
            write_keys=forbidden,
            open_sink=forbidden,
        )
        return status, out.getvalue()

    assert invoke("seal-legacy-vault", source, alternate, original) == (1, "seal-legacy-vault: refused vault_review_changed\n")
    assert not alternate.exists()
    assert invoke("seal-legacy-vault", source, alternate, current)[0] == 0
    before = alternate.read_bytes()
    assert invoke("recover-legacy-catalogue", alternate, restored, original) == (1, "recover-legacy-catalogue: refused vault_review_changed\n")
    assert not restored.exists() and alternate.read_bytes() == before
    assert invoke("recover-legacy-catalogue", alternate, restored, current)[0] == 0
    assert restored.read_bytes() == source.read_bytes()


def test_vault_cli_refuses_to_query_replacement_catalogue_before_page_creation(tmp_path, monkeypatch):
    source, first, replacement = (tmp_path / name for name in ("source.sqlite", "first.atlasvault", "replacement.atlasvault"))
    _catalogue(source)
    original = str(legacy_vault.seal_legacy_vault(source, first, PHRASE)["database_sha256"])
    with sqlite3.connect(source) as db:
        db.execute("INSERT INTO documents VALUES('later', 'different catalogue', 'sample')")
    current = str(legacy_vault.seal_legacy_vault(source, replacement, PHRASE)["database_sha256"])

    def forbidden(*_):
        pytest.fail("No live owner keys are used to read a reviewed legacy page")

    def invoke(archive, digest):
        out = io.StringIO()
        status = maintenance.run(
            ["browse-legacy-vault", str(archive), "documents", "0", digest], stdin=io.StringIO(PHRASE + "\n"), out=out, read_key=forbidden, write_keys=forbidden
        )
        return status, out.getvalue()

    assert invoke(first, original)[0] == 0
    assert invoke(replacement, current)[0] == 0

    def must_not_query(*_):
        pytest.fail("A replacement vault must not reach the page read")

    monkeypatch.setattr(legacy_vault, "_table_page", must_not_query)
    assert invoke(replacement, original) == (1, "browse-legacy-vault: refused vault_review_changed\n")
    assert invoke(replacement, "") == (1, "browse-legacy-vault: refused vault_review_invalid\n")


def test_finance_vault_lists_exact_relationships_and_only_offers_matching_catalogue_metadata(tmp_path):
    source, archive = (tmp_path / name for name in ("notes.sqlite", "notes.atlasvault"))
    db = sqlite3.connect(source)
    db.executescript(
        "CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER);"
        "CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT, relation TEXT, about TEXT);"
        "CREATE TABLE notes(id INTEGER PRIMARY KEY,title TEXT,body TEXT,tags TEXT,person_id INTEGER,created TEXT,updated TEXT,source_id TEXT);"
        "CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,due TEXT,recurrence TEXT,done INTEGER,person_id INTEGER,created TEXT);"
        "CREATE TABLE important_dates(id INTEGER PRIMARY KEY,person_id INTEGER,label TEXT,month INTEGER,day INTEGER,year INTEGER);"
        "CREATE TABLE audit_log(id INTEGER PRIMARY KEY,at TEXT,action TEXT,detail TEXT,prev TEXT,hash TEXT);"
        "INSERT INTO people VALUES(23,'Synthetic contact','friend','PRIVATE_CONTACT_NOTES');"
        "INSERT INTO notes VALUES(8,'A saved title','PRIVATE_NOTE_BODY','PRIVATE_TAG',23,'2026-03-01','2026-04-04','PRIVATE_LINK');"
        "INSERT INTO tasks VALUES(3,'Review the synthetic record','2026-12-19','none',0,23,'2026-03-01');"
        "INSERT INTO important_dates VALUES(30,23,'Synthetic date',2,14,NULL);"
        "INSERT INTO audit_log VALUES(5,'2026-03-01','create','PRIVATE_AUDIT_BODY','previous','hash');"
    )
    db.close()
    original = source.read_bytes()
    sealed = legacy_vault.seal_legacy_vault(source, archive, PHRASE)
    digest = str(sealed["database_sha256"])
    inventory = legacy_vault.inspect_legacy_vault(archive, PHRASE)
    assert inventory["known_tables"] == {"transactions": 0, "people": 1, "notes": 1, "tasks": 1, "important_dates": 1, "audit_log": 1}
    for table in ("notes", "tasks", "important_dates", "people", "audit_log"):
        page = legacy_vault.browse_legacy_vault(archive, PHRASE, table, reviewed_digest=digest)
        assert page["database_sha256"] == digest and "PRIVATE_" not in repr(page)
        if table in {"notes", "tasks", "important_dates"}:
            assert page["rows"][0][page["columns"].index("person_id")]["text"] == "23"
    assert inventory["migration_performed"] is False
    assert source.read_bytes() == original


def test_library_links_remain_reviewable_without_exposing_original_paths_or_executing_old_confirmations(tmp_path):
    source, archive = (tmp_path / name for name in ("library.sqlite", "library.atlasvault"))
    db = sqlite3.connect(source)
    db.executescript(
        "CREATE TABLE documents(id INTEGER PRIMARY KEY,sha256 TEXT,text TEXT,source TEXT);"
        "CREATE TABLE links(sha_a TEXT,sha_b TEXT,same INTEGER,PRIMARY KEY(sha_a,sha_b));"
        "INSERT INTO documents VALUES(1,'doc1','PRIVATE_BODY','/private/original');"
        "INSERT INTO links VALUES('doc1','doc2',1);"
    )
    db.close()
    sealed = legacy_vault.seal_legacy_vault(source, archive, PHRASE)
    digest = str(sealed["database_sha256"])
    docs = legacy_vault.browse_legacy_vault(archive, PHRASE, "documents", reviewed_digest=digest)
    links = legacy_vault.browse_legacy_vault(archive, PHRASE, "links", reviewed_digest=digest)
    assert docs["columns"] == ["id", "sha256"] and docs["fields_not_shown"] == 2
    assert links["columns"] == ["sha_a", "sha_b", "same"]
    assert docs["rows"][0][1] == links["rows"][0][0]
    assert "PRIVATE_BODY" not in repr(docs) and "/private/" not in repr(docs)


def _finance_notes_archive(tmp_path, name, notes):
    source, archive = tmp_path / (name + ".sqlite"), tmp_path / (name + ".atlasvault")
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY, title TEXT, body TEXT)")
        db.executemany("INSERT INTO notes VALUES(?, 'Synthetic archived note', ?)", notes)
    info = legacy_vault.seal_legacy_vault(source, archive, PHRASE)
    return source, archive, str(info["database_sha256"])


def test_one_exact_legacy_finance_note_is_read_only_without_exposing_other_rows(tmp_path):
    text = "Private fixture line € 19.50\nSecond line preserved"
    source, archive, digest = _finance_notes_archive(tmp_path, "recovery", [(4, text), (8, "Do not show the other row")])
    before = source.read_bytes(), archive.read_bytes()
    page = legacy_vault.browse_legacy_vault(archive, PHRASE, "notes", reviewed_digest=digest)
    assert text not in repr(page) and "Do not show the other row" not in repr(page)
    result = legacy_vault.read_legacy_finance_note(archive, PHRASE, 4, reviewed_digest=digest)
    assert result == {"id": 4, "body": text, "database_sha256": digest}
    assert (source.read_bytes(), archive.read_bytes()) == before
    for note in (0, 9, 2**63):
        with pytest.raises(MigrationError, match="vault_note_"):
            legacy_vault.read_legacy_finance_note(archive, PHRASE, note, reviewed_digest=digest)


@pytest.mark.parametrize("unsupported", ["é" * 10_000, "one\x00two", b"raw bytes", ""])
def test_selected_legacy_note_refuses_whole_unreadable_or_oversized_value(tmp_path, unsupported):
    _, archive, digest = _finance_notes_archive(tmp_path, "unsupported", [(4, unsupported)])
    with pytest.raises(MigrationError, match="vault_note_unavailable"):
        legacy_vault.read_legacy_finance_note(archive, PHRASE, 4, reviewed_digest=digest)


def test_legacy_note_cli_refuses_replaced_review_and_keeps_secret_off_argv(tmp_path):
    _, archive, digest = _finance_notes_archive(tmp_path, "selected", [(4, "Private old result")])
    _, other, _ = _finance_notes_archive(tmp_path, "substitute", [(4, "Private replacement")])

    def unexpected(*_):
        pytest.fail("The offline note must not touch the live Keychain")

    output = io.StringIO()
    arguments = ["read-legacy-finance-note", str(archive), "4", digest]
    assert maintenance.run(arguments, stdin=io.StringIO(PHRASE + "\n"), out=output, read_key=unexpected, write_keys=unexpected) == 0
    assert json.loads(output.getvalue())["body"] == "Private old result" and PHRASE not in output.getvalue()
    other.replace(archive)
    output = io.StringIO()
    assert maintenance.run(arguments, stdin=io.StringIO(PHRASE + "\n"), out=output, read_key=unexpected, write_keys=unexpected) != 0
    assert "Private" not in output.getvalue() and PHRASE not in output.getvalue()


def test_legacy_note_withholds_already_read_text_when_vault_is_replaced_before_delivery(tmp_path, monkeypatch):
    _, archive, digest = _finance_notes_archive(tmp_path, "selected", [(4, "Private old result")])
    _, other, _ = _finance_notes_archive(tmp_path, "substitute", [(4, "Private replacement")])
    read = legacy_vault._read_finance_note

    def replace_before_reply(conn, note):
        result = read(conn, note)
        other.replace(archive)
        return result

    monkeypatch.setattr(legacy_vault, "_read_finance_note", replace_before_reply)
    with pytest.raises(MigrationError, match="vault_changed"):
        legacy_vault.read_legacy_finance_note(archive, PHRASE, 4, reviewed_digest=digest)


def _library_cases_archive(tmp_path, name, summaries):
    source, archive = tmp_path / (name + ".sqlite"), tmp_path / (name + ".atlasvault")
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE documents(id INTEGER PRIMARY KEY, sha256 TEXT, text TEXT, source TEXT)")
        db.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY, summary TEXT, members TEXT, input_hash TEXT)")
        db.executemany("INSERT INTO cases VALUES(?, ?, 'PRIVATE-DOCUMENT-HANDLES', 'PRIVATE-INPUT-HASH')", summaries)
    info = legacy_vault.seal_legacy_vault(source, archive, PHRASE)
    return source, archive, str(info["database_sha256"])


def test_one_exact_old_case_summary_does_not_read_original_members_or_touch_the_export(tmp_path):
    text = "Generated earlier: synthetic case € 32.60\nReview the original before relying on it."
    source, archive, digest = _library_cases_archive(tmp_path, "cases", [(71, text), (80, "Private separate case summary")])
    before = source.read_bytes(), archive.read_bytes()
    page = legacy_vault.browse_legacy_vault(archive, PHRASE, "cases", reviewed_digest=digest)
    assert page["columns"] == ["id"] and page["fields_not_shown"] == 3
    assert text not in repr(page) and "PRIVATE-DOCUMENT-HANDLES" not in repr(page)
    result = legacy_vault.read_legacy_library_case(archive, PHRASE, 71, reviewed_digest=digest)
    assert result == {"id": 71, "body": text, "database_sha256": digest, "archive_excerpt": "library_case"}
    assert (source.read_bytes(), archive.read_bytes()) == before
    for case in (0, 72, 2**63):
        with pytest.raises(MigrationError, match="vault_case_unavailable"):
            legacy_vault.read_legacy_library_case(archive, PHRASE, case, reviewed_digest=digest)


@pytest.mark.parametrize("unsupported", ["é" * 10_000, "one\x00two", b"raw bytes", "", "disguised\u202eorder"])
def test_case_preview_refuses_unreadable_or_partial_text(tmp_path, unsupported):
    _, archive, digest = _library_cases_archive(tmp_path, "case-unreadable", [(9, unsupported)])
    with pytest.raises(MigrationError, match="vault_case_unavailable"):
        legacy_vault.read_legacy_library_case(archive, PHRASE, 9, reviewed_digest=digest)


def test_library_case_cli_refuses_wrong_vault_kind_digest_and_never_uses_live_keys(tmp_path):
    _, archive, digest = _library_cases_archive(tmp_path, "selected-case", [(5, "old generated text")])
    _, finance, finance_digest = _finance_notes_archive(tmp_path, "finance-with-same-id", [(5, "should not appear")])

    def unexpected(*_):
        pytest.fail("The offline case must not touch the live Keychain")

    for path, marker, succeeds in ((archive, digest, True), (archive, finance_digest, False), (finance, finance_digest, False)):
        output = io.StringIO()
        command = ["read-legacy-library-case", str(path), "5", marker]
        code = maintenance.run(command, stdin=io.StringIO(PHRASE + "\n"), out=output, read_key=unexpected, write_keys=unexpected)
        value = output.getvalue()
        assert PHRASE not in repr(command) + value and "should not appear" not in value
        if succeeds:
            assert code == 0 and json.loads(value)["body"] == "old generated text"
        else:
            assert code == 1 and "old generated text" not in value


def test_signed_project_copy_preserves_an_exact_vault_task_and_cannot_overwrite_a_project(tmp_path):
    from test_operations_api import OpsWorld
    from test_trip_preparation import action, call

    source, archive = tmp_path / "source.sqlite", tmp_path / "source.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY, title TEXT, due TEXT, recurrence TEXT, done INTEGER, person_id INTEGER)")
        db.execute("INSERT INTO tasks VALUES(14, 'Renew insurance', '2026-12-17', 'none', 1, NULL)")
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    old = source.read_bytes(), archive.read_bytes()
    page = legacy_vault.browse_legacy_vault(archive, PHRASE, "tasks", reviewed_digest=digest)
    [row] = page["rows"]
    parts = dict(zip(page["columns"], (item["text"] for item in row), strict=True))
    assert parts == {"id": "14", "title": "Renew insurance", "due": "2026-12-17", "recurrence": "none", "done": "1", "person_id": None}
    proof = legacy_vault.verify_legacy_finance_task(archive, PHRASE, 14, reviewed_digest=digest)
    assert proof == {"id": 14, "title": "Renew insurance", "due_on": "2026-12-17", "done": True, "database_sha256": digest}
    record = {
        "id": f"legacy-task-{digest}-14",
        "date": "2026-12-18T18:00:00Z",
        "title": proof["title"],
        "fields": {"due_on": proof["due_on"], "status": "resolved", "reference": "Legacy Finance task 14"},
    }
    app = tmp_path / "app"
    app.mkdir()
    world = OpsWorld(app)
    core = world.build()
    try:
        assert action(world, core, "projects.create", record, "copy-archive-task", device=True)[0] == 403
        _, result = action(world, core, "projects.create", record, "copy-archive-task")
        assert result["status"] == "done"
        _, collision = action(world, core, "projects.create", record | {"title": "Should not overwrite"}, "another-copy-attempt")
        assert collision["status"] != "done"
        _, listed = call(world, core, "GET", "/v1/records/projects")
        [project] = listed["records"]
        assert project["title"] == parts["title"] and project["version"] == 1
        assert project["fields"] == record["fields"]
        _, removed = call(world, core, "POST", "/v1/actions/undo", {"action_id": result["action_id"]})
        assert removed["status"] == "done"
        assert not call(world, core, "GET", "/v1/records/projects")[1]["records"]
        assert (source.read_bytes(), archive.read_bytes()) == old
    finally:
        world.close()


@pytest.mark.parametrize(
    ("key", "extra", "due", "recurrence", "done", "person"),
    [
        ("INTEGER", "", None, "none", 0, None),
        ("INTEGER PRIMARY KEY", ",memo TEXT", None, "none", 0, None),
        ("INTEGER PRIMARY KEY", "", "2026-12-18T09:30", "none", 0, None),
        ("INTEGER PRIMARY KEY", "", "2026-02-29", "none", 0, None),
        ("INTEGER PRIMARY KEY", "", "2026-12-18", "monthly", 0, None),
        ("INTEGER PRIMARY KEY", "", "2026-12-18", "none", 2, None),
        ("INTEGER PRIMARY KEY", "", "2026-12-18", "none", 0, 3),
    ],
)
def test_task_copy_proof_wont_discard_unmapped_or_ambiguous_information(tmp_path, key, extra, due, recurrence, done, person):
    source, archive = tmp_path / "source.sqlite", tmp_path / "source.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute(f"CREATE TABLE tasks(id {key},title TEXT,due TEXT,recurrence TEXT,done INTEGER,person_id INTEGER{extra})")
        db.execute("INSERT INTO tasks(id,title,due,recurrence,done,person_id) VALUES(14,?,?,?,?,?)", ("Old task", due, recurrence, done, person))
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    old = source.read_bytes(), archive.read_bytes()
    with pytest.raises(MigrationError, match="vault_task_unavailable"):
        legacy_vault.verify_legacy_finance_task(archive, PHRASE, 14, reviewed_digest=digest)
    assert (source.read_bytes(), archive.read_bytes()) == old


def test_task_copy_proof_is_version_bound_and_never_touches_live_store(tmp_path):
    source, archive = tmp_path / "source.sqlite", tmp_path / "source.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,due TEXT,recurrence TEXT,done INTEGER,person_id INTEGER)")
        db.execute("INSERT INTO tasks VALUES(14,'Old task',NULL,'none',0,NULL)")
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])

    def unexpected(*_args):
        pytest.fail("Checking an archive must not open live keys or change a store")

    for version, accepted in ((digest, True), ("a" * 64, False)):
        output = io.StringIO()
        command = ["verify-legacy-finance-task", str(archive), "14", version]
        code = maintenance.run(command, stdin=io.StringIO(PHRASE + "\n"), out=output, read_key=unexpected, write_keys=unexpected)
        value = output.getvalue()
        assert PHRASE not in repr(command) + value
        if accepted:
            assert code == 0 and json.loads(value) == {"id": 14, "title": "Old task", "due_on": "", "done": False, "database_sha256": digest}
        else:
            assert code == 1 and "Old task" not in value


def _archive_titles_fixture(tmp_path, name):
    source, archive = tmp_path / (name + ".sqlite"), tmp_path / (name + ".atlasvault")
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY, title TEXT, body TEXT)")
        db.executemany("INSERT INTO notes VALUES(?, 'Synthetic budget', 'privatebodymarker')", [(row,) for row in range(1, 26)])
        db.execute("INSERT INTO notes VALUES(26, 'Straße for invoices', 'privatebodymarker')")
        db.execute("INSERT INTO notes VALUES(27, 'Visible title', 'Straße privatebodymarker')")
        db.execute("INSERT INTO notes VALUES(28, 'Disguised\u202e Straße', 'privatebodymarker')")
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    return source, archive, digest


def test_vault_title_lookup_finds_the_exact_browse_page_without_searching_note_bodies(tmp_path):
    source, archive, digest = _archive_titles_fixture(tmp_path, "titles")
    before = source.read_bytes(), archive.read_bytes()
    hit = legacy_vault.search_legacy_vault_titles(archive, PHRASE, "notes", "STRASSE", reviewed_digest=digest)
    assert hit == {
        "found": [{"row": 26, "offset": 25, "label": "Straße for invoices"}],
        "examined": 28,
        "partial": False,
        "table": "notes",
        "legacy_kind": "finance",
        "database_sha256": digest,
    }
    empty = legacy_vault.search_legacy_vault_titles(archive, PHRASE, "notes", "privatebodymarker", reviewed_digest=digest)
    assert empty["found"] == [] and "privatebodymarker" not in repr(empty)
    page = legacy_vault.browse_legacy_vault(archive, PHRASE, "notes", 25, reviewed_digest=digest)
    assert page["rows"][0][page["columns"].index("title")]["text"] == hit["found"][0]["label"]
    assert (source.read_bytes(), archive.read_bytes()) == before


def test_vault_title_search_bounds_disclosure_and_does_not_guess_at_scope(tmp_path, monkeypatch):
    _, archive, digest = _archive_titles_fixture(tmp_path, "bounded")
    monkeypatch.setattr(legacy_vault, "_SEARCH_MAX_HITS", 2)
    report = legacy_vault.search_legacy_vault_titles(archive, PHRASE, "notes", "budget", reviewed_digest=digest)
    assert report["partial"] and [item["row"] for item in report["found"]] == [1, 2]
    monkeypatch.setattr(legacy_vault, "_SEARCH_MAX_ROWS", 2)
    report = legacy_vault.search_legacy_vault_titles(archive, PHRASE, "notes", "STRASSE", reviewed_digest=digest)
    assert report["partial"] and report["examined"] == 2 and report["found"] == []
    with pytest.raises(MigrationError, match="vault_title_search_unavailable"):
        legacy_vault.search_legacy_vault_titles(archive, PHRASE, "transactions", "private", reviewed_digest=digest)
    with pytest.raises(MigrationError, match="vault_title_search_unavailable"):
        legacy_vault.search_legacy_vault_titles(archive, PHRASE, "notes", "name\x00", reviewed_digest=digest)


def test_archive_title_command_takes_query_and_phrase_only_from_stdin(tmp_path):
    _, archive, digest = _archive_titles_fixture(tmp_path, "stdin")

    def unexpected(*_args):
        pytest.fail("The archive title search must not use a live key")

    command = ["search-legacy-vault-titles", str(archive), "notes", digest]
    output = io.StringIO()
    code = maintenance.run(command, stdin=io.StringIO(PHRASE + "\nSTRASSE\n"), out=output, read_key=unexpected, write_keys=unexpected)
    assert code == 0 and json.loads(output.getvalue())["found"][0]["offset"] == 25
    assert all(value not in repr(command) + output.getvalue() for value in (PHRASE, "STRASSE", "privatebodymarker"))


def test_vault_task_plan_counts_exact_rules_without_revealing_task_titles(tmp_path, monkeypatch):
    source, archive = tmp_path / "source.sqlite", tmp_path / "source.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY, title TEXT, due TEXT, recurrence TEXT, done INTEGER, person_id INTEGER)")
        rows = [
            (1, "Private ready item", "2026-12-18", "none", 0, None),
            (2, "Private linked item", None, "none", 0, 3),
            (3, "Private recurring item", None, "monthly", 0, None),
            (4, "Private timed item", "2026-12-18T17:00", "none", 0, None),
            (5, "  Private malformed title", None, "none", 0, None),
            (6, "Private malformed status", None, "none", 2, None),
            (7, "Private completed item", None, "none", 1, None),
        ]
        db.executemany("INSERT INTO tasks VALUES(?,?,?,?,?,?)", rows)
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    old = source.read_bytes(), archive.read_bytes()
    report = legacy_vault.preview_legacy_finance_task_plan(archive, PHRASE, reviewed_digest=digest)
    assert report == {
        "inspected": 7,
        "eligible": 2,
        "migration_performed": False,
        "limited": False,
        "database_sha256": digest,
        "kept_in_vault": {
            "linked_person": 1,
            "recurrence": 1,
            "due_date_or_time": 1,
            "title": 1,
            "status_or_identity": 1,
        },
    }
    assert "Private" not in repr(report)
    with pytest.raises(MigrationError, match="vault_task_unavailable"):
        legacy_vault.verify_legacy_finance_task(archive, PHRASE, 4, reviewed_digest=digest)
    assert legacy_vault.verify_legacy_finance_task(archive, PHRASE, 7, reviewed_digest=digest)["done"] is True
    monkeypatch.setattr(legacy_vault, "_TASK_PLAN_LIMIT", 3)
    bounded = legacy_vault.preview_legacy_finance_task_plan(archive, PHRASE, reviewed_digest=digest)
    assert (bounded["eligible"], bounded["inspected"], bounded["limited"]) == (1, 3, True)
    assert (source.read_bytes(), archive.read_bytes()) == old


def test_vault_can_find_real_event_names_and_finance_document_titles_without_opening_originals(tmp_path):
    source, archive = tmp_path / "metadata.sqlite", tmp_path / "metadata.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, name TEXT, starts TEXT, confirmed INTEGER)")
        db.executemany("INSERT INTO events VALUES(?, 'Synthetic archived event', '2026-03-01', 1)", [(n,) for n in range(1, 26)])
        db.execute("INSERT INTO events VALUES(26, 'Straße practice session', '2026-03-02', 1)")
        db.execute("CREATE TABLE finance_docs(sha256 TEXT PRIMARY KEY, name TEXT, title TEXT, summary TEXT)")
        db.executemany(
            "INSERT INTO finance_docs VALUES(?, '/private/root-marker', ?, 'summary-marker')",
            [(f"{n:064x}", "Straße statement" if n == 26 else "Synthetic statement") for n in reversed(range(1, 27))],
        )
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    unchanged = source.read_bytes(), archive.read_bytes()
    for table, field, label in (("events", "name", "Straße practice session"), ("finance_docs", "title", "Straße statement")):
        report = legacy_vault.search_legacy_vault_titles(archive, PHRASE, table, "STRASSE", reviewed_digest=digest)
        assert report["found"] == [{"row": 26, "offset": 25, "label": label}]
        page = legacy_vault.browse_legacy_vault(archive, PHRASE, table, 25, reviewed_digest=digest)
        assert page["rows"][0][page["columns"].index(field)]["text"] == label
    for private in ("root-marker", "summary-marker"):
        assert not legacy_vault.search_legacy_vault_titles(archive, PHRASE, "finance_docs", private, reviewed_digest=digest)["found"]
    assert (source.read_bytes(), archive.read_bytes()) == unchanged


def test_vault_does_not_guess_pages_for_finance_documents_with_an_unstable_key(tmp_path):
    source, archive = tmp_path / "nullable.sqlite", tmp_path / "nullable.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE finance_docs(sha256 TEXT PRIMARY KEY, title TEXT)")
        db.execute("INSERT INTO finance_docs VALUES(NULL, 'Synthetic statement')")
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    with pytest.raises(MigrationError, match="vault_title_search_unavailable"):
        legacy_vault.search_legacy_vault_titles(archive, PHRASE, "finance_docs", "statement", reviewed_digest=digest)


def test_exact_vault_event_copy_is_local_no_overwrite_and_undoable(tmp_path):
    from test_operations_api import OpsWorld
    from test_trip_preparation import action, call

    source, archive = tmp_path / "calendar.sqlite", tmp_path / "calendar.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY,name TEXT,main TEXT,starts TEXT,ends TEXT,confirmed INTEGER,created TEXT)")
        db.executemany(
            "INSERT INTO events VALUES(?, 'Synthetic match', ?, ?, ?, ?, '2026-03-01')",
            [
                (1, "sports", "2026-06-22T18:00:00+02:00", "2026-06-22T20:00:00+02:00", 1),
                (2, "sports", "2026-06-22", "2026-06-22T20:00:00+02:00", 1),
                (3, "sports", "2026-06-22T18:00:00+02:00", "2026-06-22T20:00:00+02:00", 0),
                (4, "cancellations", "2026-06-22T18:00:00+02:00", "2026-06-22T20:00:00+02:00", 1),
                (5, "events", "2026-06-22T18:00:00+02:00", "2026-06-22T17:00:00+02:00", 1),
                (6, "events", "2026-06-22T18:00:00-00:00", "2026-06-22T20:00:00+02:00", 1),
            ],
        )
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    old = source.read_bytes(), archive.read_bytes()
    for omitted in range(2, 7):
        with pytest.raises(MigrationError, match="vault_event_unavailable"):
            legacy_vault.verify_legacy_finance_event(archive, PHRASE, omitted, reviewed_digest=digest)
    out = io.StringIO()

    def unexpected(*_):
        pytest.fail("Archive event verification must not touch the live Keychain")

    assert (
        maintenance.run(
            ["verify-legacy-finance-event", str(archive), "1", digest], stdin=io.StringIO(PHRASE + "\n"), out=out, read_key=unexpected, write_keys=unexpected
        )
        == 0
    )
    exact = json.loads(out.getvalue())
    assert exact == {
        "id": 1,
        "title": "Synthetic match",
        "starts": "2026-06-22T18:00:00+02:00",
        "ends": "2026-06-22T20:00:00+02:00",
        "group": "sports",
        "database_sha256": digest,
    }
    record = {
        "id": f"legacy-event-{digest}-1",
        "date": exact["starts"],
        "title": exact["title"],
        "fields": {"starts": exact["starts"], "ends": exact["ends"], "note": "From legacy Finance · Sports · event 1"},
    }
    app = tmp_path / "app"
    app.mkdir()
    world = OpsWorld(app)
    core = world.build()
    try:
        assert action(world, core, "calendar.create", record, "copy-archive-event", device=True)[0] == 403
        _, result = action(world, core, "calendar.create", record, "copy-archive-event")
        assert result["status"] == "done"
        _, collision = action(world, core, "calendar.create", record | {"title": "Should not overwrite"}, "another-copy-attempt")
        assert collision["status"] != "done"
        [saved] = call(world, core, "GET", "/v1/records/calendar")[1]["records"]
        assert saved["title"] == exact["title"] and saved["fields"] == record["fields"]
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": result["action_id"]})[1]["status"] == "done"
        assert not call(world, core, "GET", "/v1/records/calendar")[1]["records"]
        assert (source.read_bytes(), archive.read_bytes()) == old
    finally:
        world.close()


def test_verified_linked_legacy_task_becomes_a_local_commitment_without_copying_contact_details(tmp_path):
    from test_operations_api import OpsWorld
    from test_trip_preparation import action, call

    source, archive = tmp_path / "legacy.sqlite", tmp_path / "legacy.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,due TEXT,recurrence TEXT,done INTEGER,person_id INTEGER)")
        db.execute("CREATE TABLE people(id INTEGER PRIMARY KEY,name TEXT,email TEXT,phone TEXT)")
        db.execute("INSERT INTO people VALUES(3,'Synthetic person','private-contact@example.invalid','private-number')")
        db.executemany(
            "INSERT INTO tasks VALUES(?,?,?,?,?,?)",
            [
                (14, "Verify invoice", "2026-12-19", "none", 1, 3),
                (15, "Recurring reminder", "2026-12-19", "monthly", 0, 3),
                (16, "Unknown person", "2026-12-19", "none", 0, 12),
                (17, "Time-specific commitment", "2026-12-19T13:00", "none", 0, 3),
            ],
        )
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    old = source.read_bytes(), archive.read_bytes()
    for omitted in (15, 16, 17):
        with pytest.raises(MigrationError, match="vault_commitment_unavailable"):
            legacy_vault.verify_legacy_finance_commitment(archive, PHRASE, omitted, reviewed_digest=digest)
    with pytest.raises(MigrationError, match="vault_task_unavailable"):
        legacy_vault.verify_legacy_finance_task(archive, PHRASE, 14, reviewed_digest=digest)

    def unexpected(*_):
        pytest.fail("Reviewing a linked task must never use live Keychain items")

    out = io.StringIO()
    assert (
        maintenance.run(
            ["verify-legacy-finance-commitment", str(archive), "14", digest],
            stdin=io.StringIO(PHRASE + "\n"),
            out=out,
            read_key=unexpected,
            write_keys=unexpected,
        )
        == 0
    )
    exact = json.loads(out.getvalue())
    assert exact == {
        "id": 14,
        "title": "Verify invoice",
        "due_on": "2026-12-19",
        "done": True,
        "person_id": 3,
        "person": "Synthetic person",
        "database_sha256": digest,
    }
    assert "private-contact" not in out.getvalue() and "private-number" not in out.getvalue()
    record = {
        "id": f"legacy-commitment-{digest[:40]}-14",
        "date": "2026-12-18T18:00:00Z",
        "title": exact["title"],
        "fields": {
            "due_on": exact["due_on"],
            "person": exact["person"],
            "status": "resolved",
            "preferences": "",
            "planned_message": "",
            "follow_up_priority": "normal",
        },
    }
    app = tmp_path / "app"
    app.mkdir()
    world = OpsWorld(app)
    core = world.build()
    try:
        assert action(world, core, "commitments.create", record, "copy-archive-commitment", device=True)[0] == 403
        _, result = action(world, core, "commitments.create", record, "copy-archive-commitment")
        assert result["status"] == "done"
        _, collision = action(world, core, "commitments.create", record | {"title": "Do not replace"}, "another-commitment-copy")
        assert collision["status"] != "done"
        [saved] = call(world, core, "GET", "/v1/records/commitments")[1]["records"]
        assert saved["title"] == exact["title"] and saved["fields"] == record["fields"]
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": result["action_id"]})[1]["status"] == "done"
        assert not call(world, core, "GET", "/v1/records/commitments")[1]["records"]
        assert (source.read_bytes(), archive.read_bytes()) == old
    finally:
        world.close()


def test_exact_reviewed_project_batch_copies_all_or_none_and_undoes_as_one_action(tmp_path):
    from test_operations_api import OpsWorld
    from test_trip_preparation import action, call

    source, archive = tmp_path / "source.sqlite", tmp_path / "source.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,due TEXT,recurrence TEXT,done INTEGER,person_id INTEGER)")
        db.executemany(
            "INSERT INTO tasks VALUES(?,?,?,?,?,?)",
            [
                (14, "Verify invoice", "2026-12-19", "none", 1, None),
                (15, "File receipt", None, "none", 0, None),
                (16, "Recurring reminder", "2026-12-19", "monthly", 0, None),
                (17, "Eligible but not selected", None, "none", 0, None),
            ],
        )
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    old = source.read_bytes(), archive.read_bytes()
    for refused in ((14, 14), (14, 16), (14, 99), (14, True), tuple(range(21))):
        with pytest.raises(MigrationError, match="vault_task_unavailable"):
            legacy_vault.verify_legacy_finance_projects(archive, PHRASE, refused, reviewed_digest=digest)
    out = io.StringIO()
    assert (
        maintenance.run(
            ["verify-legacy-finance-projects", str(archive), "15,14", digest],
            stdin=io.StringIO(PHRASE + "\n"),
            out=out,
            read_key=lambda _: None,
            write_keys=lambda _: None,
        )
        == 0
    )
    exact = json.loads(out.getvalue())
    assert exact == {
        "database_sha256": digest,
        "migration_performed": False,
        "items": [
            {"id": 15, "title": "File receipt", "due_on": "", "done": False},
            {"id": 14, "title": "Verify invoice", "due_on": "2026-12-19", "done": True},
        ],
    }
    request = {"database_sha256": digest, "items": exact["items"], "date": "2026-12-18T18:00:00Z", "path": str(archive), "phrase": PHRASE}
    dedicated = tmp_path / "atlas"
    dedicated.mkdir()
    world = OpsWorld(dedicated)
    try:
        core = world.build()
        route = "/v1/records/projects"
        submitted = "projects.copy_legacy_review"
        assert action(world, core, submitted, request, "batch-legacy-projects", device=True)[0] == 403
        assert action(world, core, "projects.import_legacy", request, "bypass-actual-vault-review")[0] == 404
        assert action(world, core, submitted, request | {"phrase": "wrong synthetic phrase"}, "wrong-vault-key")[0] == 409
        fake = request | {"items": [exact["items"][0] | {"title": "not the archived task"}, exact["items"][1]]}
        assert action(world, core, submitted, fake, "altered-legacy-projects")[0] == 409
        assert call(world, core, "GET", route)[1]["records"] == []
        _, created = action(world, core, submitted, request, "batch-legacy-projects")
        assert created["status"] == "done"
        _, conflict = action(
            world,
            core,
            submitted,
            request
            | {
                "items": [{"id": 17, "title": "Eligible but not selected", "due_on": "", "done": False}, exact["items"][1]],
            },
            "batch-conflicting-projects",
        )
        assert conflict["status"] != "done"
        stored = core.edits.receipt(created["action_id"])
        assert stored is not None and set(stored[1]) == {"date", "database_sha256", "items"}
        assert PHRASE not in repr(stored) and str(archive) not in repr(stored)
        records = {row["title"]: row["fields"] for row in call(world, core, "GET", route)[1]["records"]}
        assert set(records) == {"File receipt", "Verify invoice"} and records["Verify invoice"]["status"] == "resolved"
        assert core.close()
        core = world.build()
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": created["action_id"]})[1]["status"] == "done"
        assert call(world, core, "GET", route)[1]["records"] == []
        assert (source.read_bytes(), archive.read_bytes()) == old
    finally:
        world.close()


def test_reviewed_project_api_never_records_a_vault_transfer_if_owner_changes_during_review(tmp_path, monkeypatch):
    from test_operations_api import OpsWorld
    from test_trip_preparation import action, call

    from atlas_core import operations

    world = OpsWorld(tmp_path)
    core = world.build()
    saw_review = []

    def lose_owner(_payload, *, owner_active):
        assert owner_active()
        saw_review.append(True)
        core.api._closing.set()
        return {
            "database_sha256": "a" * 64,
            "items": [
                {"id": 14, "title": "Synthetic first", "due_on": "", "done": False},
                {"id": 15, "title": "Synthetic second", "due_on": "", "done": True},
            ],
            "date": "2026-12-18T18:00:00Z",
        }

    monkeypatch.setattr(operations, "prepare_checked_legacy_projects", lose_owner)
    try:
        code, result = action(world, core, "projects.copy_legacy_review", {}, "revoked-before-project-copy")
        assert code == 403 and result["code"] == "forbidden" and saw_review == [True]
        core.api._closing.clear()
        assert call(world, core, "GET", "/v1/records/projects")[1]["records"] == []
        assert not core.action_gateway.receipts()
    finally:
        core.api._closing.clear()
        world.close()


def test_checked_project_vault_stops_between_chunks_and_removes_private_scratch_if_owner_leaves(tmp_path, monkeypatch):
    from pathlib import Path

    source, archive = tmp_path / "large.sqlite", tmp_path / "large.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,due TEXT,recurrence TEXT,done INTEGER,person_id INTEGER)")
        db.executemany("INSERT INTO tasks VALUES(?,?,NULL,'none',0,NULL)", [(1, "First fixture"), (2, "Second fixture")])
        db.execute("CREATE TABLE synthetic_padding(payload BLOB)")
        db.execute("INSERT INTO synthetic_padding VALUES (zeroblob(?))", (3 * legacy_vault.CHUNK,))
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    old = source.read_bytes(), archive.read_bytes()
    checks, written = [], []
    original_read = legacy_vault._read_vault

    def observe(file, passphrase, destination=None, *, authorized):
        written.append(Path(destination.name))
        return original_read(file, passphrase, destination, authorized=authorized)

    def authority():
        checks.append(True)
        return len(checks) < 5

    monkeypatch.setattr(legacy_vault, "_read_vault", observe)
    with pytest.raises(MigrationError, match="vault_access_ended"):
        legacy_vault.verify_legacy_finance_projects(archive, PHRASE, (1, 2), reviewed_digest=digest, authorized=authority)
    assert len(checks) == 5 and len(written) == 1 and not written[0].exists()
    assert (source.read_bytes(), archive.read_bytes()) == old


def test_case_recovery_refuses_a_non_ascii_review_before_any_comparison(tmp_path):
    # compare_digest raises TypeError on a non-ASCII str: the review is refused by its exact shape first, never by a crash.
    _, archive, digest = _library_cases_archive(tmp_path, "selected-case", [(5, "old generated text")])
    destination = tmp_path / "recovered.zip"
    with pytest.raises(MigrationError) as refused:
        legacy_vault.recover_vault_case_originals(archive, PHRASE, 5, (), destination, reviewed_database=digest, reviewed_files="é" * 64, as_folder=False)
    assert refused.value.code == "reviewed_recovery_changed"
    assert not destination.exists()


def test_vault_title_search_finds_a_long_title_that_the_browse_page_shows_truncated(tmp_path):
    """A title longer than one browse cell is still searched whole; it is never skipped while the search reports a complete result."""
    long_title = "Synthetic long title " + "x" * 260 + " needlemarker"  # 300 characters, within the search's byte bound
    source, archive = tmp_path / "long.sqlite", tmp_path / "long.atlasvault"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY, title TEXT, body TEXT)")
        db.execute("INSERT INTO notes VALUES(1, 'Short', 'body')")
        db.execute("INSERT INTO notes VALUES(2, ?, 'body')", (long_title,))
    digest = str(legacy_vault.seal_legacy_vault(source, archive, PHRASE)["database_sha256"])
    report = legacy_vault.search_legacy_vault_titles(archive, PHRASE, "notes", "needlemarker", reviewed_digest=digest)
    assert report["partial"] is False
    assert report["found"] == [{"row": 2, "offset": 0, "label": long_title}]
