"""Quarantined review uses two current grants and the exact chosen Mail snapshot."""

from email.message import EmailMessage

import pytest
from conftest import KEY, World
from test_api import Harness
from test_macos import emlx

from atlas_core.access import AllowAll
from atlas_core.attachment_review import ActiveAttachmentReview, AttachmentRefused, SelectedAttachment, SelectedMailReviewPort, bind_review_authority
from atlas_core.macos import EmlxMailbox
from atlas_core.mail import InMemoryMailbox, MailIndex, source_id_for

MESSAGE = {
    "message_id": "test@example.invalid",
    "sender": "owner@example.invalid",
    "date": "2026-12-01T10:00:00Z",
    "subject": "Synthetic invoice",
    "body": "Body stays in the normal index.",
}


def _raw(content: bytes) -> bytes:
    email = EmailMessage()
    email.set_content(MESSAGE["body"])
    email.add_attachment(content, maintype="text", subtype="plain", filename="receipt.txt")
    return email.as_bytes()


class FixtureMailbox(InMemoryMailbox):
    def __init__(self):
        super().__init__([MESSAGE])
        self.raw = _raw(b"Invoice total 470.50.")
        self.attachment_snapshots = 0
        self.on_review = lambda: None

    def attachment_snapshot(self, message_id, listed_version, *, checkpoint):
        assert message_id == MESSAGE["message_id"] and listed_version
        checkpoint()
        self.attachment_snapshots += 1
        self.on_review()
        checkpoint()
        return self.raw


class FixtureAccess(AllowAll):
    active = True
    attachments_active = True

    def permitted(self, source_type):
        return self.attachments_active if source_type == "mail_attachment" else self.active


def test_signed_owner_route_is_off_by_default_and_enabled_only_for_exact_selected_attachment(tmp_path):
    mailbox = FixtureMailbox()
    access = FixtureAccess()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=access)
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    begin, inspect, close = "/v1/mail/attachments/review", "/v1/mail/attachments/preview", "/v1/mail/attachments/close"
    grants = {"mail": "body-generation", "mail_attachment": "attachment-generation"}
    port = SelectedMailReviewPort(
        index, "mail", "mail_attachment", grants.get, lambda observed: {scope for scope, generation in observed.items() if grants.get(scope) == generation}
    )
    try:
        index.scan()
        index.run()
        source_id = source_id_for(MESSAGE["message_id"])
        stored = index.get(source_id)
        assert stored is not None
        request = {"source_id": source_id, "expected_body": stored.version_sha256}
        assert owner.json("POST", begin, request, version="1.1")[0] == 404
        owner.api._selected_attachments = phone.api._selected_attachments = port
        assert owner.json("POST", begin, request, version="1.1", sign=False)[0] == 401
        assert phone.json("POST", begin, request, version="1.1")[0] == 403
        assert owner.json("POST", begin, request, version="1.0")[0] == 404
        assert mailbox.attachment_snapshots == 0
        assert owner.json("POST", begin, request | {"file": "/arbitrary"}, version="1.1")[0] == 400
        status, review = owner.json("POST", begin, request, version="1.1")
        assert status == 200 and review["choices"] == [{"path": [1], "name": "receipt.txt"}]
        assert "470.50" not in repr(review)
        chosen = {"ticket": review["ticket"], "path": [1]}
        assert owner.json("POST", inspect, chosen, version="1.1") == (
            200,
            {"status": "extracted", "name": "receipt.txt", "text": "Invoice total 470.50.", "truncated": False},
        )
        grants["mail_attachment"] = "new-generation"
        assert owner.json("POST", inspect, chosen, version="1.1")[0] == 403
        assert owner.json("POST", close, {"ticket": review["ticket"]}, version="1.1") == (200, {"closed": True})
        assert owner.json("POST", inspect, chosen, version="1.1")[0] == 404
        assert "470.50" not in "\n".join(world.lines)
    finally:
        index.close()
        world.store.close()


def test_review_ticket_is_owner_and_part_bound_expires_and_cannot_survive_closing_the_panel(tmp_path):
    mailbox = FixtureMailbox()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=FixtureAccess())
    now = 100.0
    try:
        index.scan()
        index.run()
        source_id = source_id_for(MESSAGE["message_id"])
        stored = index.get(source_id)
        assert stored is not None
        review = ActiveAttachmentReview(index, clock=lambda: now)
        first = review.begin("owner-a", source_id, stored.version_sha256, lambda: True)
        ticket = first["ticket"]
        assert first["choices"] == [{"path": [1], "name": "receipt.txt"}]
        assert "message_sha256" not in first
        accesses = mailbox.attachment_snapshots
        for owner, token, part in (("owner-b", ticket, (1,)), ("owner-a", "é", (1,)), ("owner-a", ticket, (0,))):
            with pytest.raises(AttachmentRefused, match="attachment_selection_invalid"):
                review.inspect(owner, token, part)
        assert accesses == mailbox.attachment_snapshots
        selected = review.inspect("owner-a", ticket, (1,))
        assert selected.extracted is not None and selected.extracted.text == "Invoice total 470.50."
        second = review.begin("owner-a", source_id, stored.version_sha256, lambda: True)
        with pytest.raises(AttachmentRefused, match="attachment_selection_invalid"):
            review.inspect("owner-a", ticket, (1,))
        now += 180
        with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
            review.inspect("owner-a", second["ticket"], (1,))
        third = review.begin("owner-a", source_id, stored.version_sha256, lambda: True)
        mailbox.on_review = review.clear
        with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
            review.inspect("owner-a", third["ticket"], (1,))
        with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
            review.begin("owner-a", source_id, stored.version_sha256, lambda: True)
    finally:
        index.close()


def test_review_grant_generations_cannot_be_revived_by_a_regrant_or_owner_switch():
    grants = {"mail": "body-generation", "mail_attachment": "attachment-generation"}
    active_owner = True

    def retain(observed):
        return {key for key, stamp in observed.items() if grants.get(key) == stamp}

    current = bind_review_authority("mail", "mail_attachment", grants.get, retain, lambda: active_owner)
    assert current()
    grants["mail_attachment"] = "new-attachment-generation"
    assert not current()
    fresh = bind_review_authority("mail", "mail_attachment", grants.get, retain, lambda: active_owner)
    assert fresh()
    active_owner = False
    assert not fresh()
    with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
        bind_review_authority("mail", "mail", grants.get, retain, lambda: True)


def test_selected_attachment_review_binds_scope_version_and_part_without_indexing_attachment_text(tmp_path):
    mailbox = FixtureMailbox()
    access = FixtureAccess()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=access)
    allowed = True
    try:
        index.scan()
        index.run()
        source_id = source_id_for(MESSAGE["message_id"])
        stored = index.get(source_id)
        assert stored is not None
        assert not list(index.search("mail", "470.50")) and mailbox.attachment_snapshots == 0
        with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
            index.review_attachment_choices(source_id, stored.version_sha256, lambda: False)
        with pytest.raises(AttachmentRefused, match="attachment_message_changed"):
            index.review_attachment_choices(source_id, "a" * 64, lambda: True)
        access.active = False
        with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
            index.review_attachment_choices(source_id, stored.version_sha256, lambda: True)
        assert mailbox.attachment_snapshots == 0
        access.active = True
        access.attachments_active = False
        with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
            index.review_attachment_choices(source_id, stored.version_sha256, lambda: True)
        assert mailbox.attachment_snapshots == 0
        access.attachments_active = True
        report = index.review_attachment_choices(source_id, stored.version_sha256, lambda: allowed)
        assert report["choices"] == [{"path": [1], "name": "receipt.txt"}]
        assert "470.50" not in repr(report)
        selected = SelectedAttachment(report["message_sha256"], (1,))
        found = index.review_attachment(source_id, stored.version_sha256, selected, lambda: allowed)
        assert found.extracted is not None and found.extracted.text == "Invoice total 470.50."
        mailbox.raw = _raw(b"violetattachmentcanary Invoice total 999.00.")  # unchanged body, different attachment
        with pytest.raises(AttachmentRefused, match="attachment_message_changed"):
            index.review_attachment(source_id, stored.version_sha256, selected, lambda: allowed)

        mailbox.on_review = lambda: setattr(access, "attachments_active", False)
        with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
            index.review_attachment_choices(source_id, stored.version_sha256, lambda: allowed)
        assert "470.50" not in index.get(source_id).text and not list(index.search("mail", "violetattachmentcanary"))
        before = mailbox.attachment_snapshots
        access.attachments_active = True
        mailbox.messages[MESSAGE["message_id"]]["body"] = "Message body changed after selection."
        with pytest.raises(AttachmentRefused, match="attachment_message_changed"):
            index.review_attachment_choices(source_id, stored.version_sha256, lambda: allowed)
        assert mailbox.attachment_snapshots == before
    finally:
        index.close()


def test_selected_attachment_review_reads_real_emlx_layout_without_reading_the_plist(tmp_path):
    root = tmp_path / "synthetic-mail"

    def message(value: str) -> bytes:
        note = EmailMessage()
        note["From"] = "owner@example.invalid"
        note["Subject"] = "Selected receipt"
        note["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
        note["Message-ID"] = "<selected@example.invalid>"
        note.set_content("The file is attached.")
        note.add_attachment(value.encode(), maintype="text", subtype="plain", filename="receipt.txt")
        note.set_boundary("atlas-synthetic-seam")
        return note.as_bytes()

    point = root / "Inbox.mbox/Messages/1.emlx"
    stamp = 1_700_000_000
    before = message("Recorded fare 29.50 EUR.")
    emlx(point, before, stamp)
    index = MailIndex(tmp_path / "index.db", KEY, EmlxMailbox(root), "mail", access=FixtureAccess())
    grants = {"mail": "body-generation", "mail_attachment": "attachment-generation"}
    authority = bind_review_authority(
        "mail", "mail_attachment", grants.get, lambda observed: {key for key, stamp in observed.items() if grants.get(key) == stamp}, lambda: True
    )
    try:
        index.scan()
        assert index.run()["complete"]
        source_id = source_id_for("<selected@example.invalid>")
        stored = index.get(source_id)
        assert stored is not None and "29.50" not in stored.text
        review = index.review_attachment_choices(source_id, stored.version_sha256, authority)
        picked = SelectedAttachment(review["message_sha256"], (1,))
        found = index.review_attachment(source_id, stored.version_sha256, picked, authority)
        assert found.extracted is not None and found.extracted.text == "Recorded fare 29.50 EUR."
        assert "<?xml" not in found.extracted.text
        after = message("Recorded fare 49.50 EUR.")
        assert len(after) == len(before)
        emlx(point, after, stamp)  # same size and mtime; a changed MIME part must still be refused
        with pytest.raises(AttachmentRefused, match="attachment_message_changed"):
            index.review_attachment(source_id, stored.version_sha256, picked, authority)
        emlx(point, before, stamp)  # even restoring the exact MIME bytes does not revive withdrawn authority
        grants["mail_attachment"] = "replacement-generation"
        with pytest.raises(AttachmentRefused, match="attachment_permission_changed"):
            index.review_attachment(source_id, stored.version_sha256, picked, authority)
    finally:
        index.close()


@pytest.mark.parametrize(
    ("phase", "cause"),
    [
        ("begin", "body"),
        ("inspect", "attachments"),
        ("inspect", "closed"),
        ("inspect", "expired"),
    ],
)
def test_signed_attachment_reply_discloses_nothing_after_serialization_if_review_loses_current_authority(tmp_path, monkeypatch, phase, cause):
    mailbox = FixtureMailbox()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=FixtureAccess())
    world = World(tmp_path, [])
    owner = Harness(world)
    grants = {"mail": "body-generation", "mail_attachment": "attachment-generation"}
    now = 100.0
    port = SelectedMailReviewPort(
        index,
        "mail",
        "mail_attachment",
        grants.get,
        lambda observed: {scope for scope, generation in observed.items() if grants.get(scope) == generation},
        clock=lambda: now,
    )
    try:
        index.scan()
        index.run()
        source_id = source_id_for(MESSAGE["message_id"])
        stored = index.get(source_id)
        assert stored is not None
        begin, preview = "/v1/mail/attachments/review", "/v1/mail/attachments/preview"
        request = {"source_id": source_id, "expected_body": stored.version_sha256}
        owner.api._selected_attachments = port
        token = ""
        if phase == "inspect":
            status, opened = owner.json("POST", begin, request, version="1.1")
            assert status == 200
            token = opened["ticket"]

        original = owner.api._reply

        def revoke_on_wire(*args, **kwargs):
            nonlocal now
            reply = original(*args, **kwargs)
            schema = "AttachmentReviewChoices" if phase == "begin" else "AttachmentReviewPreview"
            if len(args) > 2 and args[2] == schema:
                if cause == "closed":
                    port._active.clear()
                elif cause == "expired":
                    now += 180
                elif cause == "body":
                    grants["mail"] = "restart-body"
                else:
                    grants["mail_attachment"] = "restart-attachments"
            return reply

        monkeypatch.setattr(owner.api, "_reply", revoke_on_wire)
        route, payload = (begin, request) if phase == "begin" else (preview, {"ticket": token, "path": [1]})
        status, denied = owner.json("POST", route, payload, version="1.1")
        assert status == 403 and denied["code"] == "source_denied"
        assert not {"ticket", "choices", "text", "name"} & denied.keys()
        assert "470.50" not in repr(denied)
    finally:
        index.close()
        world.store.close()


def test_selected_mail_attachment_capability_requires_both_grants_and_an_installed_port(tmp_path):
    mailbox = FixtureMailbox()
    access = FixtureAccess()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=access)
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    endpoint = "/v1/capabilities"
    owner.api._capabilities = phone.api._capabilities = lambda: {"capabilities": []}
    grants = {"mail": "body-generation", "mail_attachment": "attachment-generation"}
    port = SelectedMailReviewPort(
        index, "mail", "mail_attachment", grants.get, lambda observed: {scope for scope, generation in observed.items() if grants.get(scope) == generation}
    )
    try:
        assert owner.json("GET", endpoint, version="1.1") == (200, {"capabilities": []})
        owner.api._selected_attachments = phone.api._selected_attachments = port
        assert owner.json("GET", endpoint, version="1.1") == (
            200,
            {
                "capabilities": [
                    {"id": "selected_mail_attachment_review", "kind": "feature", "state": "available", "asks_first": False},
                    {"id": "selected_mail_attachment_search", "kind": "feature", "state": "available", "asks_first": False},
                    {"id": "mailbox_attachment_search", "kind": "feature", "state": "available", "asks_first": False},
                ]
            },
        )
        assert phone.json("GET", endpoint, version="1.1")[0] == 403
        access.attachments_active = False
        assert owner.json("GET", endpoint, version="1.1") == (200, {"capabilities": []})
        access.attachments_active = True
        del grants["mail_attachment"]
        assert owner.json("GET", endpoint, version="1.1") == (200, {"capabilities": []})
        assert mailbox.attachment_snapshots == 0
    finally:
        index.close()
        world.store.close()


def test_signed_attachment_preview_from_a_versioned_emlx_evidence_never_starts_an_ask_task(tmp_path):
    root = tmp_path / "synthetic-mail"
    point = root / "Inbox.mbox/Messages/1.emlx"
    stamp = 1_700_000_000

    def message(value: str) -> bytes:
        note = EmailMessage()
        note["From"] = "name@example.invalid"
        note["Subject"] = "Selected receipt"
        note["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
        note["Message-ID"] = "<versioned@example.invalid>"
        note.set_content("The attachment shows bodycanaryunchanged.")
        note.add_attachment(value.encode(), maintype="text", subtype="plain", filename="receipt.txt")
        note.set_boundary("atlas-signed-synthetic-seam")
        return note.as_bytes()

    first = message("Selected receipt total 19.40 EUR.")
    emlx(point, first, stamp)
    access = FixtureAccess()
    index = MailIndex(tmp_path / "fixture-mail.db", KEY, EmlxMailbox(root), "mail", access=access)
    world = World(tmp_path, [])
    owner = Harness(world)
    grants = {"mail": "body", "mail_attachment": "attachment"}
    owner.api._selected_attachments = SelectedMailReviewPort(
        index,
        "mail",
        "mail_attachment",
        grants.get,
        lambda observed: {scope for scope, generation in observed.items() if grants.get(scope) == generation},
    )
    try:
        index.scan()
        index.run()
        [cited] = index.search("mail", "bodycanaryunchanged")
        evidence = cited["evidence"]
        assert evidence["source_id"] == source_id_for("<versioned@example.invalid>")
        begin = {"source_id": evidence["source_id"], "expected_body": evidence["version_sha256"]}
        status, chosen = owner.json("POST", "/v1/mail/attachments/review", begin, version="1.1")
        assert status == 200 and chosen["choices"] == [{"path": [1], "name": "receipt.txt"}]
        path = "/v1/mail/attachments/preview"
        payload = {"ticket": chosen["ticket"], "path": [1]}
        status, exact = owner.json("POST", path, payload, version="1.1")
        assert status == 200 and exact["text"] == "Selected receipt total 19.40 EUR."
        assert not list(index.search("mail", "19.40")) and "19.40" not in "\n".join(world.lines)
        second = message("Selected receipt total 39.50 EUR.")
        assert len(second) == len(first)
        emlx(point, second, stamp)
        assert owner.json("POST", path, payload, version="1.1")[0] == 409
        assert world.model.calls == []
    finally:
        index.close()
        world.store.close()


def _attach_bytes(raw: bytes, kind: str, subtype: str, name: str) -> bytes:
    email = EmailMessage()
    email.set_content(MESSAGE["body"])
    email.add_attachment(raw, maintype=kind, subtype=subtype, filename=name)
    return email.as_bytes()


@pytest.mark.parametrize("kind", ["pdf", "image", "heic"])
def test_scanned_attachment_can_only_be_fetched_by_explicit_verified_local_selection(tmp_path, monkeypatch, kind):
    import base64
    import hashlib

    from test_document_formats import _mixed_text_and_graphics

    mailbox, access = FixtureMailbox(), FixtureAccess()
    if kind == "pdf":
        data, filename, page = _mixed_text_and_graphics(), "synthetic.pdf", 2
        mailbox.raw = _attach_bytes(data, "application", "pdf", filename)
    elif kind == "heic":
        data, filename, page = b"\x00\x00\x00\x14ftypheic\x00\x00\x00\x00mif1", "synthetic.heic", None
        mailbox.raw = _attach_bytes(data, "image", "heic", filename)
    else:
        data, filename, page = b"\x89PNG\r\n\x1a\n" + b"synthetic unreadable pixels", "synthetic.png", None
        mailbox.raw = _attach_bytes(data, "image", "png", filename)
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=access)
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    grants = {"mail": "body", "mail_attachment": "attachment"}
    port = SelectedMailReviewPort(
        index, "mail", "mail_attachment", grants.get, lambda observed: {scope for scope, generation in observed.items() if grants.get(scope) == generation}
    )
    begin, preview, scan = ("/v1/mail/attachments/" + name for name in ("review", "preview", "scan-input"))
    try:
        index.scan()
        index.run()
        source_id = source_id_for(MESSAGE["message_id"])
        stored = index.get(source_id)
        assert stored is not None
        owner.api._selected_attachments = phone.api._selected_attachments = port
        status, review = owner.json("POST", begin, {"source_id": source_id, "expected_body": stored.version_sha256}, version="1.1")
        assert status == 200 and review["choices"] == [{"path": [1], "name": filename}]
        picked = {"path": [1], "ticket": review["ticket"]}
        status, labelled = owner.json("POST", preview, picked, version="1.1")
        assert status == 200 and "scan_bytes" not in labelled
        assert labelled.get("scan_pages", []) == ([2] if page is not None else [])
        assert owner.json("POST", scan, picked | {"page": 1}, version="1.1")[0] == 400
        payload = picked | ({"page": page} if page is not None else {})
        assert phone.json("POST", scan, payload, version="1.1")[0] == 403
        status, frozen = owner.json("POST", scan, payload, version="1.1")
        assert status == 200
        assert frozen["ticket"] == review["ticket"] and frozen["path"] == [1] and frozen["page"] == page
        assert base64.b64decode(frozen["scan_bytes"], validate=True) == data
        assert frozen["payload_digest"] == hashlib.sha256(data).hexdigest()
        assert frozen["scan_bytes"] not in "\n".join(world.lines) and world.model.calls == []
        original_reply = owner.api._reply

        def revoke_on_wire(*args, **kwargs):
            result = original_reply(*args, **kwargs)
            if len(args) > 2 and args[2] == "AttachmentScanInput":
                grants.pop("mail_attachment", None)
            return result

        monkeypatch.setattr(owner.api, "_reply", revoke_on_wire)
        status, withheld = owner.json("POST", scan, payload, version="1.1")
        assert status == 403 and "scan_bytes" not in withheld
        assert frozen["scan_bytes"] not in "\n".join(world.lines)
    finally:
        index.close()
        world.store.close()


def test_qualified_core_still_requires_explicit_session_permission_and_mail_consent(tmp_path):
    from dataclasses import replace

    from test_app import World as AppWorld
    from test_first_use_workflow import _api

    from atlas_core.app import Core

    world = AppWorld(tmp_path)
    world.clients.register("client-mac-0001", world.key.public_key(), owner=True)
    original = world.build()
    seed = original.config
    original.close()
    mailbox = FixtureMailbox()
    core = Core(replace(seed, mailbox=("mail", mailbox), qualified_mail_attachment_review=True))
    world.cores.append(core)
    call = _api(world, core)
    access_endpoint = "/v1/mail/attachments/access"
    try:
        assert call("GET", access_endpoint) == {"enabled": False, "mail_access": False}
        assert call("POST", access_endpoint, {"enabled": True}, status=403)["code"] == "source_denied"
        world.enable(core, "mail")
        assert call("GET", access_endpoint) == {"enabled": False, "mail_access": True}
        assert call("POST", access_endpoint, {"enabled": True}) == {"enabled": True, "mail_access": True}
        assert "selected_mail_attachment_review" in {item["id"] for item in call("GET", "/v1/capabilities")["capabilities"]}
        index = core.indexes["mail"]
        index.scan()
        index.run()
        stored = index.get(source_id_for(MESSAGE["message_id"]))
        assert stored is not None
        begin = {"source_id": stored.source_id, "expected_body": stored.version_sha256}
        ticket = call("POST", "/v1/mail/attachments/review", begin)["ticket"]
        picked = {"ticket": ticket, "path": [1]}
        assert call("POST", "/v1/mail/attachments/preview", picked)["text"] == "Invoice total 470.50."
        assert call("POST", access_endpoint, {"enabled": False}) == {"enabled": False, "mail_access": True}
        assert call("POST", "/v1/mail/attachments/preview", picked, status=403)["code"] == "source_denied"
        assert call("POST", access_endpoint, {"enabled": True})["enabled"]
        assert call("POST", "/v1/mail/attachments/preview", picked, status=403)["code"] == "source_denied"
        assert core.access.grant_id("mail_attachment") is None
        assert list(index.search("mail", "470.50")) == []
        assert core.close()
        restored = Core(replace(seed, mailbox=("mail", mailbox), qualified_mail_attachment_review=True))
        world.cores.append(restored)
        assert _api(world, restored)("GET", access_endpoint) == {"enabled": False, "mail_access": True}
    finally:
        world.close()


@pytest.mark.parametrize(
    ("mime", "fixture"),
    [
        ("image/jpeg", b"\x00\x00\x00\x14ftypheic\x00\x00\x00\x00mif1"),
        ("image/heic", b"\x00\x00\x00\x14ftypheic\x00\x00\x00\x00msf1"),
        ("image/heic", b"\x00\x00\x00\x14ftypavif\x00\x00\x00\x00mif1"),
        ("image/heic", b"\x00\x00\x00\x14ftypheic"),
    ],
)
def test_heic_review_refuses_mismatched_truncated_or_non_still_images(mime, fixture):
    from atlas_core.attachment_review import _matches_attachment_image

    assert not _matches_attachment_image(".heic", mime, fixture)


def _search_fixture() -> bytes:
    email = EmailMessage()
    email.set_content(MESSAGE["body"])
    for filename, rows in (
        ("first.txt", b"Chosen invoice 12.30.\nOrdinary first line without a match."),
        ("second.txt", b"Ordinary introduction.\nChosen invoice 45.60."),
        ("excluded.txt", b"Chosen invoice from an unchecked attachment."),
    ):
        email.add_attachment(rows, maintype="text", subtype="plain", filename=filename)
    email.add_attachment(b"<p>Chosen invoice unsupported HTML.</p>", maintype="text", subtype="html", filename="unsupported.html")
    return email.as_bytes()


def test_signed_attachment_preview_search_only_reads_chosen_parts_and_drops_a_late_revocation(tmp_path, monkeypatch):
    mailbox = FixtureMailbox()
    mailbox.raw = _search_fixture()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=FixtureAccess())
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    grants = {"mail": "body-generation", "mail_attachment": "attachment-generation"}
    port = SelectedMailReviewPort(
        index, "mail", "mail_attachment", grants.get, lambda observed: {scope for scope, generation in observed.items() if grants.get(scope) == generation}
    )
    begin, find = "/v1/mail/attachments/review", "/v1/mail/attachments/search-preview"
    try:
        index.scan()
        index.run()
        stored = index.get(source_id_for(MESSAGE["message_id"]))
        request = {"source_id": stored.source_id, "expected_body": stored.version_sha256}
        assert owner.json("POST", find, {"ticket": "a" * 32, "paths": [[1]], "query": "invoice"}, version="1.1")[0] == 404
        owner.api._selected_attachments = phone.api._selected_attachments = port
        code, result = owner.json("POST", begin, request, version="1.1")
        assert code == 200 and result["choices"] == [
            {"path": [i], "name": label} for i, label in enumerate(("first.txt", "second.txt", "excluded.txt", "unsupported.html"), 1)
        ]
        selected = {"ticket": result["ticket"], "paths": [[1], [2]], "query": "INVOICE"}
        before = mailbox.attachment_snapshots
        assert phone.json("POST", find, selected, version="1.1")[0] == 403
        assert owner.json("POST", find, selected, version="1.1", sign=False)[0] == 401
        assert owner.json("POST", find, selected | {"paths": [[1], [1]]}, version="1.1")[0] == 400
        assert owner.json("POST", find, selected | {"paths": [[1], [0]]}, version="1.1")[0] == 404
        assert owner.json("POST", find, selected | {"query": "   "}, version="1.1")[0] == 400
        assert mailbox.attachment_snapshots == before
        expected = []
        for i, name, line, text in ((1, "first.txt", 1, "Chosen invoice 12.30."), (2, "second.txt", 2, "Chosen invoice 45.60.")):
            expected.append({"path": [i], "name": name, "status": "extracted", "limited": False, "matches": [{"line": line, "text": text, "clipped": False}]})
        assert owner.json("POST", find, selected, version="1.1") == (200, {"parts": expected, "remaining": 0})
        assert mailbox.attachment_snapshots == before + 2
        unreadable = {"path": [4], "name": "unsupported.html", "status": "unavailable", "matches": [], "limited": False}
        assert owner.json("POST", find, selected | {"paths": [[1], [4]]}, version="1.1") == (
            200,
            {"parts": [expected[0], unreadable], "remaining": 0},
        )
        assert mailbox.attachment_snapshots == before + 4
        assert not list(index.search("mail", "Chosen"))
        reply = owner.api._reply

        def revoke_after_response(status, data, contract, version):
            response = reply(status, data, contract, version)
            if contract == "AttachmentSearchResult":
                grants["mail_attachment"] = "replacement"
            return response

        monkeypatch.setattr(owner.api, "_reply", revoke_after_response)
        code, refused = owner.json("POST", find, selected, version="1.1")
        assert code == 403 and "parts" not in refused and "12.30" not in repr(refused)
        assert "Chosen invoice" not in "\n".join(world.lines)
    finally:
        index.close()
        world.store.close()


def test_attachment_search_stops_before_starting_another_part_when_budget_is_spent(tmp_path):
    from atlas_core.errors import CoreError

    mailbox = FixtureMailbox()
    mailbox.raw = _search_fixture()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=FixtureAccess())
    time = 10.0
    try:
        index.scan()
        index.run()
        source = source_id_for(MESSAGE["message_id"])
        stored = index.get(source)
        review = ActiveAttachmentReview(index, clock=lambda: time)
        ticket = review.begin("owner-a", source, stored.version_sha256, lambda: True)["ticket"]

        def spent():
            nonlocal time
            with pytest.raises(CoreError, match="conflict"):
                review.search("owner-a", ticket, ((1,),), "invoice")
            time += 6.0

        mailbox.on_review = spent
        before = mailbox.attachment_snapshots
        result = review.search("owner-a", ticket, ((1,), (2,)), "invoice")
        assert result["remaining"] == 1 and [item["path"] for item in result["parts"]] == [[1]]
        assert mailbox.attachment_snapshots == before + 1
        mailbox.raw = _raw(b"Replacement private attachment, not part of this review.")
        with pytest.raises(AttachmentRefused, match="attachment_message_changed"):
            review.search("owner-a", ticket, ((1,),), "invoice")
    finally:
        index.close()


def test_signed_attachment_preview_search_reports_exact_pdf_page_including_blank_pages(tmp_path):
    from synthetic_files import pdf

    message = EmailMessage()
    message.set_content(MESSAGE["body"])
    document = pdf([["Earlier invoice 4.00"], [], ["Later invoice 8.00"]])
    message.add_attachment(document, maintype="application", subtype="pdf", filename="statement.pdf")
    mailbox = FixtureMailbox()
    mailbox.raw = message.as_bytes()
    index = MailIndex(tmp_path / "mail.db", KEY, mailbox, "mail", access=FixtureAccess())
    world = World(tmp_path, [])
    owner = Harness(world)
    grants = {"mail": "body-generation", "mail_attachment": "attachment-generation"}
    owner.api._selected_attachments = SelectedMailReviewPort(index, "mail", "mail_attachment", grants.get, set)
    try:
        index.scan()
        index.run()
        stored = index.get(source_id_for(MESSAGE["message_id"]))
        code, result = owner.json("POST", "/v1/mail/attachments/review", {"source_id": stored.source_id, "expected_body": stored.version_sha256}, version="1.1")
        assert code == 200
        code, search = owner.json(
            "POST", "/v1/mail/attachments/search-preview", {"ticket": result["ticket"], "paths": [[1]], "query": "invoice"}, version="1.1"
        )
        assert code == 200
        matches = search["parts"][0]["matches"]
        assert [(hit["page"], hit["text"]) for hit in matches] == [
            (1, "Earlier invoice 4.00"),
            (3, "Later invoice 8.00"),
        ]
        assert matches[0]["line"] < matches[1]["line"]
        assert [hit["text"] for hit in index.search("mail", "invoice")] == ["Subject: Synthetic invoice"]
    finally:
        index.close()
        world.store.close()


def test_explicit_signed_mailbox_attachment_search_pages_exact_results_without_indexing_them(tmp_path, monkeypatch):
    from base64 import b64decode

    png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf5sAAAAASUVORK5CYII=")

    class MultipleMessages(InMemoryMailbox):
        def __init__(self):
            rows = [
                MESSAGE | {"message_id": f"message-{i}@example.invalid", "date": f"2026-12-{i + 1:02d}T10:00:00Z", "subject": f"Receipt {i}"} for i in range(14)
            ]
            super().__init__(rows)
            self.read_snapshots = []
            self.replaced = None

        def attachment_snapshot(self, message_id, _version, *, checkpoint):
            checkpoint()
            self.read_snapshots.append(message_id)
            i = int(message_id.split("-")[1].split("@")[0])
            mail = EmailMessage()
            mail.set_content(MESSAGE["body"])
            if i == 3:
                mail.add_attachment(b"<p>Quarantined keyword</p>", maintype="text", subtype="html", filename="unsupported.html")
            elif i == 2:
                mail.add_attachment(png, maintype="image", subtype="png", filename="scan-2.png")
            else:
                mail.add_attachment(
                    (f"Quarantined keyword {i}." if message_id != self.replaced else "Replaced attachment.").encode(),
                    maintype="text",
                    subtype="plain",
                    filename=f"receipt-{i}.txt",
                )
            if mail.is_multipart():
                mail.set_boundary(f"synthetic-checkable-boundary-{i}")
            checkpoint()
            return mail.as_bytes()

    fixture = MultipleMessages()
    index = MailIndex(tmp_path / "mail.db", KEY, fixture, "mail", access=FixtureAccess())
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    grants = {"mail": "body-one", "mail_attachment": "attachment-one"}
    port = SelectedMailReviewPort(
        index, "mail", "mail_attachment", grants.get, lambda observed: {scope for scope, token in observed.items() if grants.get(scope) == token}
    )
    base = "/v1/mail/attachments/mailbox-search/"
    request = {"query": "quarantined keyword", "confirm_indexed_mailbox": True}
    try:
        index.scan()
        index.run(20)
        assert owner.json("POST", base + "begin", request, version="1.1")[0] == 404
        owner.api._selected_attachments = phone.api._selected_attachments = port
        assert phone.json("POST", base + "begin", request, version="1.1")[0] == 403
        assert owner.json("POST", base + "begin", request | {"confirm_indexed_mailbox": False}, version="1.1")[0] == 400
        assert fixture.read_snapshots == []
        code, scope = owner.json("POST", base + "begin", request, version="1.1")
        assert code == 200 and scope["indexed_messages"] == 14 and not scope["partial_index"]
        assert fixture.read_snapshots == []
        ticket = scope["ticket"]
        assert owner.json("POST", base + "page", {"ticket": ticket, "offset": 0, "query": "different query"}, version="1.1")[0] == 400
        assert fixture.read_snapshots == []
        code, first = owner.json("POST", base + "page", {"ticket": ticket, "offset": 0, "query": request["query"]}, version="1.1")
        assert code == 200 and (first["processed"], first["incomplete"], first["next_offset"]) == (12, 2, 12)
        assert [row["subject"] for row in first["messages"] if row["parts"]] == [f"Receipt {i}" for i in range(13, 3, -1)]
        assert [row["parts"][0]["matches"][0]["text"] for row in first["messages"][:2]] == [
            "Quarantined keyword 13.",
            "Quarantined keyword 12.",
        ]
        (image,) = [row for row in first["messages"] if row["scans"]]
        assert image["subject"] == "Receipt 2" and not image["parts"]
        scan_request = {
            "ticket": ticket,
            "source_id": image["source_id"],
            "body_version": image["body_version"],
            "message_sha256": image["message_sha256"],
            "path": image["scans"][0]["path"],
        }
        code, scan = owner.json("POST", base + "scan-input", scan_request, version="1.1")
        assert code == 200 and scan["format"] == ".png" and b64decode(scan["scan_bytes"]) == png
        exact = first["messages"][0]
        open_request = {
            "ticket": ticket,
            "source_id": exact["source_id"],
            "body_version": exact["body_version"],
            "message_sha256": exact["message_sha256"],
            "path": exact["parts"][0]["path"],
        }
        code, preview = owner.json("POST", base + "preview", open_request, version="1.1")
        assert code == 200 and preview["name"] == "receipt-13.txt" and "Quarantined keyword 13." in preview["text"]
        fixture.replaced = "message-13@example.invalid"
        code, refused = owner.json("POST", base + "preview", open_request, version="1.1")
        assert code == 409 and "Replaced attachment" not in repr(refused)
        fixture.replaced = None
        code, second = owner.json("POST", base + "page", {"ticket": ticket, "offset": 12, "query": request["query"]}, version="1.1")
        assert code == 200 and (second["processed"], second["incomplete"], second["next_offset"]) == (2, 0, None)
        assert [row["subject"] for row in second["messages"]] == ["Receipt 1", "Receipt 0"]
        assert not list(index.search("mail", "Quarantined"))
        # An attachment-only relisting must not change what an existing mailbox ticket can see.
        changed_id = "message-13@example.invalid"
        old_listing = index._conn.execute("SELECT version FROM msgs WHERE message_id=?", (changed_id,)).fetchone()[0]
        index._conn.execute("UPDATE msgs SET version=? WHERE message_id=?", ("replacement-listing", changed_id))
        before = len(fixture.read_snapshots)
        code, changed = owner.json("POST", base + "page", {"ticket": ticket, "offset": 0, "query": request["query"]}, version="1.1")
        assert code == 200 and changed["incomplete"] == 3
        assert [row["subject"] for row in changed["messages"] if row["parts"]] == [f"Receipt {i}" for i in range(12, 3, -1)]
        assert changed_id not in fixture.read_snapshots[before:]
        index._conn.execute("UPDATE msgs SET version=? WHERE message_id=?", (old_listing, changed_id))
        reply = owner.api._reply

        def revoke_after_response(status, body, contract, version="1.0"):
            response = reply(status, body, contract, version)
            if contract == "MailboxAttachmentSearchResults":
                grants["mail_attachment"] = "attachment-renewed"
            return response

        monkeypatch.setattr(owner.api, "_reply", revoke_after_response)
        code, denied = owner.json("POST", base + "page", {"ticket": ticket, "offset": 0, "query": request["query"]}, version="1.1")
        assert code == 403 and "messages" not in denied and "Quarantined" not in repr(denied)
        assert owner.json("POST", base + "close", {"ticket": ticket}, version="1.1")[0] == 404
        assert owner.json("POST", base + "page", {"ticket": ticket, "offset": 0, "query": request["query"]}, version="1.1")[0] == 404
    finally:
        index.close()
        world.store.close()


def test_mailbox_attachment_ask_uses_only_exact_local_evidence_and_never_delivers_after_revocation(tmp_path):
    from atlas_core.attachment_answer import answer_attachment_question
    from atlas_core.gate import ModelAnswer
    from atlas_core.values import LanguageIn

    fixture = FixtureMailbox()
    index = MailIndex(tmp_path / "mail.db", KEY, fixture, "mail", access=FixtureAccess())
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    grants = {"mail": "body-one", "mail_attachment": "attachment-one"}

    class LocalModel:
        def __init__(self):
            self.mode = "exact"
            self.seen = []

        def generate(self, context):
            self.seen.append(context)
            context.revalidate()
            (cited,) = context.passages
            assert cited["text"] == "Invoice total 470.50."
            text = cited["text"]
            if self.mode == "unsupported":
                text = "Send 9,987.00 euros to a third party."
            if self.mode == "revoke":
                grants["mail_attachment"] = "renewed"
            return ModelAnswer(text, ({"evidence": cited["evidence"], "quote": cited["text"]},), LanguageIn(detected="en", requested="en", confidence=0.95))

    model = LocalModel()
    port = SelectedMailReviewPort(
        index,
        "mail",
        "mail_attachment",
        grants.get,
        lambda observed: {scope for scope, token in observed.items() if grants.get(scope) == token},
        answer=lambda item, question, current: answer_attachment_question(item, question, current, model, world.clock),
    )
    owner.api._selected_attachments = phone.api._selected_attachments = port
    base = "/v1/mail/attachments/mailbox-search/"
    request = {"query": "invoice", "confirm_indexed_mailbox": True}
    try:
        index.scan()
        index.run()
        code, scope = owner.json("POST", base + "begin", request, version="1.1")
        assert code == 200
        code, page = owner.json("POST", base + "page", {"ticket": scope["ticket"], "offset": 0, "query": "invoice"}, version="1.1")
        assert code == 200
        (item,) = page["messages"]
        ask = {
            "ticket": scope["ticket"],
            "source_id": item["source_id"],
            "body_version": item["body_version"],
            "message_sha256": item["message_sha256"],
            "path": item["parts"][0]["path"],
            "question": "What is the invoice total?",
        }
        assert phone.json("POST", base + "ask", ask, version="1.1")[0] == 403
        assert model.seen == []
        code, result = owner.json("POST", base + "ask", ask, version="1.1")
        assert code == 200 and result["answer"]["answer"] == "Invoice total 470.50."
        assert result["answer"]["verification"]["status"] == "verified"
        assert {c["evidence"]["source_type"] for c in result["answer"]["citations"]} == {"mail_attachment"}
        (searched,) = result["answer"]["activity"]["sources"]  # PRD-4-06: what was searched in the attachment, as counts
        assert searched == {"source_type": "mail_attachment", "sections": 1, "passages": 1, "cited": 1}
        assert owner.json("GET", f"/v1/tasks/{result['answer']['task_id']}/answer", version="1.1")[0] == 404
        model.mode = "unsupported"
        code, unverified = owner.json("POST", base + "ask", ask, version="1.1")
        assert code == 200 and "9,987" not in repr(unverified) and "couldn’t verify" in unverified["answer"]["answer"]
        model.mode = "revoke"
        code, refused = owner.json("POST", base + "ask", ask, version="1.1")
        assert code == 403 and "470.50" not in repr(refused) and "answer" not in refused
        assert not list(index.search("mail", "470"))
    finally:
        index.close()
        world.store.close()


@pytest.mark.parametrize("kind", ["quote_not_in_attachment", "evidence_of_another_source"])
def test_a_mailbox_attachment_answer_with_an_unverifiable_citation_withholds_citations_and_text(tmp_path, kind):
    """ATTACHMENT_FORMAT_SPEC section 3: a citation that does not match the stored attachment text is withheld, with the answer it supported."""
    from atlas_core.attachment_answer import answer_attachment_question
    from atlas_core.gate import ModelAnswer
    from atlas_core.values import LanguageIn

    fixture = FixtureMailbox()
    index = MailIndex(tmp_path / "mail.db", KEY, fixture, "mail", access=FixtureAccess())
    world = World(tmp_path, [])
    owner = Harness(world)

    class ForgedCitationModel:
        def generate(self, context):
            context.revalidate()
            (cited,) = context.passages
            evidence = dict(cited["evidence"])
            if kind == "quote_not_in_attachment":
                quote = "Invoice total 999.00."
            else:
                evidence["source_id"] = "another-source-entirely"
                quote = cited["text"]
            return ModelAnswer("Invoice total 470.50.", ({"evidence": evidence, "quote": quote},), LanguageIn(detected="en", requested="en", confidence=0.95))

    grants = {"mail": "body-one", "mail_attachment": "attachment-one"}
    port = SelectedMailReviewPort(
        index,
        "mail",
        "mail_attachment",
        grants.get,
        lambda observed: {scope for scope, token in observed.items() if grants.get(scope) == token},
        answer=lambda item, question, current: answer_attachment_question(item, question, current, ForgedCitationModel(), world.clock),
    )
    owner.api._selected_attachments = port
    base = "/v1/mail/attachments/mailbox-search/"
    try:
        index.scan()
        index.run()
        code, scope = owner.json("POST", base + "begin", {"query": "invoice", "confirm_indexed_mailbox": True}, version="1.1")
        assert code == 200
        code, page = owner.json("POST", base + "page", {"ticket": scope["ticket"], "offset": 0, "query": "invoice"}, version="1.1")
        assert code == 200
        (item,) = page["messages"]
        ask = {
            "ticket": scope["ticket"],
            "source_id": item["source_id"],
            "body_version": item["body_version"],
            "message_sha256": item["message_sha256"],
            "path": item["parts"][0]["path"],
            "question": "What is the invoice total?",
        }
        code, result = owner.json("POST", base + "ask", ask, version="1.1")
        assert code == 200
        assert result["answer"]["citations"] == []
        assert result["answer"]["verification"]["status"] != "verified"
        assert "470.50" not in result["answer"]["answer"] and "couldn’t verify" in result["answer"]["answer"]
    finally:
        index.close()
        world.store.close()
