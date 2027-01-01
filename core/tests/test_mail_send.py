"""Drafts and the one approved send, against a synthetic Gmail. Nothing leaves without the owner's approval of that exact message."""

from __future__ import annotations

import base64
import email
import email.policy
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.contracts import validate
from atlas_core.errors import CoreError
from atlas_core.mail_compose import DraftStore
from atlas_core.mail_send import MailOutbox

OWNER = "owner-1"


class World:
    def __init__(self, folder: Path) -> None:
        self.folder, self.sent, self.status, self.allowed = folder / "drafts", [], 200, True
        self.gateway = ActionGateway()
        self.outbox = self.open()
        self.outbox.register(self.gateway)

    def open(self) -> MailOutbox:
        seed = {
            "to": ["friend@example.test"],
            "cc": [],
            "subject": "Re: Garden",
            "thread_id": "t1",
            "in_reply_to": "<a@example.test>",
            "references": "<a@example.test>",
        }
        return MailOutbox(
            DraftStore(self.folder, b"k" * 32),
            owner=lambda: OWNER,
            sessions=self,
            link=self,
            transport=self.transport,
            reply_seed=lambda source, _all: dict(seed) if source == "m" + "a" * 24 else None,
            clock=lambda: datetime(2027, 1, 1, tzinfo=UTC),
        )

    def ensure(self, *_: object, **__: object) -> None:
        return None

    def access(self, *_: object):
        return "token", lambda: True

    def can_send(self, *_: object) -> bool:
        return self.allowed

    def transport(self, method: str, url: str, headers: dict, body: bytes, **_: object) -> tuple[int, bytes]:
        assert method == "POST" and url.endswith("/messages/send") and headers["Authorization"] == "Bearer token"
        self.sent.append(json.loads(body))
        return self.status, b'{"id": "sent1"}'

    def propose(self, payload: dict, key: str = "send-key-1", approval: str | None = None, origin: str = "owner_request"):
        return self.gateway.propose("mail.send", payload, origin=origin, idempotency_key=key, approval_id=approval)


def exact(draft: dict) -> dict:
    return {k: v for k, v in draft.items() if k != "updated"}


def test_drafts_autosave_are_encrypted_listed_and_survive_a_restart(tmp_path: Path) -> None:
    world = World(tmp_path)
    draft = world.outbox.save({"subject": "Half writ", "to": ["dana@"]})
    validate("MailDraft", draft, "1.1")
    world.outbox.save({"draft_id": draft["draft_id"], "body": "quince words"})
    again = world.open()
    assert again.open(draft["draft_id"])["body"] == "quince words"
    listing = again.listing()
    validate("MailDraftList", listing, "1.1")
    assert [row["subject"] for row in listing["drafts"]] == ["Half writ"]
    assert all(b"quince" not in p.read_bytes() for p in world.folder.iterdir())
    assert again.discard(draft["draft_id"]) == {"discarded": True}
    with pytest.raises(CoreError):
        again.open(draft["draft_id"])
    assert not world.sent


def test_one_approval_sends_exactly_that_reply_once(tmp_path: Path) -> None:
    world = World(tmp_path)
    draft = world.outbox.save({"reply_to": "m" + "a" * 24, "body": "Yes, Tuesday."})
    payload = exact(draft)
    assert world.propose(payload, origin="untrusted_content").status == "refused"
    asked = world.propose(payload)
    assert asked.status == "needs_approval" and asked.exact_payload == payload and not world.sent
    assert world.propose(payload, approval=asked.approval_id).status == "needs_approval" and not world.sent  # not yet granted
    asked = world.propose(payload)
    assert world.gateway.grant(asked.approval_id, by_owner=True)
    other = payload | {"to": ["someone.else@example.test"]}
    assert world.propose(other, "send-key-2", asked.approval_id).status == "needs_approval" and not world.sent
    assert world.propose(payload, approval=asked.approval_id).status == "done"
    assert world.propose(payload, approval=asked.approval_id).status == "done" and len(world.sent) == 1  # a repeat replays, never resends
    assert world.propose(payload, "send-key-3", asked.approval_id).status == "needs_approval" and len(world.sent) == 1  # used up
    message = email.message_from_bytes(base64.urlsafe_b64decode(world.sent[0]["raw"]), policy=email.policy.default)
    assert (message["To"], message["Subject"], message["In-Reply-To"]) == ("friend@example.test", "Re: Garden", "<a@example.test>")
    assert world.sent[0]["threadId"] == "t1" and message.get_content().strip() == "Yes, Tuesday."
    assert not world.outbox.listing()["drafts"]


@pytest.mark.parametrize(("status", "allowed", "outcome"), [(403, True, "mail_refused"), (500, True, "outcome_unknown"), (200, False, "not_permitted")])
def test_a_send_that_is_refused_or_unknown_keeps_the_draft_and_is_not_retried(tmp_path: Path, status: int, allowed: bool, outcome: str) -> None:
    world = World(tmp_path)
    world.status, world.allowed = status, allowed
    payload = exact(world.outbox.save({"to": ["dana@example.test"], "subject": "s", "body": "b"}))
    asked = world.propose(payload)
    world.gateway.grant(asked.approval_id, by_owner=True)
    result = world.propose(payload, approval=asked.approval_id)
    assert result.status != "done"
    again = world.propose(payload, approval=asked.approval_id)
    assert again.status != "done" and len(world.sent) == (1 if allowed else 0)
    assert len(world.outbox.listing()["drafts"]) == 1
    if outcome == "outcome_unknown":
        assert "unknown" in result.code
