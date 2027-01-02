"""Desktop provider connection coordinator. The signed client still owns the button and open-URL decision."""

from __future__ import annotations

import re
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from .gmail_sign_in import GmailSignIn
from .provider_mail_loopback import MailCallback
from .provider_mail_oauth import DesktopMailOAuth
from .provider_mail_session import ProviderMailSession

MailAnswer = Callable[[str, str, tuple[dict[str, Any], ...], str, Callable[[], bool]], dict[str, Any]]
MailCompare = Callable[[str, str, str, str, str, Callable[[], bool]], dict[str, Any]]
MailDomain = Callable[[str, str, dict[str, Any], Callable[[], bool]], tuple[dict[str, Any], Callable[[], bool]]]
MailLinkStatus = Literal["unavailable", "waiting", "connected", "not_connected"]
MailAttachmentAuthority = Callable[[str, Callable[[], bool]], Callable[[], bool] | None]
_ADDRESS = re.compile(r"[^\s@/]+@[^\s@/]+")  # the same shape as the DirectMailState.account pattern
_ADDRESS_MIN, _ADDRESS_MAX = 3, 254  # and its length bounds


@dataclass
class _SignIn:
    owner: str
    provider: str
    callback: MailCallback = field(repr=False)
    oauth: DesktopMailOAuth = field(repr=False)
    status: MailLinkStatus = "waiting"


class ProviderMailConnect:
    """One explicit desktop sign-in at a time; no browser auto-launch, persistent credentials, or phone access."""

    def __init__(
        self, sessions: ProviderMailSession, *, new_oauth: Callable[..., DesktopMailOAuth] = DesktopMailOAuth, sign_in: GmailSignIn | None = None
    ) -> None:
        self._sessions, self._new_oauth, self._sign_in = sessions, new_oauth, sign_in  # `sign_in`: where a Gmail sign-in is kept for the morning copy
        self._lock = threading.Lock()
        self._resume_lock = threading.Lock()
        self._active: _SignIn | None = None
        # connecting is the owner's consent to read, disconnecting withdraws it: the host turns both into the Mail source grants
        self.connected: Callable[[str, bool], None] | None = None  # (provider, whether the owner just signed in)
        self.forgotten: Callable[[str, str], None] | None = None  # (owner, provider)
        self._epoch = 0  # moves when a link is replaced by a new sign-in or ended, never when the same kept sign-in is resumed
        self._closed = False

    def begin(self, owner: str, provider: str, client_id: str, *, owner_current: Callable[[], bool], client_secret: str = "") -> str:
        """Start connecting a mail provider for the owner and return the link to open, if the owner is current."""
        if not owner or provider not in {"gmail", "outlook"} or not owner_current():
            raise OSError("mail_sign_in_unavailable")
        with self._lock:
            if not owner_current() or (self._active is not None and self._active.status == "waiting"):
                raise OSError("mail_sign_in_unavailable")
            lasting: dict[str, Any] = {} if self._sign_in is None else {"keep": self._sign_in.keep}
            oauth, callback = self._new_oauth(**lasting, **({"client_secret": client_secret} if client_secret else {})), MailCallback()
            try:
                url = oauth.begin(owner, provider, client_id, callback.port, current=owner_current)
                state = parse_qs(urlsplit(url).query)["state"][0]
                pending = _SignIn(owner, provider, callback, oauth)
                self._active = pending
                thread = threading.Thread(target=self._complete, args=(pending, state, owner_current), daemon=True, name="atlas-mail-sign-in")
                thread.start()
            except BaseException:
                self._active = None
                callback.close()
                raise
            return url

    def _complete(self, pending: _SignIn, state: str, owner_current: Callable[[], bool]) -> None:
        def current() -> bool:
            with self._lock:
                return self._active is pending and owner_current()

        status: MailLinkStatus = "not_connected"
        try:
            returned = pending.callback.receive(state, current=current)
            credentials = pending.oauth.finish(pending.owner, returned, current=current)
            with self._lock:
                if self._active is pending and owner_current():
                    self._sessions.install(pending.owner, credentials, owner_current=owner_current)
                    self._epoch += 1
                    status = "connected"
            if status == "connected" and self.connected is not None:
                self.connected(pending.provider, True)  # before "connected" is reported, so the first question can already read
        except OSError:
            pass  # fixed status; never surface or store the callback, codes or provider bodies
        finally:
            pending.callback.close()
            pending.oauth.cancel(pending.owner)
            with self._lock:
                if self._active is pending:
                    pending.status = status
        if status == "connected":
            self._sessions.learn_account(pending.owner, pending.provider, owner_current=owner_current)  # outside the lock: one provider request

    def resume(self, owner: str, *, owner_current: Callable[[], bool]) -> bool:
        """Connect Gmail again from the kept sign-in, after a restart or when the hour of access is over. True when it is connected."""
        if self._sign_in is None or not self._sign_in.kept():
            return False
        with self._lock:
            epoch = self._epoch
        self._sign_in.lapsed()  # a full hour from now, not what is left of the last one
        try:
            credentials = self._sign_in.credentials()  # one request to Google, outside the lock
            with self._lock:
                if self._closed or epoch != self._epoch or not self._sign_in.kept():
                    return False  # disconnected or replaced while the token was renewed
                self._sessions.install(owner, credentials, owner_current=owner_current)
        except OSError:
            return False
        if self.connected is not None:
            self.connected("gmail", False)
        self._sessions.learn_account(owner, "gmail", owner_current=owner_current)
        return True

    def ensure(self, owner: str, provider: str, *, owner_current: Callable[[], bool]) -> None:
        """Resume the kept sign-in when there is no live link. Silent when it cannot: the read that follows says it is not connected."""
        if provider != "gmail" or self._sign_in is None or not owner_current():
            return
        with self._resume_lock:  # a second install would drop the first caller's search tickets
            if not self._sessions.connected(owner, provider):
                self.resume(owner, owner_current=owner_current)

    def link_stamp(self, owner: str, provider: str, *, owner_current: Callable[[], bool]) -> int | None:
        """Which sign-in of this owner what was read from this provider belongs to; None without a live or kept one. No network."""
        if not owner_current():
            return None
        kept = provider == "gmail" and self._sign_in is not None and self._sign_in.kept()
        if not kept and not self._sessions.connected(owner, provider):
            return None
        with self._lock:
            return self._epoch

    def status(self, owner: str, provider: str, *, owner_current: Callable[[], bool]) -> MailLinkStatus:
        """Return the mail link status for the owner and provider, refusing if the owner is no longer current."""
        with self._lock:
            waiting = self._active is not None and (self._active.owner, self._active.provider) == (owner, provider) and self._active.status == "waiting"
        if not waiting:
            self.ensure(owner, provider, owner_current=owner_current)
        with self._lock:
            pending = self._active
            if not owner_current():
                return "unavailable"
            if pending is not None and (pending.owner, pending.provider) == (owner, provider) and pending.status == "waiting":
                return "waiting"
            return "connected" if self._sessions.connected(owner, provider) else "not_connected"

    def last_ok(self, owner: str, provider: str) -> datetime | None:
        """UC-027: when the provider last answered the current sign-in; None when it is not connected."""
        return self._sessions.last_ok(owner, provider)

    def last_check(self, owner: str, provider: str) -> tuple[datetime | None, bool]:
        """UC-027: the last successful check, and whether it is history from before the restart (no current sign-in)."""
        return self._sessions.last_check(owner, provider)

    def account(self, owner: str, provider: str) -> str | None:
        """UC-027: the address the provider named for the current sign-in; None when it did not say."""
        return self._sessions.account(owner, provider)

    def last_check_account(self, owner: str, provider: str) -> str | None:
        """UC-027: the address the last successful check was made for; None when not named."""
        return self._sessions.last_check_account(owner, provider)

    def find(self, owner: str, provider: str, phrase: str, *, owner_current: Callable[[], bool]) -> tuple[str, int, bool]:
        """One provider search for the owner's connected account: (ticket, count, partial). Only a connected account can be searched."""
        self.ensure(owner, provider, owner_current=owner_current)
        return self._sessions.search(owner, provider, phrase, owner_current=owner_current)

    def read(self, owner: str, provider: str, ticket: str, position: int, *, owner_current: Callable[[], bool]) -> tuple[Any, Callable[[], bool]]:
        """The text of one message from a search ticket, and the fence the caller must recheck immediately before delivering it."""
        item, _ = self._sessions.open(owner, ticket, position, provider=provider, owner_current=owner_current, allow_attachment_only=True)
        return item, lambda: self._sessions.may_deliver(owner, provider, ticket) and owner_current()

    def original(self, owner: str, provider: str, ticket: str, position: int, *, owner_current: Callable[[], bool]) -> tuple[str, bytes, Callable[[], bool]]:
        """One picked result as (message id, original bytes, delivery fence), for exact local matching."""
        identity, raw, _ = self._sessions.original(owner, provider, ticket, position, owner_current=owner_current)
        return identity, raw, lambda: self._sessions.may_deliver(owner, provider, ticket) and owner_current()

    def history_saved(self) -> bool:
        """Return whether the connection history has been saved."""
        return self._sessions.history_saved()

    def forget_history(self, owner: str, provider: str) -> bool:
        """UC-027: clear the stored last-check time while no sign-in is connected. False while connected (nothing changed); OSError when not durable."""
        return self._sessions.forget_history(owner, provider)

    def disconnect(self, owner: str, provider: str) -> bool:
        """Ends the sign-in and any sign-in still waiting. False when the stored last-check time could not be cleared durably."""
        return self.disconnect_revoking(owner, provider)[0]

    def disconnect_revoking(self, owner: str, provider: str) -> tuple[bool, bool]:
        """Asks the provider to end the grant (best effort, before local cleanup), then drops the local sign-in either way.
        Returns (cleared, revoked): revoked is False only when the grant existed and Google did not confirm its end."""
        token = self._sessions.grant_token(owner, provider)
        if token is None and provider == "gmail" and self._sign_in is not None:
            token = self._sign_in.refresh_token()  # no live link (restart, or the hour is over): the kept grant is still ended at Google
        revoked = token is None or self._sessions.revoke_at_provider(provider, token)
        with self._lock:
            pending = self._active
            if pending is None or (pending.owner, pending.provider) != (owner, provider):
                pending = None
            else:
                self._active = None
            cleared = self._sessions.disconnect(owner, provider)
            self._epoch += 1
            if self._sign_in is not None and provider == "gmail":
                cleared = self._sign_in.forget() and cleared  # under the lock, so a resume in flight cannot install after this
        if pending is not None:
            pending.callback.close()
            pending.oauth.cancel(owner)
        if self.forgotten is not None:
            self.forgotten(owner, provider)
        return cleared, revoked

    def close(self) -> None:
        """Cancel any pending connection and close the session store."""
        with self._lock:
            pending, self._active = self._active, None
            self._closed = True
            self._sessions.close()
        if pending is not None:
            pending.callback.close()
            pending.oauth.cancel(pending.owner)


class DesktopMailPort:
    """Fixed desktop routes for release-configured public clients. No provider token or remote URL enters the UI."""

    def __init__(
        self,
        client_ids: Mapping[str, str],
        sessions: ProviderMailSession,
        connect: ProviderMailConnect,
        *,
        answer: MailAnswer | None = None,
        compare: MailCompare | None = None,
        domain: MailDomain | None = None,
        attachment_authority: MailAttachmentAuthority | None = None,
    ) -> None:
        self._client_ids, self._sessions, self._connect = dict(client_ids), sessions, connect
        self._answer, self._compare, self._domain = answer, compare, domain
        self._attachment_authority = attachment_authority

    def close(self) -> None:
        """Close the connection store."""
        self._connect.close()

    def ensure(self, owner: str, provider: str, *, owner_current: Callable[[], bool]) -> None:
        """Resume the kept sign-in when there is no live link."""
        self._connect.ensure(owner, provider, owner_current=owner_current)

    def on_link_change(self, connected: Callable[[str, bool], None], forgotten: Callable[[str, str], None]) -> None:
        """Call these when a mail account is connected and when the owner disconnects one."""
        self._connect.connected, self._connect.forgotten = connected, forgotten

    def linked(self, owner: str, provider: str) -> bool:
        """Whether this provider has a live sign-in now. No network."""
        return self._sessions.connected(owner, provider)

    def link_stamp(self, owner: str, provider: str, current: Callable[[], bool]) -> int | None:
        """The sign-in that evidence read now belongs to; None when there is none. No network."""
        return self._connect.link_stamp(owner, provider, owner_current=current)

    def message_ids(self, owner: str, provider: str, ticket: str) -> tuple[str, ...]:
        """The provider's ids behind a search ticket, so a message already read is not downloaded again. No network."""
        return self._sessions.message_ids(owner, provider, ticket)

    def evidence_preview(self, owner: str, provider: str, ticket: str, position: int, current: Callable[[], bool]) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Internal evidence read: checked MIME text and inert headers for chat/pages, never a public API response."""
        item, still_current = self._sessions.open(owner, ticket, position, provider=provider, owner_current=current, allow_attachment_only=True)
        if not still_current():
            raise OSError("mail_evidence_selection_changed")
        return {
            "message_id": item.message_id,
            "original_sha256": item.original_sha256,
            "text": item.text,
            "subject": item.subject,
            "sender": item.sender,
            "date": item.date,
        }, still_current

    def _check_fields(self, owner: str, provider: str) -> dict[str, Any]:
        """UC-027: the Core's own last check time and account for the status reply (both null when unknown). The account is sent only when it has the address shape the contract allows."""
        when, _history = self._sessions.last_check(owner, provider)
        account = self._sessions.last_check_account(owner, provider)  # after a restart, the address the stored check was made for
        if account is not None and (not _ADDRESS_MIN <= len(account) <= _ADDRESS_MAX or not _ADDRESS.fullmatch(account)):
            account = None
        fields: dict[str, Any] = {"last_check": when.isoformat() if when is not None else None, "account": account}
        if not self._sessions.history_saved():
            fields["last_check_saved"] = False  # the time will not survive a restart; the owner is told
        return fields

    def request(
        self,
        owner: str,
        provider: str,
        operation: str,
        body: dict[str, Any],
        current: Callable[[], bool],
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Make a request to the provider, failing with a connection error when the owner is no longer current."""
        if not current():
            raise OSError("mail_connection_unavailable")
        client_id = self._client_ids.get(provider)
        if operation == "status":
            state = "not_configured" if not client_id else self._connect.status(owner, provider, owner_current=current)
            return {"status": state, **self._check_fields(owner, provider)}, current
        if not client_id:
            raise OSError("mail_connection_unavailable")
        if operation == "begin":
            url = self._connect.begin(owner, provider, client_id, owner_current=current)
            return {"authorization_url": url}, lambda: self._connect.status(owner, provider, owner_current=current) == "waiting"
        if operation == "disconnect":
            if not self._connect.disconnect(owner, provider):
                raise OSError("mail_history_not_cleared")
            return {"status": "not_connected"}, current
        if operation == "search":
            ticket, count, partial = self._connect.find(owner, provider, body["query"], owner_current=current)
            return {"ticket": ticket, "count": count, "partial": partial}, lambda: self._sessions.may_deliver(owner, provider, ticket) and current()
        if operation == "attachments":
            authority = None if self._attachment_authority is None else self._attachment_authority(owner, current)
            if authority is None:
                raise OSError("mail_attachment_unavailable")
            return self._sessions.attachments(
                owner,
                provider,
                body["ticket"],
                body["position"],
                original_sha256=body["original_sha256"],
                part=body.get("part"),
                owner_current=authority,
                scan_page=body.get("scan_page"),
                all_parts=body.get("all_parts", False),
            )
        if operation not in {"preview", "ask", "compare", "ask-with-domain"}:
            raise OSError("mail_connection_unavailable")
        return self._read_selected(owner, provider, operation, body, current)

    def _read_selected(  # noqa: PLR0912 - each branch is a separately permissioned provider operation
        self,
        owner: str,
        provider: str,
        operation: str,
        body: dict[str, Any],
        current: Callable[[], bool],
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        item, still_current = self._sessions.open(
            owner, body["ticket"], body["position"], provider=provider, owner_current=current, allow_attachment_only=operation in {"preview", "ask"}
        )
        if operation == "preview":
            info: dict[str, Any] = {"text": item.text, "original_sha256": item.original_sha256}
            if item.subject is not None:
                info["subject"] = item.subject
            if item.attachment_only:
                info["attachment_only"] = True
            return info, still_current
        if not secrets.compare_digest(item.original_sha256, body["original_sha256"]):
            raise OSError("mail_preview_changed")
        exact_current = still_current
        if operation == "ask" and self._answer is not None:
            attachment_current = None if self._attachment_authority is None else self._attachment_authority(owner, still_current)
            if attachment_current is None:
                attachment_result, attachment_current = {"choices": [], "blocked": 0}, still_current
            else:
                try:
                    attachment_result, attachment_current = self._sessions.attachments(
                        owner,
                        provider,
                        body["ticket"],
                        body["position"],
                        original_sha256=item.original_sha256,
                        part=None,
                        owner_current=attachment_current,
                        all_parts=True,
                    )
                except OSError as exc:
                    if str(exc) != "mail_attachment_unavailable":
                        raise
                    attachment_result, attachment_current = {"choices": [], "blocked": 1}, still_current
            if not attachment_current():
                raise OSError("mail_evidence_selection_changed")
            raw_choices = attachment_result.get("choices", [])
            choices = raw_choices if isinstance(raw_choices, list) else []
            extracts = tuple(
                {
                    "name": choice.get("name", "Attachment"),
                    "text": choice["text"],
                    "partial": bool(choice.get("partial")),
                }
                for choice in choices
                if isinstance(choice, dict) and choice.get("status") == "previewed" and isinstance(choice.get("text"), str)
            )
            if attachment_result.get("blocked") or attachment_result.get("omitted") or len(extracts) != len(choices):
                extracts = (*extracts, {"name": "Unreadable or omitted attachment", "text": "", "partial": True})
            result = self._answer(item.text, item.original_sha256, tuple(extracts), body["question"], attachment_current)
            exact_current = attachment_current
        elif operation == "compare" and self._compare is not None:
            result = self._compare(item.text, item.original_sha256, body["text"], body["document_sha256"], body["question"], still_current)
        elif operation == "ask-with-domain" and self._domain is not None:
            result, exact_current = self._domain(item.text, item.original_sha256, body, still_current)
        else:
            raise OSError("mail_connection_unavailable")
        if not exact_current():
            raise OSError("mail_evidence_selection_changed")
        # Refresh only the already-selected MIME original. No Ask question, local file or private domain content goes to the provider.
        checked, same_pick = self._sessions.open(owner, body["ticket"], body["position"], provider=provider, owner_current=still_current)
        if not secrets.compare_digest(checked.original_sha256, item.original_sha256):
            raise OSError("mail_preview_changed")
        return result, lambda: same_pick() and exact_current() and same_pick()
