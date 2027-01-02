"""Chat automatically includes attachments only under the owner's separate attachment grant."""

from __future__ import annotations

from conftest import World, grant, request
from test_api import Harness

from atlas_core.access import SourceAccess


def test_owner_chat_scope_includes_live_attachments_only_when_the_separate_grant_is_current(tmp_path):
    world = World(tmp_path, [grant("mail"), grant("mail_attachment")])
    harness = Harness(world)
    harness.api._mail_attachment_granted = lambda: True

    status, created = harness.json("POST", "/v1/tasks", request(["mail"]))

    assert status == 201
    assert created["source_scope"] == ["mail"]  # the client checks the reply names what it sent
    assert world.service.get(created["task_id"])["source_scope"] == ["mail", "mail_attachment"]


def test_mail_only_grant_keeps_chat_body_only_and_discloses_skipped_attachments(tmp_path):
    world = World(tmp_path, [grant("mail")])
    harness = Harness(world)
    harness.api._mail_attachment_granted = lambda: False

    status, created = harness.json("POST", "/v1/tasks", request(["mail"]))

    assert status == 201
    assert world.service.get(created["task_id"])["source_scope"] == ["mail"]


def test_paired_device_does_not_inherit_the_owners_attachment_grant(tmp_path):
    world = World(tmp_path, [grant("mail"), grant("mail_attachment")])
    harness = Harness(world, owner=False)
    harness.api._mail_attachment_granted = lambda: True

    status, created = harness.json("POST", "/v1/tasks", request(["mail"]))

    assert status == 201
    assert world.service.get(created["task_id"])["source_scope"] == ["mail"]


def test_attachment_disclosure_depends_on_the_separate_attachment_source():
    from atlas_core.rules import load_rules

    rules = load_rules()
    assert rules.discloses_attachments(["mail"])
    assert not rules.discloses_attachments(["mail", "mail_attachment"])


def test_live_provider_mail_grant_does_not_depend_on_an_os_mail_permission(tmp_path):
    class Designations:
        def sweep(self, now):
            pass

        def source_configured(self, source):
            return source in {"mail", "mail_attachment"}

        def grants_for(self, source):
            return [{"revoked": False, "id": "mail-grant"}]

    class NoOSPermission:
        def current(self, source):
            raise AssertionError("live Gmail must use its provider sign-in, not an OS Mail permission")

    access = SourceAccess(Designations(), NoOSPermission(), provider_backed={"mail", "mail_attachment"})

    assert access._grants_for("mail") == [{"revoked": False, "id": "mail-grant"}]
    assert access._grants_for("mail_attachment") == [{"revoked": False, "id": "mail-grant"}]


def test_attachments_selected_without_mail_are_left_out_rather_than_refusing_the_question(tmp_path):
    world = World(tmp_path, [grant("documents"), grant("mail_attachment")])
    harness = Harness(world)
    harness.api._mail_attachment_granted = lambda: True

    status, created = harness.json("POST", "/v1/tasks", request(["documents", "mail_attachment"]))

    assert status == 201
    assert created["source_scope"] == ["documents", "mail_attachment"]
    assert world.service.get(created["task_id"])["source_scope"] == ["documents"]

    status, _ = harness.json("POST", "/v1/tasks", request(["mail_attachment"], "idempotency-orphan-2"))
    assert status == 400
