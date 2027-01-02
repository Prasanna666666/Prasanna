"""Normal owner workflow through the visual review forms, then the independent offline reader."""

from __future__ import annotations

import base64
from html.parser import HTMLParser
from pathlib import Path

import atlas_emergency_web as web
import pytest

from atlas_core.emergency_packet import read_packet


class Page(HTMLParser):
    def __init__(self, reply: web.Reply) -> None:
        super().__init__()
        self.forms: dict[str, dict[str, str]] = {}
        self.action: str | None = None
        self.code = ""
        self.snapshot = ""
        self.editor = ""
        self.section: str | None = None
        self.feed(reply.body.decode())

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "form":
            self.action = values.get("action")
            if self.action:
                self.forms[self.action] = {}
        elif tag == "input" and self.action and values.get("type") == "hidden":
            self.forms[self.action][values["name"]] = values["value"]
        elif tag == "code" and values.get("class") == "code":
            self.section = "code"
        elif tag == "div" and values.get("class") == "snapshot":
            self.section = "snapshot"
        elif tag == "textarea" and values.get("name") == "instructions":
            self.section = "editor"

    def handle_endtag(self, tag):
        if tag == "form":
            self.action = None
        elif (tag, self.section) in {("code", "code"), ("div", "snapshot"), ("textarea", "editor")}:
            self.section = None

    def handle_data(self, data):
        if self.section is not None:
            setattr(self, self.section, getattr(self, self.section) + data)

    def form(self, action):
        assert action in self.forms
        return dict(self.forms[action])


NOTE = "\nIf I cannot be reached, call café support.\nUse <example> as written.\n"


def _review(workflow: web.Workflow, note: str = NOTE) -> Page:
    editor = Page(web.page())
    assert web.REVIEW in editor.forms
    return Page(web.handle(web.REVIEW, {**editor.form(web.REVIEW), "instructions": note}, workflow))


def test_owner_reviews_creates_and_downloads_the_exact_encrypted_snapshot(tmp_path: Path):
    workflow = web.Workflow()
    preview = _review(workflow, NOTE.replace("\n", "\r\n"))
    assert preview.snapshot == NOTE
    assert not preview.code
    assert web.DOWNLOAD not in preview.forms
    # Export uses only the issued review token, not a resubmitted/changed instruction.
    exported = Page(web.handle(web.EXPORT, {**preview.form(web.EXPORT), "instructions": "different"}, workflow))
    assert exported.code and len(exported.code) == 44
    assert not exported.snapshot and web.EXPORT not in exported.forms
    assert web.handle(web.EXPORT, preview.form(web.EXPORT), workflow).status == 409
    final = web.handle(web.DOWNLOAD, exported.form(web.DOWNLOAD), workflow)
    assert final.kind == "application/octet-stream"
    assert final.headers["Content-Disposition"] == 'attachment; filename="emergency.atlasemergency"'
    assert NOTE.encode() not in final.body and exported.code.encode() not in final.body
    assert list(tmp_path.iterdir()) == []  # the owner chooses where to save; Atlas did not write or send
    file = tmp_path / web.FILENAME
    file.write_bytes(final.body)
    assert read_packet(file, exported.code) == NOTE
    assert web.handle(web.DOWNLOAD, exported.form(web.DOWNLOAD), workflow).status == 409
    assert exported.code.encode() not in repr(workflow).encode()


def test_cancel_edit_and_replacement_invalidate_the_old_review():
    workflow = web.Workflow()
    preview = _review(workflow)
    edit = Page(web.handle(web.EDIT, preview.form(web.EDIT), workflow))
    # HTML textarea syntax discards its first newline; the additional one preserves the note's own leading newline.
    assert edit.editor == "\n" + NOTE
    assert web.handle(web.EXPORT, preview.form(web.EXPORT), workflow).status == 409
    new = Page(web.handle(web.REVIEW, {"instructions": "Revised instructions."}, workflow))
    assert new.snapshot == "Revised instructions."
    replacement = _review(workflow, "A later review.")
    assert web.handle(web.EXPORT, new.form(web.EXPORT), workflow).status == 409
    assert web.handle(web.CANCEL, replacement.form(web.CANCEL), workflow).status == 200
    assert web.handle(web.EXPORT, replacement.form(web.EXPORT), workflow).status == 409


def test_discard_download_does_not_create_another_code():
    workflow = web.Workflow()
    preview = _review(workflow)
    exported = Page(web.handle(web.EXPORT, preview.form(web.EXPORT), workflow))
    discarded = web.handle(web.CANCEL, exported.form(web.CANCEL), workflow)
    assert discarded.status == 200
    assert exported.code.encode() not in discarded.body
    assert web.handle(web.DOWNLOAD, exported.form(web.DOWNLOAD), workflow).status == 409


def test_reviews_and_downloads_expire_and_do_not_cross_workflows():
    now = [0.0]
    workflow = web.Workflow(clock=lambda: now[0])
    other = web.Workflow(clock=lambda: now[0])
    preview = _review(workflow)
    assert web.handle(web.EXPORT, preview.form(web.EXPORT), other).status == 409
    now[0] += web.REVIEW_TTL
    assert web.handle(web.EXPORT, preview.form(web.EXPORT), workflow).status == 409
    preview = _review(workflow)
    exported = Page(web.handle(web.EXPORT, preview.form(web.EXPORT), workflow))
    now[0] += web.REVIEW_TTL
    assert web.handle(web.DOWNLOAD, exported.form(web.DOWNLOAD), workflow).status == 409


@pytest.mark.parametrize("note", ["", " ", "é" * 8193, "\x1b[2J"])
def test_empty_oversized_or_unsuitable_text_never_has_a_review_or_code(note):
    workflow = web.Workflow()
    result = web.handle(web.REVIEW, {"instructions": note}, workflow)
    assert result.status == 400
    parsed = Page(result)
    assert web.EXPORT not in parsed.forms and not parsed.code


def test_preview_is_escaped_and_unreviewed_export_is_refused():
    workflow = web.Workflow()
    note = "Text <b>not markup</b>."
    reply = web.handle(web.REVIEW, {"instructions": note}, workflow)
    assert b"<b>not markup</b>" not in reply.body
    assert Page(reply).snapshot == note
    assert web.handle(web.EXPORT, {"instructions": note}, workflow).status == 409


def test_exported_packet_uses_existing_reader_and_wrong_code_discloses_nothing(tmp_path: Path):
    workflow = web.Workflow()
    preview = _review(workflow)
    exported = Page(web.handle(web.EXPORT, preview.form(web.EXPORT), workflow))
    file = tmp_path / web.FILENAME
    file.write_bytes(web.handle(web.DOWNLOAD, exported.form(web.DOWNLOAD), workflow).body)
    with pytest.raises(ValueError) as error:
        read_packet(file, base64.b64encode(bytes(32)).decode())
    assert NOTE not in str(error.value)
    assert read_packet(file, exported.code) == NOTE


def test_multilingual_note_remains_exact_in_review_download_and_offline_reader(tmp_path: Path):
    note = "فارسی: می\u200cروم\nಕನ್ನಡ: ಕ್\u200dಷ\nFamily: 👩\u200d👧\n"
    workflow = web.Workflow()
    preview = _review(workflow, note)
    assert preview.snapshot == note
    exported = Page(web.handle(web.EXPORT, preview.form(web.EXPORT), workflow))
    downloaded = web.handle(web.DOWNLOAD, exported.form(web.DOWNLOAD), workflow)
    destination = tmp_path / web.FILENAME
    destination.write_bytes(downloaded.body)
    assert note.encode() not in downloaded.body
    assert read_packet(destination, exported.code) == note
