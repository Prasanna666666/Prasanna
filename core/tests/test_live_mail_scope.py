"""Chat includes live attachments under the owner's single Mail grant."""

from __future__ import annotations

from conftest import World, grant, request
from test_api import Harness

from atlas_core.access import SourceAccess


def test_owner_chat_scope_includes_live_attachments_under_the_mail_grant(tmp_path):
    world = World(tmp_path, [grant("mail")])
    harness = Harness(world)
    harness.api._mail_attachment_granted = lambda: True

    status, created = harness.json("POST", "/v1/tasks", request(["mail"]))

    assert status == 201
    assert world.service.get(created["task_id"])["source_scope"] == ["mail", "mail_attachment"]


def test_mail_only_grant_also_authorizes_attachment_scope(tmp_path):
    world = World(tmp_path, [grant("mail")])
    harness = Harness(world)
    harness.api._mail_attachment_granted = lambda: True

    status, created = harness.json("POST", "/v1/tasks", request(["mail"]))

    assert status == 201
    assert world.service.get(created["task_id"])["source_scope"] == ["mail", "mail_attachment"]


def test_paired_device_does_not_inherit_the_owners_mail_grant_for_attachments(tmp_path):
    world = World(tmp_path, [grant("mail")])
    harness = Harness(world, owner=False)
    harness.api._mail_attachment_granted = lambda: True

    status, created = harness.json("POST", "/v1/tasks", request(["mail"]))

    assert status == 201
    assert world.service.get(created["task_id"])["source_scope"] == ["mail"]


def test_attachment_disclosure_depends_on_the_attachment_scope():
    from atlas_core.rules import load_rules

    rules = load_rules()
    assert rules.discloses_attachments(["mail"])
    assert not rules.discloses_attachments(["mail", "mail_attachment"])


def test_live_provider_mail_grant_does_not_depend_on_an_os_mail_permission(tmp_path):
    class Designations:
        def sweep(self, now):
            pass

        def source_configured(self, source):
            return source == "mail"

        def grants_for(self, source):
            return [{"revoked": False, "id": "mail-grant"}]

    class NoOSPermission:
        def current(self, source):
            raise AssertionError("live Gmail must use its provider sign-in, not an OS Mail permission")

    access = SourceAccess(Designations(), NoOSPermission(), provider_backed={"mail"})

    assert access._grants_for("mail") == [{"revoked": False, "id": "mail-grant"}]
    assert access.grant_id("mail_attachment") == access.grant_id("mail")

    from atlas_core.attachment_review import bind_review_authority

    current = bind_review_authority("mail", "mail", access.grant_id, access.retain_granted, lambda: True)
    assert current()
