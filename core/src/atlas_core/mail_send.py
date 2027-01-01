"""Writing and sending Gmail: encrypted drafts, and one send per explicit owner approval (MAIL-04, MAIL-05, MAIL-06).

    owner -> draft (sealed on disk, autosaved) -> /v1/actions "mail.send" -> owner approves that exact message -> one POST to Gmail

* **Approval is per message.** `mail.send` is an external send in the Action Gateway: the approval is bound to the exact recipients, subject, body and
  thread headers, is used once, and cannot be given by a model or by anything written in a mail. Nothing is ever sent automatically.
* **Never sent twice blindly.** A refusal by Gmail is "not sent"; a lost reply or a server error is "outcome unknown" and is not retried.
* **Drafts stay here.** They are encrypted files on this computer, not Gmail drafts.
"""

from __future__ import annotations

import base64
import json
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import Any

from .actions import ActionGateway, ActionNotPerformed, ActionSpec
from .errors import CoreError
from .mail_compose import ACTION, ADDRESS, MAX_RECIPIENTS, ComposeError, DraftStore, check_draft, check_message

_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
_MAX_DRAFTS = 200
_OK, _FIRST_REFUSAL, _FIRST_UNKNOWN, _TIMED_OUT = 200, 400, 500, 408
FIELDS = ("to", "cc", "bcc", "subject", "body", "thread_id", "in_reply_to", "references")


def _message(draft: dict[str, Any]) -> dict[str, Any]:
    """Exactly what a send approval covers."""
    return {name: draft.get(name, [] if name in {"to", "cc", "bcc"} else "") for name in FIELDS}


def mime(message: dict[str, Any]) -> bytes:
    """The checked message as the bytes Gmail sends; Gmail adds the owner's own From."""
    out = EmailMessage()
    for header, name in (("To", "to"), ("Cc", "cc"), ("Bcc", "bcc")):
        if message[name]:
            out[header] = ", ".join(message[name])
    out["Subject"] = message["subject"]
    if message["in_reply_to"]:
        out["In-Reply-To"] = message["in_reply_to"]
        out["References"] = message["references"] or message["in_reply_to"]
    out.set_content(message["body"])
    return out.as_bytes()


class MailOutbox:
    """The owner's drafts and the one way a message leaves."""

    def __init__(
        self,
        drafts: DraftStore,
        *,
        owner: Callable[[], str | None],
        sessions: Any,
        link: Any,
        transport: Callable[..., tuple[int, bytes]],
        reply_seed: Callable[[str, bool], dict[str, Any] | None] = lambda _source, _all: None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._drafts, self._owner, self._sessions, self._link = drafts, owner, sessions, link
        self._transport, self._reply_seed, self._clock = transport, reply_seed, clock

    # -- drafts ----------------------------------------------------------------------------------------------------------------------------
    def save(self, request: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Create or replace one draft (also how autosave works). An unfinished draft is kept; only sending demands a complete one."""
        draft_id = request.get("draft_id")
        if draft_id is None:
            if len(self._drafts.ids()) >= _MAX_DRAFTS:
                raise CoreError("invalid_request")
            draft_id = "mail-" + secrets.token_hex(12)
            draft: dict[str, Any] = _message({})
            if request.get("reply_to"):
                seed = self._reply_seed(request["reply_to"], bool(request.get("reply_all")))
                if seed is None:
                    raise CoreError("not_found")
                draft.update(seed)
        else:
            draft = self._load(draft_id)
        draft.update({name: request[name] for name in ("to", "cc", "bcc", "subject", "body") if name in request})
        draft["updated"] = self._clock().astimezone(UTC).isoformat(timespec="seconds")
        try:
            self._drafts.save(draft_id, draft, owner_active=owner_active, check=check_draft)
        except ComposeError:
            raise CoreError("invalid_request") from None
        return {"draft_id": draft_id} | draft

    def _load(self, draft_id: str) -> dict[str, Any]:
        draft = self._drafts.load(draft_id) if draft_id.startswith("mail-") else None
        if draft is None:
            raise CoreError("not_found")
        return draft

    def open(self, draft_id: str) -> dict[str, Any]:
        """One whole draft."""
        return {"draft_id": draft_id} | self._load(draft_id)

    def listing(self) -> dict[str, Any]:
        """Every saved draft, newest first, and whether the Gmail sign-in allows sending."""
        rows = []
        for draft_id in self._drafts.ids():
            draft = self._drafts.load(draft_id) if draft_id.startswith("mail-") else None
            if draft is not None:
                rows.append({"draft_id": draft_id, "to": draft["to"], "subject": draft["subject"], "updated": draft["updated"]})
        owner = self._owner()
        if owner is not None:
            self._link.ensure(owner, "gmail", owner_current=lambda: self._owner() == owner)
        can_send = owner is not None and self._sessions.can_send(owner, "gmail")
        return {"drafts": sorted(rows, key=lambda row: row["updated"], reverse=True), "can_send": can_send}

    def discard(self, draft_id: str) -> dict[str, Any]:
        """Delete one draft."""
        self._load(draft_id)
        return {"discarded": self._drafts.delete(draft_id)}

    # -- sending ---------------------------------------------------------------------------------------------------------------------------
    def register(self, gateway: ActionGateway) -> None:
        """Add `mail.send`: every run needs the owner's approval of that exact payload."""
        gateway.register(ActionSpec(ACTION, frozenset({"external_send"}), self._send))

    def _send(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Runs only inside the gateway, after the owner's single-use approval of this payload."""
        message = _message(payload)
        try:
            if set(payload) - {*FIELDS, "draft_id"}:
                raise ComposeError("bad_message")
            check_message(message["to"], message["subject"], message["body"])
            check_draft(message)
            if any(not ADDRESS.match(a) for name in ("cc", "bcc") for a in message[name]):
                raise ComposeError("bad_recipients")
            if sum(len(message[name]) for name in ("to", "cc", "bcc")) > MAX_RECIPIENTS:
                raise ComposeError("bad_recipients")
            raw = mime(message)
        except (ComposeError, ValueError, TypeError):
            raise ActionNotPerformed("bad_message") from None
        owner = self._owner()
        if owner is None:
            raise ActionNotPerformed("not_the_owner")
        self._link.ensure(owner, "gmail", owner_current=lambda: self._owner() == owner)
        live = self._sessions.access(owner, "gmail")
        if live is None:
            raise ActionNotPerformed("mail_not_connected")
        if not self._sessions.can_send(owner, "gmail"):
            raise ActionNotPerformed("mail_send_not_permitted")  # the owner reconnects Gmail and allows sending
        token, linked = live
        content = {"raw": base64.urlsafe_b64encode(raw).decode("ascii")} | ({"threadId": message["thread_id"]} if message["thread_id"] else {})
        status, reply = self._transport(
            "POST",
            _SEND_URL,
            {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json.dumps(content).encode(),
            require_public=True,
            before_send=lambda: linked() and self._owner() == owner,
        )
        if _FIRST_REFUSAL <= status < _FIRST_UNKNOWN and status != _TIMED_OUT:
            raise ActionNotPerformed("mail_refused")
        if status != _OK:
            raise OSError("mail_send_outcome_unknown")  # Gmail may have sent it: never retried
        draft_id = payload.get("draft_id")
        if isinstance(draft_id, str) and draft_id.startswith("mail-"):
            draft = self._drafts.load(draft_id)
            if draft is not None and _message(draft) == message:  # edited since the approval: the newer words are kept
                self._drafts.delete(draft_id)
        try:
            sent = str(json.loads(reply).get("id", ""))
        except (ValueError, AttributeError):
            sent = ""
        return {"sent": True, "message_id": sent}
