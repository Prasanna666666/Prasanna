"""Read-only Gmail API adapter.

This module deliberately has no persistence layer. Callers must supply short-lived
access tokens from the OS credential store and a mandatory content safety gate.
No message or attachment is returned until its own safety check has passed.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  # nosec B105 - public OAuth endpoint, not a credential
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
MAX_PAGE_SIZE = 100
HTTP_NOT_FOUND = 404
HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403


class GmailError(RuntimeError):
    """A Gmail API or OAuth operation failed."""


class SafetyGateRequired(GmailError):
    """Content cannot be released without a mandatory safety checker."""


class UnsafeContent(GmailError):
    """The safety checker rejected a message or attachment."""


class GmailHistoryExpired(GmailError):
    """The stored Gmail historyId is no longer valid; a bounded full catch-up is required."""


SafetyCheck = Callable[[str, bytes, dict[str, Any]], bool]


@dataclass(frozen=True)
class GmailAttachment:
    message_id: str
    attachment_id: str
    filename: str
    mime_type: str
    data: bytes


@dataclass(frozen=True)
class SafeGmailMessage:
    message_id: str
    thread_id: str
    history_id: str
    internal_date: str
    headers: dict[str, str]
    text_parts: tuple[str, ...]
    attachments: tuple[GmailAttachment, ...]


def create_oauth_request(client_id: str, redirect_uri: str) -> tuple[str, str, str]:
    """Create a one-time OAuth state and PKCE verifier; return URL, state and verifier."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(32)
    return authorization_url(client_id, redirect_uri, state, challenge), state, verifier


def authorization_url(
    client_id: str, redirect_uri: str, state: str, code_challenge: str
) -> str:
    """Build a Google OAuth authorization URL using PKCE and read-only scope."""
    if not all((client_id, redirect_uri, state, code_challenge)):
        raise ValueError("client_id, redirect_uri, state and code_challenge are required")
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": READONLY_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{AUTH_URL}?{query}"


def exchange_authorization_code(
    client_id: str, code: str, redirect_uri: str, code_verifier: str, client_secret: str | None = None
) -> dict[str, Any]:
    """Exchange a PKCE code. The caller must store refresh_token in Keychain."""
    return _token_request(
        {
            "client_id": client_id,
            "code": code,
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
            **({"client_secret": client_secret} if client_secret else {}),
        }
    )


def refresh_access_token(client_id: str, refresh_token: str, client_secret: str | None = None) -> dict[str, Any]:
    """Refresh an access token; keep the refresh token in Keychain, never a file."""
    if not refresh_token:
        raise ValueError("refresh_token is required")
    return _token_request(
        {
            "client_id": client_id,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
            **({"client_secret": client_secret} if client_secret else {}),
        }
    )


def _token_request(values: dict[str, str]) -> dict[str, Any]:
    body = urllib.parse.urlencode(values).encode()
    request = urllib.request.Request(
        TOKEN_URL, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            result = json.loads(response.read())
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise GmailError("Google OAuth token exchange failed") from exc
    if "access_token" not in result:
        raise GmailError("Google OAuth did not return an access token")
    return result



def complete_oauth(
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    safety_check: SafetyCheck | None = None,
    client_secret: str | None = None,
) -> GmailReadOnlyClient:
    """Finish the owner-approved OAuth flow and persist only the refresh token in Keychain."""
    tokens = exchange_authorization_code(client_id, code, redirect_uri, code_verifier, client_secret)
    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        raise GmailError("Google did not issue a refresh token; reconnect with offline consent")
    from . import gmail_credentials

    gmail_credentials.save_refresh_token(str(refresh_token))
    if safety_check is None:
        from .gmail_safety import safety_check as safety_check_impl

        safety_check = safety_check_impl
    return GmailReadOnlyClient(str(tokens["access_token"]), safety_check)


def client_from_keychain(
    client_id: str, safety_check: SafetyCheck | None = None, client_secret: str | None = None
) -> GmailReadOnlyClient:
    """Create a session from the Keychain refresh token; access tokens remain memory-only."""
    from . import gmail_credentials

    refresh_token = gmail_credentials.load_refresh_token()
    if not refresh_token:
        raise GmailError("Gmail is not connected")
    tokens = refresh_access_token(client_id, refresh_token, client_secret)
    if safety_check is None:
        from .gmail_safety import safety_check as safety_check_impl

        safety_check = safety_check_impl
    return GmailReadOnlyClient(str(tokens["access_token"]), safety_check)


def disconnect_gmail() -> None:
    """Remove the locally stored refresh token. The owner should also revoke Atlas in Google Account permissions."""
    from . import gmail_credentials

    gmail_credentials.delete_refresh_token()


class GmailReadOnlyClient:
    """Minimal Gmail API reader. Every message and attachment requires its own gate."""

    def __init__(
        self, access_token: str, safety_check: SafetyCheck | None, timeout: int = 20
    ) -> None:
        if not access_token:
            raise ValueError("access_token is required")
        if safety_check is None:
            raise SafetyGateRequired("A safety checker is mandatory before Gmail content can be used")
        self._token = access_token
        self._safety_check = safety_check
        self._timeout = timeout

    def _get(self, path: str, query: dict[str, str] | None = None) -> dict[str, Any]:
        url = f"{API}/{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(  # noqa: S310
            url, headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code == HTTP_NOT_FOUND and path == "history":
                raise GmailHistoryExpired("Gmail history checkpoint expired; perform a bounded catch-up") from exc
            if exc.code in (HTTP_UNAUTHORIZED, HTTP_FORBIDDEN):
                raise GmailError("Gmail access denied; reconnect the read-only account") from exc
            raise GmailError(f"Gmail API request failed with HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise GmailError("Gmail API request failed") from exc

    def list_message_ids(
        self, query: str | None = None, page_token: str | None = None, max_results: int = 50
    ) -> tuple[list[str], str]:
        """List message IDs only; message content is fetched on demand."""
        if not 1 <= max_results <= MAX_PAGE_SIZE:
            raise ValueError(f"max_results must be between 1 and {MAX_PAGE_SIZE}")
        params = {"maxResults": str(max_results)}
        if query:
            params["q"] = query
        if page_token:
            params["pageToken"] = page_token
        result = self._get("messages", params)
        return [item["id"] for item in result.get("messages", [])], result.get("nextPageToken", "")

    def get_profile_history_id(self) -> str:
        """Read the current history cursor; the caller must persist it outside the message store."""
        result = self._get("profile")
        value = str(result.get("historyId") or "")
        if not value:
            raise GmailError("Gmail profile did not return a history cursor")
        return value

    def list_history(
        self, start_history_id: str, page_token: str | None = None, max_results: int = 100
    ) -> tuple[list[str], str, str]:
        """Return newly-added message IDs and the provider cursor; never stores the cursor locally."""
        if not start_history_id:
            raise ValueError("start_history_id is required")
        if not 1 <= max_results <= MAX_PAGE_SIZE:
            raise ValueError(f"max_results must be between 1 and {MAX_PAGE_SIZE}")
        params = {
            "startHistoryId": start_history_id,
            "historyTypes": "messageAdded",
            "maxResults": str(max_results),
        }
        if page_token:
            params["pageToken"] = page_token
        result = self._get("history", params)
        message_ids: list[str] = []
        seen: set[str] = set()
        for entry in result.get("history", []):
            for item in entry.get("messagesAdded", []):
                message_id = str((item.get("message") or {}).get("id") or "")
                if message_id and message_id not in seen:
                    seen.add(message_id)
                    message_ids.append(message_id)
        return message_ids, str(result.get("nextPageToken") or ""), str(result.get("historyId") or "")

    def search_messages(self, query: str, max_messages: int = 25) -> list[SafeGmailMessage]:
        """Search and return only messages whose content and every attachment pass the safety gate."""
        ids, _ = self.list_message_ids(query=query, max_results=max_messages)
        return [self.get_safe_message(message_id) for message_id in ids]

    def _walk_parts(self, part: dict[str, Any]) -> Iterator[dict[str, Any]]:
        yield part
        for child in part.get("parts", []):
            yield from self._walk_parts(child)

    @staticmethod
    def _decode(data: str) -> bytes:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))

    def _extract_message_parts(
        self, message_id: str, payload: dict[str, Any]
    ) -> tuple[dict[str, str], list[str], list[dict[str, str]], list[GmailAttachment]]:
        headers = {
            str(item.get("name", "")).lower(): str(item.get("value", ""))
            for item in payload.get("headers", [])
        }
        text_parts: list[str] = []
        attachment_refs: list[dict[str, str]] = []
        inline_attachments: list[GmailAttachment] = []
        for part in self._walk_parts(payload):
            body = part.get("body", {})
            filename = str(part.get("filename") or "")
            mime_type = str(part.get("mimeType") or "application/octet-stream")
            attachment_id = str(body.get("attachmentId") or "")
            if filename or attachment_id:
                safe_name = filename or "attachment"
                if attachment_id:
                    attachment_refs.append({
                        "attachment_id": attachment_id,
                        "filename": safe_name,
                        "mime_type": mime_type,
                    })
                elif "data" in body:
                    data = self._decode(str(body["data"]))
                    metadata = {"message_id": message_id, "filename": safe_name, "mime_type": mime_type}
                    if not self._safety_check("attachment", data, metadata):
                        raise UnsafeContent(f"Attachment {safe_name!r} failed its safety check")
                    inline_attachments.append(GmailAttachment(message_id, "", safe_name, mime_type, data))
                else:
                    raise UnsafeContent(f"Attachment {safe_name!r} could not be inspected")
            elif body.get("data") and mime_type in ("text/plain", "text/html"):
                decoded = self._decode(body["data"])
                text_parts.append(decoded.decode("utf-8", "replace"))
        return headers, text_parts, attachment_refs, inline_attachments

    def get_safe_message(self, message_id: str) -> SafeGmailMessage:
        """Fetch and safety-check the complete message before exposing any extracted text."""
        if not message_id or "/" in message_id:
            raise ValueError("invalid Gmail message id")
        raw = self._get(f"messages/{urllib.parse.quote(message_id, safe='')}", {"format": "full"})
        headers, text_parts, attachment_refs, inline_attachments = self._extract_message_parts(
            message_id, raw.get("payload", {})
        )
        message_bytes = json.dumps(
            {"headers": headers, "text_parts": text_parts, "attachment_refs": attachment_refs},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if not self._safety_check("email", message_bytes, {"message_id": message_id, "headers": headers}):
            raise UnsafeContent(f"Email {message_id} failed its safety check")
        safe_attachments = tuple(inline_attachments) + tuple(
            self.get_safe_attachment(message_id, item["attachment_id"], item["filename"], item["mime_type"])
            for item in attachment_refs
        )
        return SafeGmailMessage(
            message_id=message_id,
            thread_id=str(raw.get("threadId", "")),
            history_id=str(raw.get("historyId", "")),
            internal_date=str(raw.get("internalDate", "")),
            headers=headers,
            text_parts=tuple(text_parts),
            attachments=safe_attachments,
        )

    def get_safe_attachment(
        self, message_id: str, attachment_id: str, filename: str, mime_type: str
    ) -> GmailAttachment:
        """Fetch one attachment and independently safety-check its bytes before release."""
        if not message_id or not attachment_id:
            raise ValueError("message_id and attachment_id are required")
        result = self._get(
            f"messages/{urllib.parse.quote(message_id, safe='')}/attachments/"
            f"{urllib.parse.quote(attachment_id, safe='')}"
        )
        data = self._decode(str(result.get("data", "")))
        metadata = {"message_id": message_id, "filename": filename, "mime_type": mime_type}
        if not self._safety_check("attachment", data, metadata):
            raise UnsafeContent(f"Attachment {filename!r} failed its safety check")
        return GmailAttachment(message_id, attachment_id, filename, mime_type, data)
