"""Reviewer ledger items that are not covered by the per-module suites (synthetic data only).

Each test reproduces one open reviewer item; the item's citation is in its docstring.
"""

import base64
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, "tests")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
from test_planner import _run, _world
from test_skill_loop import _script

from atlas_core.intelligence import RuntimeFailure


def test_service_planner_runtime_failure_still_reads_every_source(tmp_path):
    """ledger L6 (service.py _step / _plan): a RuntimeFailure from the planning call must make the plan optional, as ModelUnavailable does,
    so the reads still run with the owner's question. Before the fix the failure became a crash, retried, then needs_attention with no searches."""
    world, core, _, searched = _world(tmp_path, "unused")
    try:
        model = core.service._model
        inner = model.generate

        def generate(token, context, now):
            if context.purpose == "plan":
                raise RuntimeFailure("inference_failed")
            return inner(token, context, now)

        model.generate = generate
        record = _run(world, core)
        assert record["state"] != "failed", record
        assert {source for source, _ in searched} >= {"documents", "notes"}
    finally:
        world.close()


def test_service_skill_search_that_hits_its_limit_downgrades_the_answer_coverage(tmp_path):
    """ledger L11 (service.py _skill_search): a search-sources call the model makes inside a draft drops the retriever's capped_types. A search
    that hit its result limit must mark its source partial in the coverage the answer is made under, as the first search does."""
    world, core, _, _searched = _world(tmp_path, "not json")
    try:
        retriever = core.service._d.retriever
        real = retriever.search

        def limited(source_type, query):
            retriever.result_limit = 1 if query == "landlord" else None  # only the model's own search hits its limit
            return real(source_type, query)

        retriever.search = limited
        _script(world, core, [{"skill": "search-sources", "args": {"query": "landlord"}}, {"answer": "Landlord notes.", "cite_text": "Landlord notes"}])
        record = _run(world, core)
        assert record["state"] != "failed", record
        out = core.service.answer_v11(record["task_id"])
        assert out["coverage"]["state"] != "complete", out["coverage"]
        assert out["coverage"]["state"] == "partial", out["coverage"]
    finally:
        world.close()


class _Reply:
    def __init__(self, status=200, body=b"{}", read_error=None):
        self.status, self._body, self._read_error = status, body, read_error
        self.headers = {"x-atlas-api-version": "1.1"}

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def read(self):
        if self._read_error is not None:
            raise self._read_error
        return self._body

    def close(self):
        pass


def _client_with(monkeypatch, reply, seen):
    import atlas_client as client_module
    from atlas_client import AtlasClient
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    class FakeConnection:
        def __init__(self, path, timeout):
            self.timeout = timeout

        def request(self, method, target, body=None, headers=None):
            seen.append((method, target, body, dict(headers or {})))

        def getresponse(self):
            return reply

        def close(self):
            pass

    monkeypatch.setattr(client_module, "_Unix", FakeConnection)
    key = Ed25519PrivateKey.generate()
    return AtlasClient(
        "/nonexistent.sock", key, "client-1", clock=lambda: __import__("datetime").datetime(2026, 12, 20, tzinfo=__import__("datetime").UTC)
    ), key


def test_client_consent_nonce_is_the_one_the_signature_covers(monkeypatch):
    """ledger L18 (atlas_client.py enable_sources): the consent request signs one nonce, then the caller's nonce header overwrote it, so the
    signature no longer matched and the website's consent was refused. The header sent must be the nonce that was signed."""
    from atlas_core import identity

    seen = []
    client, key = _client_with(monkeypatch, _Reply(body=b'{"ok": true}'), seen)
    client.enable_sources(["documents"], "nonce-from-website-0001")
    headers = seen[0][3]
    assert headers["x-atlas-nonce"] == "nonce-from-website-0001"
    message = identity.canonical("POST", "/v1/consent", headers["x-atlas-timestamp"], headers["x-atlas-nonce"], seen[0][2], "1.1")
    key.public_key().verify(base64.b64decode(headers["x-atlas-signature"]), message)  # raises if the signature does not cover the sent nonce


def test_client_a_stalled_core_response_is_a_client_error_not_a_timeout(monkeypatch):
    """ledger L42 (atlas_client.py _json): a read that stalls after the headers raised a raw TimeoutError through the website. It must be the
    client's own connection error, as a refused connection is."""
    from atlas_client import ClientError

    seen = []
    client, _ = _client_with(monkeypatch, _Reply(read_error=TimeoutError("stalled")), seen)
    try:
        client.get("/v1/tasks/x")
    except ClientError as error:
        assert error.code == "connection"
    else:
        raise AssertionError("no ClientError")


def test_apple_lost_reply_does_not_claim_nothing_was_changed():
    """ledger L36 (atlas_apple_web.py _notice): a reply the Core never sent may still have made the change; the page must not say nothing changed."""
    import atlas_apple_web as apple_web

    shown = apple_web.add(lambda name, payload: None, "note", {"title": "Trip", "body": "Lisbon"})
    assert "Nothing was changed" not in shown and "may or may not have been made" in shown


def test_apple_list_says_when_more_items_exist_than_it_shows(tmp_path):
    """ledger L55 (atlas_apple_web.py SHOWN): a list cut at 50 items must say so."""
    import atlas_apple_web as apple_web

    docs = tmp_path / "docs"
    (docs / "Apple").mkdir(parents=True)
    blocks = []
    for n in range(apple_web.SHOWN + 1):
        blocks.append(f"BEGIN:VTODO\nUID:x-apple-reminder://5C1E7B2A-{n:04d}\nSUMMARY:Item {n}\nEND:VTODO")
    (docs / "Apple" / "reminders.ics").write_text("\n".join(blocks) + "\n", encoding="utf-8")
    page = apple_web.apple_page(True, "", docs).decode()
    assert page.count("<li>Item ") == apple_web.SHOWN
    assert "Only the first 50 reminders" in page


def test_apple_note_form_limit_admits_the_advertised_text_size():
    """ledger L56 (atlas_apple_web.py MAX_TEXT): the page advertises MAX_TEXT characters, so the form must be able to carry that much
    (up to 4 bytes a character, percent-encoded) instead of the website's 4,096-byte default."""
    import atlas_apple_web as apple_web

    assert apple_web.MAX_FORM_BYTES >= apple_web.MAX_TEXT * 4 * 3


def test_search_a_pdf_with_an_image_only_page_is_reported_incomplete(tmp_path, monkeypatch):
    """ledger L27 (atlas_search.py _pdf_units): a page with no text layer was dropped silently, so a no-match looked complete."""
    import atlas_search

    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "mixed.pdf").write_bytes(b"%PDF-1.4 synthetic")
    monkeypatch.setattr(atlas_search, "_pdf_pages", lambda path: ["Rent is due on the first.", ""])
    result = atlas_search.search(folder, "rent")
    assert result.state == "partial" and result.unreadable == ["mixed.pdf"]
    assert [hit.excerpt for hit in result.hits] == ["Rent is due on the first."]


def test_search_one_unreadable_file_does_not_abort_the_folder_search(tmp_path, monkeypatch):
    """ledger L28 (atlas_search.py _text_units): a file the account cannot read (PermissionError) aborted the whole search."""
    import pathlib

    import atlas_search

    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "locked.txt").write_text("rent locked", encoding="utf-8")
    (folder / "open.txt").write_text("rent open", encoding="utf-8")
    real = pathlib.Path.read_bytes

    def read_bytes(self):
        if self.name == "locked.txt":
            raise PermissionError("denied")
        return real(self)

    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    result = atlas_search.search(folder, "rent")
    assert result.unreadable == ["locked.txt"] and [hit.file for hit in result.hits] == ["open.txt"]
    assert result.state == "partial"


def test_core_setup_a_refused_enrolment_starts_the_website_without_the_core(tmp_path, monkeypatch):
    """ledger L19 (atlas_core_setup.py run): a refused enrolment raised ClientError, which run() did not catch, so the promised
    website-only fallback never started."""
    import atlas_core_setup
    from atlas_client import ClientError

    def refused(*_args, **_kwargs):
        raise ClientError("forbidden", "The Core refused the enrolment.")

    started = []
    monkeypatch.setattr(atlas_core_setup, "setup", refused)
    monkeypatch.setattr(atlas_core_setup.subprocess, "call", lambda argv, **_kw: started.append(argv) or 0)
    code = atlas_core_setup.run(sys.executable, tmp_path / "core-data", ["--port", "0"])
    assert code == 0 and started and "--core-socket" not in started[0]


def test_travel_duplicate_option_ids_are_not_sent_to_the_core():
    """ledger L32 (atlas_travel_web.py request_from_form): a repeated option id passed form validation, the Core's comparator refused it with
    CoreError, and the request ended. Such a form is not a valid comparison and is never sent."""
    import atlas_travel_web as travel

    form = {"currency": "eur", "budget_minor": "100000", "id1": "hotel", "id2": "hotel", "route_minor1": "100", "route_minor2": "200"}
    assert travel.request_from_form(form) is None
    form["id2"] = "train"
    assert travel.request_from_form(form) is not None


def test_shell_privacy_line_does_not_claim_provider_searches_stay_local():
    """ledger L58 (atlas_shell.py open_shell): every page, including Gmail, said everything stays on this computer while provider
    searches are sent to the provider."""
    import atlas_shell

    html = atlas_shell.open_shell("mail")
    assert "Everything here stays on this computer" not in html
    assert "Provider searches, such as Gmail, are sent to that provider." in html


def test_voice_recording_input_has_an_accessible_name():
    """ledger L60 (atlas_voice_web.py voice_page): the file input had no accessible name."""
    import atlas_voice_web

    class Speech:
        def listen(self, audio):
            return {"status": "needs_review"}

    page = atlas_voice_web.voice_page(Speech()).decode()
    assert "type='file' id='clip'" in page and "aria-label='Recording to read (WAV file)'" in page


def test_photo_thumbnail_refuses_a_symlink_even_inside_the_folder(tmp_path):
    """ledger L50 (atlas_photos.py thumbnail): the link check ran on the resolved path, so a link to a photo inside the folder was followed."""
    import atlas_photos

    folder = tmp_path / "photos"
    folder.mkdir()
    (folder / "real.jpg").write_bytes(b"not really an image")
    (folder / "alias.jpg").symlink_to(folder / "real.jpg")
    try:
        atlas_photos.thumbnail(folder, "alias.jpg")
    except ValueError:
        return
    raise AssertionError("a symlink thumbnail was produced")


def test_photo_snapshot_is_newest_first_so_a_capped_read_keeps_the_latest(tmp_path):
    """ledger L25 (photo_index.py metadata_snapshot): the snapshot came back in table order and app.py cuts it at its input limit, so a capped
    timeline could keep older photos and drop newer ones. The snapshot is ordered newest first before any cut."""
    import sqlite3
    import threading
    from types import SimpleNamespace

    from atlas_core.photo_index import PhotoIndex

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE photos (id TEXT, kind TEXT, taken TEXT, captured TEXT, details TEXT)")
    stamps = {"march": "2026-03-05T10:00:00+00:00", "january": "2026-01-05T10:00:00+00:00", "may": "2026-05-05T10:00:00+00:00"}
    for name, stamp in stamps.items():
        conn.execute("INSERT INTO photos VALUES (?, 'photo', ?, NULL, '{}')", (name, stamp))
    fake = SimpleNamespace(_lock=threading.Lock(), _conn=conn, source_type="photos")
    ordered = [record.record_id for record in PhotoIndex.metadata_snapshot(fake)]
    assert ordered == ["may", "march", "january"]


def test_photo_scan_yields_to_a_foreground_request_and_writes_nothing(tmp_path):
    """ledger L31 (photo_index.py run): run() accepted yield_to and never called it, so reads continued during foreground demand."""
    from atlas_core.photo_index import PhotoIndex

    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.jpg").write_bytes(b"synthetic")
    idx = PhotoIndex(tmp_path / "photos.db", "k" * 64, photos, "photos", access=SimpleAccess())
    assert idx.run(yield_to=lambda: True) == {}
    assert idx.coverage()["total"] == 0 and idx.coverage()["scan_complete"] is False


def test_photo_pause_is_cleared_by_a_finished_scan(tmp_path):
    """ledger L30 (photo_index.py run): a pressure pause stayed displayed after a valid scan had resumed and finished."""
    from atlas_core.photo_index import PhotoIndex

    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.jpg").write_bytes(b"synthetic")
    idx = PhotoIndex(tmp_path / "photos.db", "k" * 64, photos, "photos", access=SimpleAccess())
    idx.pause_growth("disk_pressure")
    idx.request_scan()
    idx.run()
    assert idx.coverage()["paused"] is None and idx.coverage()["complete"] is True


class SimpleAccess:
    def permitted(self, source_type):
        return True


def test_a_photo_scan_cut_at_the_read_bound_is_not_complete_and_removes_nothing(tmp_path, monkeypatch):
    """ledger L29 (photo_index.py run / photo_folder.py read_entries): a folder cut at MAX_FILES was reported as a complete scan, and photos
    beyond the cut were treated as removed. A cut scan is incomplete and removes no rows."""
    import atlas_core.photo_folder as photo_folder
    import atlas_core.photo_index as photo_index
    from atlas_core.photo_index import PhotoIndex

    photos = tmp_path / "photos"
    photos.mkdir()
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        (photos / name).write_bytes(name.encode())
    idx = PhotoIndex(tmp_path / "photos.db", "k" * 64, photos, "photos", access=SimpleAccess())
    idx.run()
    assert idx.coverage()["total"] == 3 and idx.coverage()["complete"] is True
    monkeypatch.setattr(photo_folder, "MAX_FILES", 2)
    monkeypatch.setattr(photo_index, "MAX_FILES", 2)
    idx.request_scan()
    idx.run()
    assert idx.coverage()["total"] == 3, "rows beyond the cut were removed"
    assert idx.coverage()["complete"] is False


def test_an_unscanned_photo_is_not_counted_as_low_detail(tmp_path):
    """ledger L49 (atlas_index.py Record.soft): a photo with no saved sharpness got 0.0 and was counted as measured low detail."""
    import atlas_index
    from atlas_photos import Photo

    folder = tmp_path / "library"
    folder.mkdir()
    photo = Photo(file="new.jpg", taken="2026-01-01", source="file", kind="jpeg", size_bytes=9, album="", place="", digest="d" * 64)
    record = atlas_index.build_records(folder, [photo])[0]
    assert record.sharpness is None and record.soft is False


def test_has_attachments_filter_needs_an_attachment_part_not_any_raw_bytes():
    """ledger L47 (mail_search.py _passes): any raw MIME bytes counted as an attachment, so a body-only message matched 'has attachments'."""
    from atlas_core import mail_search

    body_only = b"From: a@example.test\r\nSubject: hi\r\nContent-Type: text/plain\r\n\r\nNo attachment here.\r\n"
    with_file = (
        b"From: a@example.test\r\nSubject: hi\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\n"
        b'Content-Type: text/plain\r\n\r\nSee the file.\r\n--b\r\nContent-Type: text/csv; name="r.csv"\r\n'
        b'Content-Disposition: attachment; filename="r.csv"\r\n\r\na,b\r\n--b--\r\n'
    )
    filters = mail_search.Filters(with_attachments=True)
    assert mail_search._passes({"id": "1", "date": "2026-01-01", "raw": body_only}, filters) is False
    assert mail_search._passes({"id": "2", "date": "2026-01-01", "raw": with_file}, filters) is True


def test_an_unknown_attachment_charset_is_reported_unreadable_not_raised():
    """ledger L48 (mail_search.py extract): an attachment with an unknown charset raised LookupError and aborted the search."""
    from atlas_core import mail_search

    raw = (
        b"From: a@example.test\r\nSubject: hi\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\n"
        b'Content-Type: text/plain; charset=x-no-such-charset; name="n.txt"\r\nContent-Disposition: attachment; filename="n.txt"\r\n\r\nrent\r\n--b--\r\n'
    )
    parts = mail_search.extract(raw)
    assert [(p.name, p.status, p.reason) for p in parts] == [("n.txt", "not_searched", "unreadable")]


def test_malformed_listing_placeholder_cannot_be_a_valid_provider_message_id():
    """ledger L67 (mail.py _note_malformed): the placeholder 'malformed-listing-0' is a valid message identity, so INSERT OR REPLACE could
    overwrite a real message with the same id. The placeholder must fail the identity pattern."""
    from atlas_core import mail

    for ordinal in range(3):
        placeholder = f"malformed:listing:{ordinal}"
        assert mail._ID.fullmatch(placeholder) is None
    assert mail._ID.fullmatch("malformed-listing-0") is not None  # the old value was a valid identity


def test_cache_save_does_not_write_through_a_planted_temporary_link(tmp_path):
    """ledger L51 (atlas_cache_box.py save_json): the stale temporary file is removed and the new one is created exclusively without
    following links, so a link planted at the temporary name cannot redirect the write outside the cache."""
    import atlas_cache_box as box

    box.activate(bytes(range(32)))
    cache = tmp_path / ".atlas-cache"
    cache.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    (cache / "photos.tmp").symlink_to(outside)
    box.save_json(cache / "photos.json", "photos", {"a": 1})
    assert outside.read_text(encoding="utf-8") == "keep"
    assert box.load_json(cache / "photos.json", "photos") == {"a": 1}


def test_an_uncertain_spoken_weekday_needs_confirmation():
    """ledger L61 (speech.py _MATTERS): an uncertain 'Tuesday' (0.60) did not need confirmation; only digits and currency counted as material."""
    from atlas_core.speech import SpeechInput

    class Recogniser:
        on_device = True

        def transcribe(self, audio):
            return [{"text": "meet on Tuesday", "confidence": 0.6}]

    answer = SpeechInput(Recogniser()).listen(b"synthetic-wav")
    assert answer["status"] == "needs_review" and answer.get("confirm"), answer


def test_the_planning_prompt_names_the_sources_the_owner_allows():
    """ledger L5 (mlx_runtime.py build_prompt): the planning prompt did not name the permitted sources, so a real model guessed names and the
    plan was rejected wholesale. The prompt must list exactly the permitted source names."""
    from types import SimpleNamespace

    from atlas_core import mlx_runtime
    from atlas_core.gate import ContextBuilder

    token = SimpleNamespace(permitted=frozenset({"mail", "documents"}), permit_id="permit-1")
    context = ContextBuilder(labels=None).build(token, "what did the rent cost?", [], _NOW, purpose="plan")
    prompt = mlx_runtime.build_prompt(context)
    assert "Sources the owner allows: documents, mail" in prompt
    assert "QUESTION: what did the rent cost?" in prompt


_NOW = datetime(2026, 12, 20, tzinfo=UTC)


def test_health_page_names_the_latest_reading_source_and_labels_bases_as_basis():
    """ledger L34 (atlas_health_web.py _measure_row): the bases column was headed 'Sources' and the reading's own source was never shown."""
    import atlas_health_web

    summary = {
        "state": "ready",
        "reading_count": 1,
        "measures": [
            {
                "measure": "weight",
                "unit": "kg",
                "count": 1,
                "latest": {"date": "2026-12-01", "value": "70", "basis": "scale", "source": "owner_csv"},
                "minimum": "70",
                "maximum": "70",
                "average": "70",
                "bases": ["scale"],
            }
        ],
    }
    page = atlas_health_web.health_page(summary).decode()
    assert "<th>Basis</th>" in page and "<th>Sources</th>" not in page
    assert "owner_csv" in page


def test_a_reminder_with_a_due_date_is_refused_not_reported_done_without_one():
    """ledger (apple_actions.py reminders.create): 'due' was accepted, then ignored by the handler and the driver, and the action reported done."""
    from atlas_core.actions import ActionGateway
    from atlas_core.apple_actions import register_apple_actions

    class Apple:
        def __init__(self):
            self.created = []

        def reminder_create(self, list_name, title, notes):
            self.created.append(title)
            return "x-apple-reminder://1"

    apple = Apple()
    gateway = ActionGateway()
    register_apple_actions(gateway, apple)
    outcome = gateway.propose("apple_reminders.create", {"title": "Renew passport", "due": "2026-12-30"}, origin="owner_request", idempotency_key="due-1")
    assert outcome.status != "done" and apple.created == []


def test_a_failed_apple_create_is_not_repeated_by_a_same_key_retry():
    """ledger L39 (apple_actions.py registration): Apple actions were registered without outside_store, so a handler that failed after its
    external effect forgot the intent and a retry with the same key ran the effect again."""
    from atlas_core.actions import ActionGateway
    from atlas_core.apple_actions import register_apple_actions

    class Apple:
        def __init__(self):
            self.calls = 0

        def reminder_create(self, list_name, title, notes):
            self.calls += 1
            raise RuntimeError("osascript lost its reply")

    apple = Apple()
    gateway = ActionGateway()
    register_apple_actions(gateway, apple)
    first = gateway.propose("apple_reminders.create", {"title": "Renew passport"}, origin="owner_request", idempotency_key="same-1")
    second = gateway.propose("apple_reminders.create", {"title": "Renew passport"}, origin="owner_request", idempotency_key="same-1")
    assert first.status != "done" and second.status != "done"
    assert apple.calls == 1, "the same-key retry ran the Apple effect again"


def test_undo_of_a_note_append_does_not_erase_a_later_owner_edit():
    """ledger (apple_actions.py notes.append undo): the undo restored the whole prior body without checking the note still held the text the
    append wrote, so an owner's later edit was erased. Such an undo is refused; an undo of an unchanged note still restores it."""
    from atlas_core.actions import ActionGateway
    from atlas_core.apple_actions import register_apple_actions

    class Notes:
        def __init__(self):
            self.bodies = {"n1": "first line"}

        def note_body(self, item_id):
            return self.bodies[item_id]

        def note_set_body(self, item_id, body):
            self.bodies[item_id] = body

    notes = Notes()
    gateway = ActionGateway()
    register_apple_actions(gateway, notes)
    done = gateway.propose("apple_notes.append", {"id": "n1", "text": "second"}, origin="owner_request", idempotency_key="app-1")
    assert done.status == "done" and notes.bodies["n1"] == "first line\nsecond"
    notes.bodies["n1"] = "first line\nsecond\nowner's later edit"
    refused = gateway.undo(done.action_id)
    assert refused.status != "done" and notes.bodies["n1"] == "first line\nsecond\nowner's later edit"
    notes.bodies["n1"] = "first line\nsecond"
    assert gateway.undo(done.action_id).status in {"done", "undone"} and notes.bodies["n1"] == "first line"


def test_mail_connect_page_without_a_core_link_is_not_a_server_error():
    """Found while adding /mail/connect to the accessibility audit: the page called connect.status on a missing Core link and answered 500."""
    import atlas_mail_connect_web as connect_web

    page = connect_web.connect_page(None).decode()
    assert "Connect Gmail" in page
    assert connect_web.start(None, {"client_id": "123-abc.apps.googleusercontent.com"})[0] == ""
