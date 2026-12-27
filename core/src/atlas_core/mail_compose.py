"""Drafts kept inside Atlas, and sending a mail only with the owner's approval for that exact message.

- Drafts: plain text (to, subject, body), one encrypted file per draft (AES-256-GCM, key from the owner's Keychain). They are
  not written to Apple Mail until the owner sends.
- Sending: the action "mail.send" is registered with the approval gateway (effect `external_send`). The approval binds the
  exact recipient, subject and body. It works once. A change after approval is refused by the gateway.
- The Apple Mail sender runs `osascript` with the message passed as arguments (never inside the script text). On a system without
  `osascript` it refuses with `not_on_a_mac`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .actions import ActionGateway, ActionSpec
from .errors import CoreError

MAGIC = b"ATDR1"
NONCE_BYTES = 12
KEY_BYTES = 32
MAX_BODY = 20_000
MAX_SUBJECT = 300
MAX_RECIPIENTS = 20
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+\Z")
SEND_TIMEOUT = 30.0
ACTION = "mail.send"
Sender = Callable[[list[str], str, str], dict[str, Any]]


class ComposeError(Exception):
    """Error raised for a draft operation, carrying a short machine-readable code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def check_message(to: list[str], subject: str, body: str) -> dict[str, Any]:
    """The exact message to send or keep. Refuses anything malformed; nothing is changed or trimmed silently."""
    if not isinstance(to, list) or not to or len(to) > MAX_RECIPIENTS:
        raise ComposeError("bad_recipients")
    if not all(isinstance(a, str) and ADDRESS.match(a) for a in to):
        raise ComposeError("bad_recipients")
    if not isinstance(subject, str) or len(subject) > MAX_SUBJECT or "\n" in subject or "\r" in subject:
        raise ComposeError("bad_subject")
    if not isinstance(body, str) or len(body) > MAX_BODY:
        raise ComposeError("bad_body")
    return {"to": list(to), "subject": subject, "body": body}


class DraftStore:
    """Encrypted drafts inside Atlas. Nothing is written to Apple Mail here."""

    def __init__(self, root: Path, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) != KEY_BYTES:
            raise ComposeError("keychain_unavailable")
        self.root, self._key = Path(root), key

    def _path(self, draft_id: str) -> Path:
        return self.root / (hashlib.sha256(draft_id.encode()).hexdigest() + ".draft")

    def _aad(self, draft_id: str) -> bytes:
        return hashlib.sha256(draft_id.encode()).digest()

    def save(self, draft_id: str, message: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> None:
        """Write the sealed draft. `owner_active` is re-checked just before the draft file is replaced (the commit point); a revoked owner
        leaves the draft file and the manifest unchanged. The manifest is written only after the draft file, so it never lists a missing draft."""
        if not re.fullmatch(r"[a-z0-9-]{1,64}", draft_id):
            raise ComposeError("bad_draft_id")
        check_message(message["to"], message["subject"], message["body"])
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        nonce = secrets.token_bytes(NONCE_BYTES)
        sealed = AESGCM(self._key).encrypt(nonce, json.dumps(message).encode(), self._aad(draft_id))
        known = self.ids()
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".draft-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(MAGIC + nonce + sealed)
            os.chmod(tmp, 0o600)
            if not owner_active():  # revoked before the commit point: nothing is replaced
                raise CoreError("forbidden")
            os.replace(tmp, self._path(draft_id))
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        if draft_id not in known:
            self._write_ids([*known, draft_id])

    def load(self, draft_id: str) -> dict[str, Any] | None:
        """Return the stored draft with this id, or None when no draft file exists."""
        path = self._path(draft_id)
        if not path.is_file():
            return None
        blob = path.read_bytes()
        if not blob.startswith(MAGIC):
            return None
        nonce = blob[len(MAGIC) : len(MAGIC) + NONCE_BYTES]
        try:
            data = json.loads(AESGCM(self._key).decrypt(nonce, blob[len(MAGIC) + NONCE_BYTES :], self._aad(draft_id)))
        except (InvalidTag, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _manifest_path(self) -> Path:
        return self.root / "manifest.draft"

    def ids(self) -> list[str]:
        """The ids of the saved drafts, from an encrypted list kept beside them."""
        path = self._manifest_path()
        if not path.is_file():
            return []
        blob = path.read_bytes()
        if not blob.startswith(MAGIC):
            return []
        nonce = blob[len(MAGIC) : len(MAGIC) + NONCE_BYTES]
        try:
            data = json.loads(AESGCM(self._key).decrypt(nonce, blob[len(MAGIC) + NONCE_BYTES :], b"manifest"))
        except (InvalidTag, ValueError):
            return []
        return sorted(str(x) for x in data) if isinstance(data, list) else []

    def _write_ids(self, ids: list[str]) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        nonce = secrets.token_bytes(NONCE_BYTES)
        sealed = AESGCM(self._key).encrypt(nonce, json.dumps(sorted(ids)).encode(), b"manifest")
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".manifest-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(MAGIC + nonce + sealed)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._manifest_path())
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def delete(self, draft_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> bool:
        """Delete the draft and its manifest entry, unless the owner was revoked before the commit point."""
        if not owner_active():  # revoked before the commit point: the draft file and the manifest stay
            raise CoreError("forbidden")
        try:
            self._path(draft_id).unlink()
        except FileNotFoundError:
            return False
        self._write_ids([i for i in self.ids() if i != draft_id])
        return True


def mac_send(to: list[str], subject: str, body: str) -> dict[str, Any]:
    """Send through Apple Mail via osascript, where that is available. The message travels as arguments, never inside the script text."""
    script = (
        "on run argv\n"
        'tell application "Mail"\n'
        "set m to make new outgoing message with properties {subject:item 1 of argv, content:item 2 of argv, visible:false}\n"
        "repeat with a in items 3 thru -1 of argv\n"
        "tell m to make new to recipient at end of to recipients with properties {address:a}\n"
        "end repeat\n"
        "send m\n"
        "end tell\n"
        "end run\n"
    )
    try:
        argv = ["osascript", "-e", script, subject, body, *to]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=SEND_TIMEOUT, check=False)  # noqa: S603  (no shell)  # nosec B603 - fixed argument list, no shell; the operands are fixed or generated
    except FileNotFoundError:
        raise ComposeError("not_on_a_mac") from None
    except subprocess.TimeoutExpired:
        raise ComposeError("send_outcome_unknown") from None
    if done.returncode != 0:
        raise ComposeError("send_refused")  # the mail program's text is never returned
    return {"done": True, "sent_at": int(time.time())}


def register_send(gateway: ActionGateway, sender: Sender = mac_send) -> None:
    """Register `mail.send`. Each send needs the owner's approval for its exact recipients, subject and body, once."""

    def handler(payload: dict[str, Any]) -> dict[str, Any]:
        to, subject, body = payload.get("to"), payload.get("subject"), payload.get("body")
        checked = check_message(
            list(to) if isinstance(to, list) else [],
            subject if isinstance(subject, str) else "",
            body if isinstance(body, str) else "",
        )
        return sender(checked["to"], checked["subject"], checked["body"])

    gateway.register(ActionSpec(ACTION, frozenset({"external_send"}), handler))


def propose_send(gateway: ActionGateway, store: DraftStore, draft_id: str) -> dict[str, Any]:
    """Ask to send a saved draft. Nothing is sent. Returns the approval to show the owner, with the exact message in it."""
    draft = store.load(draft_id)
    if draft is None:
        raise ComposeError("no_such_draft")
    message = check_message(draft["to"], draft["subject"], draft["body"])
    outcome = gateway.propose(ACTION, message, origin="owner_request", idempotency_key=f"send-{draft_id}")
    if outcome.status != "needs_approval":
        raise ComposeError(outcome.code if outcome.code == "outcome_unknown" else outcome.status)
    return {
        "approval_id": outcome.approval_id,
        "draft_id": draft_id,
        "exact_message": message,
        "idempotency_key": f"send-{draft_id}",
    }


def approve_send(gateway: ActionGateway, proposal: dict[str, Any]) -> dict[str, Any]:
    """The owner's approval of the proposal shown to them. Sends once; a repeat replays the first result, never a second send."""
    if not gateway.grant(proposal["approval_id"], by_owner=True):
        raise ComposeError("approval_refused")
    outcome = gateway.propose(
        ACTION,
        proposal["exact_message"],
        origin="owner_request",
        idempotency_key=proposal["idempotency_key"],
        approval_id=proposal["approval_id"],
    )
    if outcome.status != "done":
        raise ComposeError(outcome.code if outcome.code == "outcome_unknown" else outcome.status)  # never "not sent" when it may have been
    return {"sent": True}
