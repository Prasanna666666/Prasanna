"""Review round 11 on the local website (PR #8 comments 7991169126 and 7990267620): UC-013 voice lands in the chat composer, UC-009 stop
control and completed/remaining work on the task block, UC-L03 document queue and coverage on Home, DOC-02 upload pinned to its folder.
Synthetic data only: a fake on-device recogniser, fake Core links and temporary folders."""

import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import atlas_chat_web as chat_web
import atlas_home_web as home_web
import atlas_voice_web as voice_web
import atlas_web
from atlas_web import COOKIE, Handler, Site

from atlas_core.speech import SpeechInput

AUDIO = b"RIFF synthetic wav bytes"


class FakeOnDevice:
    on_device = True

    def __init__(self, segments):
        self._segments = segments

    def transcribe(self, audio):
        return self._segments


class FakeLink:
    """A Core stand-in: one task record, no answer and no found passages, and every POST recorded."""

    def __init__(self, record):
        self.record = record
        self.posts = []

    def task(self, task_id, part):
        return self.record if part == "" else None

    def post(self, path, body):
        self.posts.append((path, body))
        return {"task_id": self.record["task_id"], "state": "cancelled"}


# UC-013: confirmed speech lands in an editable composer on Home and continues into chat


def test_an_accepted_clip_goes_to_the_home_composer_not_to_raw_json():
    speech = SpeechInput(FakeOnDevice([{"text": "pay the bill", "confidence": 0.95}]))
    _, answer = voice_web.listen(speech, AUDIO)
    location = voice_web.review_location(speech, {"draft_id": answer["draft_id"]})
    assert location is not None and location.startswith("/home?")
    assert parse_qs(urlsplit(location).query) == {"draft": ["pay the bill"]}


def test_a_refused_acceptance_has_no_composer_location():
    speech = SpeechInput(FakeOnDevice([{"text": "250", "confidence": 0.4}]))
    _, answer = voice_web.listen(speech, AUDIO)
    assert voice_web.review_location(speech, {"draft_id": answer["draft_id"]}) is None
    assert speech.pending() == 1


def test_home_puts_the_accepted_text_in_an_editable_question_box_escaped():
    page = home_web.home_page(SimpleNamespace(core_link=None), draft="pay <b>250</b>").decode()
    assert "name='q'" in page and "value='pay &lt;b&gt;250&lt;/b&gt;'" in page
    assert "<b>250</b>" not in page


# UC-009: stop at a safe boundary and report completed and remaining work on the task page


def test_the_progress_of_a_task_lists_completed_and_remaining_steps():
    from atlas_core.tasks import progress

    assert progress("retrieved") == {"completed": ["policy_checked", "retrieved"], "remaining": ["drafted", "verified"]}
    assert progress("none") == {"completed": [], "remaining": ["policy_checked", "retrieved", "drafted", "verified"]}
    assert progress("verified") == {"completed": ["policy_checked", "retrieved", "drafted", "verified"], "remaining": []}


def test_a_running_task_block_has_a_stop_control_and_what_is_done_and_left():
    link = FakeLink({"task_id": "task-abc12345", "state": "running", "checkpoint_step": "retrieved"})
    html = chat_web.block(link, "task-abc12345", page="/home?task=task-abc12345")
    assert "action='/chat/stop'" in html and "name='task' value='task-abc12345'" in html
    assert "data-state='running'" in html  # what is done so far arrives live as the steps Atlas took; the finished record lists the rest


def test_a_finished_task_block_reports_completed_and_remaining_work():
    link = FakeLink({"task_id": "task-abc12345", "state": "cancelled", "checkpoint_step": "policy_checked", "terminal_reason": "cancelled"})
    html = chat_web.block(link, "task-abc12345", page="/home?task=task-abc12345")
    assert "Done so far: policy checked" in html and "Still to do: retrieved, drafted, verified" in html
    assert "action='/chat/stop'" not in html


def test_stop_asks_the_core_to_cancel_the_task_and_refuses_a_bad_id():
    link = FakeLink({"task_id": "task-abc12345", "state": "running", "checkpoint_step": "none"})
    assert chat_web.stop(link, "task-abc12345") is True
    assert link.posts == [("/v1/tasks/task-abc12345/cancel", {})]
    assert chat_web.stop(link, "../../etc") is False
    assert len(link.posts) == 1


# UC-L03: Home shows the document queue and the coverage status


def test_home_shows_the_document_queue_and_the_coverage_per_source():
    status = {
        "state": "building",
        "indexed": 3,
        "total": 10,
        "newest_indexed": None,
        "failed": [],
        "paused": None,
        "sources": [{"source_type": "documents", "state": "building", "indexed": 3, "total": 10, "pending": 7, "newest_indexed": None}],
    }
    html = atlas_web.index_panel(status, {"files": [], "truncated": False})
    assert "Document queue" in html and "Waiting: 7" in html and "Indexed: 3 of 10" in html
    assert "documents: building, 3 of 10 indexed, 7 waiting" in html


# DOC-02: an upload stays in the folder that was chosen, even if the path changes


@pytest.fixture
def server(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    site = Site(docs, save_topics=False)
    Handler.site = site
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], site, tmp_path
    httpd.shutdown()
    httpd.server_close()
    site.close()


def post(port, path, cookie, body):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", path, body=body, headers={"Host": "127.0.0.1", "Cookie": f"{COOKIE}={cookie}", "Content-Length": str(len(body))})
    response = conn.getresponse()
    response.read()
    conn.close()
    return response.status


def test_a_valid_upload_lands_in_the_chosen_folder(server):
    port, site, tmp = server
    assert post(port, "/upload?name=lease.txt", site.token, b"synthetic lease") == 200
    assert (tmp / "docs" / "lease.txt").read_bytes() == b"synthetic lease"


def test_an_invalid_name_or_empty_upload_is_refused_and_writes_nothing(server):
    port, site, tmp = server
    assert post(port, "/upload?name=evil.exe", site.token, b"x") == 400
    assert post(port, "/upload?name=empty.txt", site.token, b"") == 413
    assert sorted(p.name for p in (tmp / "docs").iterdir()) == []


def test_the_folder_moved_to_a_link_is_refused_and_nothing_is_written_outside(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    site = Site(docs, save_topics=False)
    outside = tmp_path / "outside"
    outside.mkdir()
    docs.rename(tmp_path / "docs-moved")
    (tmp_path / "docs").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        site.add("new.txt", b"synthetic")
    assert list(outside.iterdir()) == []
    site.close()


def test_a_link_planted_at_the_file_name_is_refused_and_its_target_is_untouched(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"original")
    (docs / "plant.txt").symlink_to(outside)
    site = Site(docs, save_topics=False)
    with pytest.raises(OSError):
        site.add("plant.txt", b"overwritten")
    assert outside.read_bytes() == b"original"
    site.close()


def test_an_upload_after_the_folder_moves_is_refused_with_a_conflict_and_nothing_is_written_outside(server):
    port, site, tmp = server
    outside = tmp / "outside"
    outside.mkdir()
    (tmp / "docs").rename(tmp / "docs-moved")
    (tmp / "docs").symlink_to(outside, target_is_directory=True)
    status = post(port, "/upload?name=after.txt", site.token, b"synthetic")
    assert status == 409
    assert list(outside.iterdir()) == []


# Coordinator request (link agent): show the file name of each citation and hit, and cut an excerpt only when the Core says it was cut


def test_found_passages_show_the_file_name_and_a_full_excerpt_is_not_marked_as_cut():
    found = {
        "state": "results",
        "results": [{"source_type": "documents", "title": "Lease", "file_name": "lease-2026.txt", "excerpt": "x" * 300, "excerpt_cut": False, "locator": None}],
        "coverage": [],
    }
    assert "Lease" in chat_web._found(found) and "lease-2026.txt" not in chat_web._found(found)  # the title; the file name is in the folded record
    html = chat_web._found_notes(found)
    assert "lease-2026.txt" in html
    assert chat_web.EXCERPT_CUT not in html


def test_a_cut_excerpt_is_marked_only_when_the_core_says_it_was_cut():
    found = {
        "state": "results",
        "results": [{"source_type": "documents", "title": "Lease", "file_name": "lease.txt", "excerpt": "y" * 40, "excerpt_cut": True, "locator": None}],
        "coverage": [],
    }
    assert chat_web.EXCERPT_CUT in chat_web._found_notes(found)


def test_citations_show_the_file_name_of_their_source():
    answer = {"answer": "The rent is 900.", "citations": [{"quote": "rent 900", "file_name": "lease.txt", "evidence": {"locator": None}}]}
    assert "lease.txt" in chat_web._citations(answer)


# DOC-02: the owner's upload control on Settings (multipart), with the same rules as /upload


def _multipart(filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = "atlasboundary"
    body = (
        (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return body, f"multipart/form-data; boundary={boundary}"


def _post_form(port, path, cookie, body, content_type):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request(
        "POST", path, body=body, headers={"Host": "127.0.0.1", "Cookie": f"{COOKIE}={cookie}", "Content-Type": content_type, "Content-Length": str(len(body))}
    )
    response = conn.getresponse()
    response.read()
    location = response.getheader("Location")
    conn.close()
    return response.status, location


def test_a_document_added_from_documents_lands_in_the_folder_and_is_reported(server):
    port, site, tmp = server
    body, ctype = _multipart("lease-2026.txt", b"synthetic lease text")
    status, location = _post_form(port, "/documents/upload", site.token, body, ctype)
    assert status == 303 and location.startswith("/documents?") and "lease-2026.txt" in location
    assert (tmp / "docs" / "lease-2026.txt").read_bytes() == b"synthetic lease text"


def test_a_settings_upload_refuses_a_bad_type_and_never_replaces_a_file(server):
    port, site, tmp = server
    body, ctype = _multipart("evil.exe", b"x")
    assert _post_form(port, "/documents/upload", site.token, body, ctype)[0] == 400
    (tmp / "docs" / "keep.txt").write_bytes(b"original")
    body, ctype = _multipart("keep.txt", b"replacement")
    assert _post_form(port, "/documents/upload", site.token, body, ctype)[0] == 409
    assert (tmp / "docs" / "keep.txt").read_bytes() == b"original"


def test_documents_offers_the_upload_control_with_the_allowed_types():
    from atlas_library_web import upload_form

    page = upload_form()
    assert "action='/documents/upload'" in page and "enctype='multipart/form-data'" in page
    assert "accept='.txt,.md,.pdf,.docx'" in page


# UC-035: the bulk preview shows each affected record's before and after value before anything runs


def test_a_bulk_preview_shows_each_record_before_and_after_and_the_rest_is_said():
    from atlas_home_web import PREVIEW_SAMPLE, _bulk_reply

    items = [{"title": f"Dentist {n}", "before": "10:00", "after": "11:00"} for n in range(PREVIEW_SAMPLE + 2)]
    reply = {
        "status": "previewed",
        "code": "",
        "count": len(items),
        "preview_id": "a" * 16,
        "set_digest": "b" * 64,
        "items": items,
        "not_affected": [{"id": "x", "code": "no_change"}],
    }
    html = _bulk_reply(reply)
    assert "Dentist 0</li>" not in html and "Dentist 0: <span>10:00</span> → <strong>11:00</strong>" in html
    assert f"Dentist {PREVIEW_SAMPLE - 1}: " in html and f"Dentist {PREVIEW_SAMPLE}: " not in html
    assert "2 more records are affected and will change too." in html and "1 selected records are left alone." in html
    assert "Run this bulk change" in html


def test_a_bulk_preview_escapes_record_text_and_says_when_nothing_changes():
    from atlas_home_web import _bulk_reply

    reply = {
        "status": "previewed",
        "code": "",
        "count": 1,
        "preview_id": "c" * 16,
        "set_digest": "d" * 64,
        "items": [{"title": "<b>x</b>", "before": "a", "after": "<i>b</i>"}],
        "not_affected": [],
    }
    html = _bulk_reply(reply)
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "&lt;i&gt;b&lt;/i&gt;" in html and "<b>x</b>" not in html
    empty = _bulk_reply({**reply, "count": 0, "items": []})
    assert "No record would change." in empty


def test_settings_backup_card_never_presents_an_integrity_check_as_a_restore_test():
    import atlas_setup_web

    made = "2026-11-23T02:00:00+00:00"
    only = atlas_setup_web._backup_card({"recovery": "integrity_only", "latest_verified_at": made})
    assert "checked for damage only" in only and "restore verified" not in only
    proven = atlas_setup_web._backup_card({"recovery": "restore_verified", "latest_verified_at": made, "restore_verified_at": "2026-11-24T02:00:00+00:00"})
    assert "restore verified" in proven and "2026-11-24" in proven and "damage only" not in proven
    assert "no verified backup" in atlas_setup_web._backup_card({"recovery": "none"})
    assert "unavailable" in atlas_setup_web._backup_card(None)


# DOC-02 (R92 open item): an incomplete multipart body is refused, never saved as a short file


def _settings_upload_stub(body: bytes, declared: int, ctype: str):
    sent = []
    stub = SimpleNamespace(
        headers={"Content-Length": str(declared), "Content-Type": ctype},
        rfile=__import__("io").BytesIO(body),
        site=SimpleNamespace(add=lambda name, data: sent.append((name, data))),
        _send=lambda status, payload, *args, **kwargs: sent.append(("status", status)),
    )
    return stub, sent


def test_a_settings_upload_whose_body_ends_early_is_refused_and_nothing_is_saved():
    body, ctype = _multipart("lease-2026.txt", b"synthetic lease text that is cut short")
    stub, sent = _settings_upload_stub(body[:-20], len(body), ctype)
    atlas_web.Handler._documents_upload(stub)
    assert ("status", 400) in sent
    assert not any(item[0] == "lease-2026.txt" for item in sent if isinstance(item[0], str))
