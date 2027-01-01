"""Read-only, on-demand mail provider port. No account enrollment, mailbox inventory, cache, or writes."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

from .attachment_review import (
    AttachmentRefused,
    SelectedAttachment,
    _scan_input,
    attachment_only_message,
    list_selected_attachments,
    read_plain_exported_message,
    review_selected_attachment,
)
from .connector_transport import request
from .mail_safety import require_clean

_GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
_MAX_ADDRESS = 254  # RFC 5321 limit for an address
_GMAIL_PROFILE = "https://gmail.googleapis.com/gmail/v1/users/me/profile"  # UC-027: the address Google names for this sign-in
_GMAIL_REVOKE = "https://oauth2.googleapis.com/revoke"  # ends the grant at Google; the local sign-in is dropped either way
_OUTLOOK = "https://graph.microsoft.com/v1.0/me/messages"
_READ_SCOPES = {"gmail": "https://www.googleapis.com/auth/gmail.readonly", "outlook": "Mail.Read"}
_MESSAGE_ID = re.compile(r"[A-Za-z0-9_+=-]{1,512}")
_TOKEN = re.compile(r"[A-Za-z0-9_.~+/=-]{1,8192}")
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+={0,2}")
_PAGE_SIZE = 8
_MAX_QUERY_BYTES = 160
_OK = 200
_UNAUTHORIZED = 401
_ATTACHMENT_PREVIEW_BYTES = 12_000
_SCAN_PAGE_LIMIT = 20
_MIME_PART_PATH = re.compile(r"[0-9]{1,2}(?:\.[0-9]{1,2}){0,7}")
_SESSION_IDS = re.compile(r"[A-Za-z0-9._:-]{1,160}")


@dataclass(frozen=True)
class MailSelection:
    """Only construct from a single provider search under the confirmed connection generation."""

    provider: str
    generation: str
    choices: tuple[str, ...]
    partial: bool


@dataclass(frozen=True)
class ProviderMessage:
    """A message fetched from a provider: its identifier, the digest of the original and its checked plain text."""

    message_id: str
    original_sha256: str
    text: str  # exact checked primary plain text, never an instruction
    subject: str | None = None  # selected-message label only; never model input
    attachment_only: bool = False
    sender: str | None = None  # one bounded MIME header, used only for owner-facing local facts
    date: str | None = None  # normalized RFC 5322 Date header; never used to authorize a read


def _text_query(raw: str) -> str:
    phrase = raw.strip()
    if (
        not phrase
        or len(phrase.encode("utf-8", errors="surrogatepass")) > _MAX_QUERY_BYTES
        or any(unicodedata.category(char).startswith("C") or char in '"\\' for char in phrase)
    ):
        raise ValueError("invalid_mail_search")
    return phrase


def _query_path(provider: str, phrase: str) -> str:
    if provider == "gmail":
        return _GMAIL + "?" + urlencode({"q": phrase, "maxResults": _PAGE_SIZE, "includeSpamTrash": "false"})
    return _OUTLOOK + "?" + urlencode({"$search": f'"{phrase}"', "$top": _PAGE_SIZE, "$select": "id"})


def _json(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise OSError("mail_provider_result_unavailable") from None
    if not isinstance(value, dict):
        raise OSError("mail_provider_result_unavailable")
    return value


class ProviderMailSearch:
    """Searches a provider's mail through its API using the given transport, checking the link first."""

    def __init__(self, transport: Callable[..., tuple[int, bytes]] = request) -> None:
        self._transport = transport

    def _checked_request(self, path: str, token: str, current: Callable[[], bool]) -> bytes:
        if not current() or not _TOKEN.fullmatch(token):
            raise OSError("mail_connection_unavailable")
        try:
            status, content = self._transport("GET", path, {"Authorization": f"Bearer {token}"}, None, require_public=True, before_send=current)
        except OSError:
            code = "mail_provider_unavailable" if current() else "mail_connection_unavailable"
            raise OSError(code) from None
        if status == _UNAUTHORIZED or not current():
            raise OSError("mail_connection_unavailable")
        if status != _OK:
            raise OSError("mail_provider_unavailable")
        return content

    def account(self, provider: str, token: str, current: Callable[[], bool]) -> str | None:
        """The address the provider names for this sign-in, read once at sign-in; None when the provider does not say (never an error)."""
        if provider != "gmail":
            return None
        try:
            address = _json(self._checked_request(_GMAIL_PROFILE, token, current)).get("emailAddress")
        except OSError:
            return None
        return address if isinstance(address, str) and "@" in address and len(address) <= _MAX_ADDRESS else None

    def revoke(self, provider: str, token: str) -> bool:
        """Ask the provider to end the grant behind this token. True only when Google confirms; never raises."""
        if provider != "gmail" or not _TOKEN.fullmatch(token):
            return False
        try:
            status, _ = self._transport(
                "POST",
                _GMAIL_REVOKE,
                {"Content-Type": "application/x-www-form-urlencoded"},
                urlencode({"token": token}).encode(),
                require_public=True,
                before_send=lambda: True,  # the owner ended this sign-in: the request is sent whatever the fence says now
            )
        except OSError:
            return False
        return status == _OK

    @staticmethod
    def _check_link(provider: str, scope: str, generation: str) -> None:
        if provider not in _READ_SCOPES or scope != _READ_SCOPES[provider] or not _SESSION_IDS.fullmatch(generation):
            raise OSError("mail_search_scope_unavailable")

    def search(
        self,
        provider: str,
        token: str,
        scope: str,
        generation: str,
        phrase: str,
        *,
        current: Callable[[], bool],
    ) -> MailSelection:
        """Search the owner's provider mailbox for a phrase and return the matching rows, after checking the link."""
        self._check_link(provider, scope, generation)
        raw = _json(self._checked_request(_query_path(provider, _text_query(phrase)), token, current))
        rows = raw.get("messages", []) if provider == "gmail" else raw.get("value")
        if not isinstance(rows, list) or len(rows) > _PAGE_SIZE:
            raise OSError("mail_provider_result_unavailable")
        ids: list[str] = []
        for row in rows:
            identity = row.get("id") if isinstance(row, dict) else None
            if not isinstance(identity, str) or not _MESSAGE_ID.fullmatch(identity) or identity in ids:
                raise OSError("mail_provider_result_unavailable")
            ids.append(identity)
        # Provider next-page URLs are never followed, and a short list is not proof of entire-account coverage.
        if not current():
            raise OSError("mail_connection_unavailable")
        partial = bool(raw.get("nextPageToken") or raw.get("@odata.nextLink") or len(ids) == _PAGE_SIZE)
        return MailSelection(provider, generation, tuple(ids), partial)

    def open(
        self,
        selection: MailSelection,
        identity: str,
        token: str,
        scope: str,
        generation: str,
        *,
        current: Callable[[], bool],
        allow_attachment_only: bool = False,
    ) -> ProviderMessage:
        """Fetch one selected message from the provider and return its checked plain text."""
        raw = self._fetch_original(selection, identity, token, scope, generation, current=current)
        try:
            message = read_plain_exported_message(raw, include_subject=True, html_fallback=True)
        except AttachmentRefused:
            if not allow_attachment_only or not current():
                raise OSError("mail_preview_unavailable") from None
            try:
                message = attachment_only_message(raw)
            except AttachmentRefused:
                raise OSError("mail_preview_unavailable") from None
        if not current():
            raise OSError("mail_connection_unavailable")
        return ProviderMessage(
            identity,
            message["snapshot"],
            message["text"],
            message.get("subject"),
            not message["text"],
            message.get("sender"),
            message.get("date"),
        )

    def attachments(  # noqa: PLR0913 - explicit confirmed link, selected message and MIME part
        self,
        selection: MailSelection,
        identity: str,
        token: str,
        scope: str,
        generation: str,
        *,
        original_sha256: str,
        part: str | None,
        current: Callable[[], bool],
        scan_page: int | None = None,
        all_parts: bool = False,
    ) -> dict[str, Any]:
        """Prepare the selected original and optionally review its bounded set of qualified attachments."""
        if (part is not None and not _MIME_PART_PATH.fullmatch(part)) or (scan_page is not None and part is None):
            raise OSError("mail_attachment_selection_invalid")
        raw = self._fetch_original(selection, identity, token, scope, generation, current=current)
        if not secrets.compare_digest(hashlib.sha256(raw).hexdigest(), original_sha256):
            raise OSError("mail_preview_changed")
        if not current():
            raise OSError("mail_connection_unavailable")
        try:
            response = _attachment_reply(raw, original_sha256, part, current, scan_page=scan_page, all_parts=all_parts)
        except AttachmentRefused:
            raise OSError("mail_attachment_unavailable") from None
        if not current():
            raise OSError("mail_connection_unavailable")
        return response

    def original(
        self,
        selection: MailSelection,
        identity: str,
        token: str,
        scope: str,
        generation: str,
        *,
        current: Callable[[], bool],
    ) -> bytes:
        """The original bytes of one message of this selection, for exact local matching; nothing is kept."""
        raw = self._fetch_original(selection, identity, token, scope, generation, current=current)
        if not current():
            raise OSError("mail_connection_unavailable")
        return raw

    def _fetch_original(
        self,
        selection: MailSelection,
        identity: str,
        token: str,
        scope: str,
        generation: str,
        *,
        current: Callable[[], bool],
    ) -> bytes:
        self._check_link(selection.provider, scope, generation)
        if selection.generation != generation or identity not in selection.choices or not _MESSAGE_ID.fullmatch(identity):
            raise OSError("mail_selection_changed")
        safe_id = quote(identity, safe="")
        if selection.provider == "gmail":
            value = _json(self._checked_request(_GMAIL + f"/{safe_id}?format=raw", token, current))
            body = value.get("raw")
            if value.get("id") != identity or not isinstance(body, str) or not _BASE64URL.fullmatch(body):
                raise OSError("mail_provider_result_unavailable")
            try:
                raw = base64.b64decode(body + "=" * (-len(body) % 4), altchars=b"-_", validate=True)
            except ValueError:
                raise OSError("mail_provider_result_unavailable") from None
        else:
            raw = self._checked_request(_OUTLOOK + f"/{safe_id}/$value", token, current)
        return require_clean(raw)  # MAIL-12: preview, question, comparison and attachments all start here


def _scan_reply(selected: Any, digest: str, label: dict[str, Any], scan_page: int) -> dict[str, Any]:
    pages = selected.scan_pages[:_SCAN_PAGE_LIMIT]
    if selected.format == ".pdf" and scan_page not in pages:
        raise AttachmentRefused("attachment_selection_invalid")
    scan = _scan_input(selected, digest, None if scan_page == 0 else scan_page)
    return label | {
        "status": "scan_input",
        "scan_page": scan_page,
        "format": scan["format"],
        "payload_digest": scan["payload_digest"],
        "scan_bytes": scan["scan_bytes"],
    }


def _preview_reply(selected: Any, label: dict[str, Any]) -> dict[str, Any]:
    pages = selected.scan_pages[:_SCAN_PAGE_LIMIT]
    hints: dict[str, Any] = {}
    if selected.ocr_bytes is not None:
        if pages:
            hints["scan_pages"] = list(pages)
        elif selected.format != ".pdf":
            hints["image_scan"] = True
    if selected.extracted is None:
        return label | hints | {"status": "unavailable"}
    text = selected.extracted.text
    preview = text.encode("utf-8")[:_ATTACHMENT_PREVIEW_BYTES].decode("utf-8", errors="ignore")
    return label | hints | {"status": "previewed", "text": preview, "partial": preview != text or selected.status != "extracted"}


def _attachment_reply(
    raw: bytes,
    digest: str,
    part: str | None,
    current: Callable[[], bool],
    *,
    scan_page: int | None = None,
    all_parts: bool = False,
) -> dict[str, Any]:
    choices, blocked = list_selected_attachments(raw)
    # A provider preview is a full message, not a root-level attached-file export.
    qualified = {".".join(map(str, path)): (path, name) for path, name in choices if path}
    if part is None:
        labels = {
            "original_sha256": digest,
            "blocked": blocked + len(choices) - len(qualified),
        }
        if not all_parts:
            return labels | {"status": "listed", "choices": [{"part": key, "name": item[1]} for key, item in qualified.items()]}
        reviewed: list[dict[str, Any]] = []
        for key, (path, name) in list(qualified.items())[:4]:
            if not current():
                raise OSError("mail_connection_unavailable")
            try:
                selected = review_selected_attachment(SelectedAttachment(digest, path), read_message_snapshot=lambda: raw, current_authority=current)
                reviewed.append(_preview_reply(selected, {"original_sha256": digest, "part": key, "name": name}))
            except AttachmentRefused:
                reviewed.append({"part": key, "name": name, "status": "unavailable"})
        return labels | {"status": "reviewed", "choices": reviewed, "omitted": max(0, len(qualified) - 4)}
    if part not in qualified:
        raise AttachmentRefused("attachment_selection_invalid")
    path, _ = qualified[part]
    selected = review_selected_attachment(SelectedAttachment(digest, path), read_message_snapshot=lambda: raw, current_authority=current)
    label = {"original_sha256": digest, "part": part, "name": selected.name}
    if scan_page is not None:
        return _scan_reply(selected, digest, label, scan_page)
    return _preview_reply(selected, label)
