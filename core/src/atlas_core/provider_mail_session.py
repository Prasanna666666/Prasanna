"""Ephemeral owner-bound provider mail links and exact search selections; never index or store mailbox contents."""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .identity import write_durably
from .provider_mail_oauth import MailCredentials
from .provider_mail_search import MailSelection, ProviderMailSearch, ProviderMessage

_SELECTION_SECONDS = 120
_MAX_SELECTIONS = 64  # one question and the pages open beside it each hold their own ticket


@dataclass(frozen=True)
class _Link:
    owner: str
    generation: str
    credentials: MailCredentials = field(repr=False)


@dataclass(frozen=True)
class _Result:
    link: _Link = field(repr=False)
    selection: MailSelection = field(repr=False)
    expires: float


class HistoryStore(Protocol):
    """Where the last-check times are kept between runs: rows of provider -> {owner, at}. `save` raises OSError when the write is not durable."""

    def load(self) -> object:
        """Load the stored mail session rows, returning them or None when there are none."""

    def save(self, rows: dict[str, dict[str, str]]) -> None:
        """Save the mail session rows."""


class FileHistory:
    """A plain JSON file written durably (fsync and rename). The website keeps its history sealed in protected storage instead."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> object:
        """Read the stored mail session rows from the file, or return None when the file does not exist."""
        if not self._path.exists():
            return None
        return json.loads(self._path.read_text(encoding="utf-8"))

    def save(self, rows: dict[str, dict[str, str]]) -> None:
        """Write the mail session rows to the file durably."""
        write_durably(self._path, json.dumps(rows))


_HISTORY_KEY_BYTES = 32
_NONCE_BYTES = 12
_HISTORY_AAD = b"atlas mail checks v1"  # binds the sealed blob to this use: it cannot be moved into another file's place as a different record


class SealedFileHistory:
    """UC-027: the Core's last-check times sealed (AES-256-GCM) in the Core's data folder, with a key derived from the mail index key.
    Same protection as the website's sealed history: without the key nothing is read, and a save that is not durable raises OSError."""

    def __init__(self, path: Path, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) != _HISTORY_KEY_BYTES:
            raise OSError("mail_history_not_cleared")
        self._path, self._aead = path, AESGCM(key)

    def load(self) -> object:
        """Read and decrypt the stored mail session rows and return them as parsed data."""
        try:
            blob = bytes.fromhex(self._path.read_text(encoding="ascii"))
            plain = self._aead.decrypt(blob[:_NONCE_BYTES], blob[_NONCE_BYTES:], _HISTORY_AAD)
            return json.loads(plain.decode("utf-8"))
        except (OSError, ValueError, InvalidTag):
            return None  # missing, damaged, moved or sealed with another key: no time is shown

    def save(self, rows: dict[str, dict[str, str]]) -> None:
        """Encrypt the mail session rows under a fresh nonce and write them to the file."""
        nonce = secrets.token_bytes(_NONCE_BYTES)
        sealed = nonce + self._aead.encrypt(nonce, json.dumps(rows).encode("utf-8"), _HISTORY_AAD)
        try:
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_durably(self._path, sealed.hex())
        except OSError as error:
            raise OSError("mail_history_not_cleared") from error


class ProviderMailSession:
    """One explicit in-memory link per provider. Reconnect after restart; no insecure token persistence fallback.

    UC-027: only the time of the last successful provider answer is kept (`history`, a store with the owner and the time, no token).
    After a restart it is shown as history only: the link itself is never restored, so no connection is implied.
    """

    def __init__(
        self,
        mail: ProviderMailSearch,
        *,
        clock: Callable[[], float] = monotonic,
        history: Path | HistoryStore | None = None,
        wall: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._mail, self._clock, self._wall = mail, clock, wall
        self._links: dict[str, _Link] = {}
        self._selected: dict[str, _Result] = {}
        self._last_ok: dict[str, datetime] = {}  # UC-027: when the provider last answered the current link
        self._accounts: dict[str, str] = {}  # UC-027: the address the provider named for the current link, in memory only
        self._history: HistoryStore | None = FileHistory(history) if isinstance(history, Path) else history
        self._stored: dict[str, tuple[str, datetime, str | None]] = (
            self._load()
        )  # provider -> (owner, time of the last successful answer, the address that answer was for)
        self._loaded: set[str] = set(self._stored)  # the stored times that were not refreshed since this start
        self._unsaved = False  # UC-027: the newest stored times could not be written, so a restart would not show them
        self._lock = threading.Lock()

    def history_saved(self) -> bool:
        """False when the last write of the check history failed."""
        return not self._unsaved

    def _load(self) -> dict[str, tuple[str, datetime, str | None]]:
        if self._history is None:
            return {}
        try:
            rows = self._history.load()
            if not isinstance(rows, dict):
                return {}
            return {
                provider: (
                    str(row["owner"]),
                    datetime.fromisoformat(str(row["at"])),
                    str(row["account"]) if isinstance(row.get("account"), str) else None,  # older histories name no account
                )
                for provider, row in rows.items()
                if provider in {"gmail", "outlook"} and isinstance(row, dict)
            }
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            return {}  # a damaged or unreadable history shows nothing rather than a guessed time

    def _save(self) -> bool:
        """True when the stored times are durable. A failure is not raised here: a sign-in or search still counts for this run."""
        if self._history is None:
            return True
        rows = {
            provider: {"owner": owner, "at": when.isoformat(), **({"account": account} if account else {})}
            for provider, (owner, when, account) in self._stored.items()
        }
        try:
            self._history.save(rows)
        except OSError:
            self._unsaved = True
            return False
        self._unsaved = False
        return True

    def _remember(self, owner: str, provider: str, when: datetime, account: str | None = None) -> None:
        """Called while holding the session lock. The time, and the address it was checked against, are kept for this run even when the write fails."""
        self._stored[provider] = (owner, when, account)
        self._loaded.discard(provider)
        self._save()

    def install(self, owner: str, credentials: MailCredentials, *, owner_current: Callable[[], bool]) -> None:
        """Store a mail link's credentials for the owner, if the owner is still current and the provider is known."""
        if not owner or credentials.provider not in {"gmail", "outlook"} or not owner_current():
            raise OSError("mail_connection_unavailable")
        with self._lock:
            now = self._clock()
            self._prune(now)
            if not owner_current() or now >= credentials.valid_until:
                raise OSError("mail_connection_unavailable")
            old = self._links.get(credentials.provider)
            if old is not None and old.owner != owner:
                raise OSError("mail_connection_unavailable")
            if old is not None:
                self._forget_results(old)
            self._links[credentials.provider] = _Link(owner, secrets.token_hex(16), credentials)
            self._last_ok[credentials.provider] = self._wall()
            self._remember(owner, credentials.provider, self._last_ok[credentials.provider])
            self._accounts.pop(credentials.provider, None)  # a new link names its account again

    def close(self) -> None:
        """Forget all links and selections held in memory."""
        with self._lock:
            self._links.clear()
            self._selected.clear()
            self._accounts.clear()

    def learn_account(self, owner: str, provider: str, *, owner_current: Callable[[], bool]) -> None:
        """Ask the provider which address this owner's current link is for (one request, at sign-in). A failed or silent answer leaves it unnamed."""
        with self._lock:
            link = self._links.get(provider)
        if link is None or link.owner != owner:
            return
        address = self._mail.account(provider, link.credentials.access_token, lambda: owner_current() and self._link_current(link))
        with self._lock:
            if self._links.get(provider) is link and address is not None:
                self._accounts[provider] = address
                stored = self._stored.get(provider)
                if stored is not None and stored[0] == owner:  # the stored check now names the address it was made for
                    self._stored[provider] = (owner, stored[1], address)
                    self._save()

    def account(self, owner: str, provider: str) -> str | None:
        """The address the provider named for this owner's current link; None when it did not say or there is no link."""
        with self._lock:
            link = self._links.get(provider)
            return self._accounts.get(provider) if link is not None and link.owner == owner else None

    def connected(self, owner: str, provider: str) -> bool:
        """Return whether the owner has a live link to the provider, after pruning expired links."""
        with self._lock:
            self._prune(self._clock())
            link = self._links.get(provider)
            return link is not None and link.owner == owner

    def last_ok(self, owner: str, provider: str) -> datetime | None:
        """When the provider last answered this owner's current link (its sign-in, a search or a read); None without a link."""
        return self._last_ok.get(provider) if self.connected(owner, provider) else None

    def last_check(self, owner: str, provider: str) -> tuple[datetime | None, bool]:
        """UC-027: the last successful check and whether it is history from before this restart. With a current link: (time, False).
        Without one: the stored time (True when it was stored before the restart), or (None, False) when nothing is stored for this owner."""
        if self.connected(owner, provider):
            return self._last_ok.get(provider), False
        with self._lock:
            stored = self._stored.get(provider)
            if stored is None or stored[0] != owner:
                return None, False
            return stored[1], provider in self._loaded

    def last_check_account(self, owner: str, provider: str) -> str | None:
        """UC-027 (identity): the address the last successful check was made for. The current sign-in's address, or the stored one
        for this owner after a restart; None when the provider named none or nothing is stored for this owner."""
        if self.connected(owner, provider):
            return self.account(owner, provider)
        with self._lock:
            stored = self._stored.get(provider)
            return stored[2] if stored is not None and stored[0] == owner else None

    def forget_history(self, owner: str, provider: str) -> bool:
        """UC-027: the owner clears the stored last-check time while no sign-in is connected. Returns False, and writes nothing, while a
        sign-in is connected. Raises OSError when the cleared state cannot be written durably: the time then stays as it was."""
        with self._lock:
            link = self._links.get(provider)
            if link is not None and link.owner == owner:
                return False
            stored = self._stored.get(provider)
            if stored is None or stored[0] != owner:
                return True  # nothing of this owner is stored, so nothing is written
            loaded = provider in self._loaded
            del self._stored[provider]
            self._loaded.discard(provider)
            if not self._save():
                self._stored[provider] = stored  # the stored time is still on disk and still shown
                if loaded:
                    self._loaded.add(provider)
                raise OSError("mail_history_not_cleared")
            return True

    def _answered(self, link: _Link) -> None:
        """UC-027: a selected read the provider answered moves this sign-in's last successful check. Only the current link counts."""
        provider = link.credentials.provider
        with self._lock:
            if self._links.get(provider) is not link:
                return  # disconnected or replaced while the read was in flight: no check is recorded for it
            stamp = self._wall()
            self._last_ok[provider] = stamp
            self._remember(link.owner, provider, stamp, self._accounts.get(provider))

    def grant_token(self, owner: str, provider: str) -> str | None:
        """The token that ends this owner's grant at the provider (the refresh token when kept); None without a current sign-in."""
        with self._lock:
            link = self._links.get(provider)
            if link is None or link.owner != owner:
                return None
            return link.credentials.refresh_token or link.credentials.access_token

    def revoke_at_provider(self, provider: str, token: str) -> bool:
        """Revoke the token at the mail provider and return whether the revocation succeeded."""
        return self._mail.revoke(provider, token)

    def disconnect(self, owner: str, provider: str) -> bool:
        """End this owner's sign-in and clear its saved check history, including after a restart.

        A restarted session has no in-memory link, but can still have this owner's
        persisted last-check record. Disconnect must clear that record too. If the
        durable write fails, keep the prior history visible and report failure.
        """
        with self._lock:
            link = self._links.get(provider)
            if link is not None:
                if link.owner != owner:
                    return True  # another owner's active link and history are untouched
                del self._links[provider]
                self._accounts.pop(provider, None)
                self._forget_results(link)

            stored = self._stored.get(provider)
            if stored is None or stored[0] != owner:
                return True
            loaded = provider in self._loaded
            del self._stored[provider]
            self._loaded.discard(provider)
            if not self._save():
                # The durable history still holds the owner's time: retain it in
                # memory and allow a later disconnect/clear to retry the write.
                self._stored[provider] = stored
                if loaded:
                    self._loaded.add(provider)
                return False
            return True

    def _forget_results(self, link: _Link) -> None:
        self._selected = {key: item for key, item in self._selected.items() if item.link is not link}

    def _prune(self, now: float) -> None:
        """Drop expired links and selections permanently. Called while holding the session lock."""
        self._links = {provider: link for provider, link in self._links.items() if now < link.credentials.valid_until}
        self._selected = {
            ticket: item for ticket, item in self._selected.items() if now < item.expires and self._links.get(item.link.credentials.provider) is item.link
        }

    def _link_current(self, link: _Link) -> bool:
        with self._lock:
            self._prune(self._clock())
            return self._links.get(link.credentials.provider) is link

    def search(self, owner: str, provider: str, phrase: str, *, owner_current: Callable[[], bool]) -> tuple[str, int, bool]:
        """Search the owner's connected mailbox for a phrase and return a ticket for the matches and their count."""
        with self._lock:
            self._prune(self._clock())
            link = self._links.get(provider)
        if link is None or link.owner != owner:
            raise OSError("mail_connection_unavailable")

        def current() -> bool:
            return owner_current() and self._link_current(link)

        credentials = link.credentials
        selection = self._mail.search(provider, credentials.access_token, credentials.scope, link.generation, phrase, current=current)
        if not current():
            raise OSError("mail_connection_unavailable")
        stamp = self._wall()
        key = secrets.token_hex(16)
        with self._lock:
            now = self._clock()
            self._prune(now)
            if self._links.get(provider) is not link:  # replaced or disconnected meanwhile: this search records no check for the current link
                raise OSError("mail_search_selection_unavailable")
            self._last_ok[provider] = stamp
            self._remember(link.owner, provider, stamp, self._accounts.get(provider))
            if len(self._selected) >= _MAX_SELECTIONS:
                del self._selected[next(iter(self._selected))]
            self._selected[key] = _Result(link, selection, now + _SELECTION_SECONDS)
        return key, len(selection.choices), selection.partial

    def _selection_current(self, ticket: str, chosen: _Result) -> bool:
        with self._lock:
            self._prune(self._clock())
            return self._selected.get(ticket) is chosen

    def may_deliver(self, owner: str, provider: str, ticket: str) -> bool:
        """Return whether a selected message ticket may be delivered for this owner and provider."""
        with self._lock:
            chosen = self._selected.get(ticket)
        return chosen is not None and chosen.link.owner == owner and chosen.link.credentials.provider == provider and self._selection_current(ticket, chosen)

    def access(self, owner: str, provider: str) -> tuple[str, Callable[[], bool]] | None:
        """This owner's live access token and whether its link still stands, for the Core's own mail copy; None without a link."""
        with self._lock:
            self._prune(self._clock())
            link = self._links.get(provider)
        if link is None or link.owner != owner:
            return None
        return link.credentials.access_token, lambda: self._link_current(link)

    def can_send(self, owner: str, provider: str) -> bool:
        """Whether this owner's live sign-in includes permission to send."""
        with self._lock:
            self._prune(self._clock())
            link = self._links.get(provider)
        return link is not None and link.owner == owner and link.credentials.can_send

    def message_ids(self, owner: str, provider: str, ticket: str) -> tuple[str, ...]:
        """The provider's message ids of a current search ticket of this owner; empty otherwise."""
        if not self.may_deliver(owner, provider, ticket):
            return ()
        with self._lock:
            chosen = self._selected.get(ticket)
            return () if chosen is None else chosen.selection.choices

    def open(
        self,
        owner: str,
        ticket: str,
        position: int,
        *,
        provider: str | None = None,
        owner_current: Callable[[], bool],
        allow_attachment_only: bool = False,
    ) -> tuple[ProviderMessage, Callable[[], bool]]:
        """Open a selected message by its ticket, fetching it from the provider after authorising the pick."""
        chosen, current = self._authorize_pick(owner, ticket, position, provider, owner_current)
        link = chosen.link
        credentials = link.credentials
        verified = self._mail.open(
            chosen.selection,
            chosen.selection.choices[position - 1],
            credentials.access_token,
            credentials.scope,
            link.generation,
            current=current,
            allow_attachment_only=allow_attachment_only,
        )
        if not current():
            raise OSError("mail_connection_unavailable")
        self._answered(link)
        # Caller must recheck the same fence before transmitting the selected source.
        return verified, current

    def original(
        self,
        owner: str,
        provider: str,
        ticket: str,
        position: int,
        *,
        owner_current: Callable[[], bool],
    ) -> tuple[str, bytes, Callable[[], bool]]:
        """The provider's message id and original bytes of one picked search result, under the same fences as `open`."""
        chosen, current = self._authorize_pick(owner, ticket, position, provider, owner_current)
        link = chosen.link
        identity = chosen.selection.choices[position - 1]
        raw = self._mail.original(chosen.selection, identity, link.credentials.access_token, link.credentials.scope, link.generation, current=current)
        self._answered(link)
        return identity, raw, current

    def attachments(  # noqa: PLR0913 - explicit ticket, original, part, scan selection and owner fence
        self,
        owner: str,
        provider: str,
        ticket: str,
        position: int,
        *,
        original_sha256: str,
        part: str | None,
        owner_current: Callable[[], bool],
        scan_page: int | None = None,
        all_parts: bool = False,
    ) -> tuple[dict[str, object], Callable[[], bool]]:
        """List the attachments of a selected message after authorising the pick and the owner's fence."""
        chosen, current = self._authorize_pick(owner, ticket, position, provider, owner_current)
        link = chosen.link
        result = self._mail.attachments(
            chosen.selection,
            chosen.selection.choices[position - 1],
            link.credentials.access_token,
            link.credentials.scope,
            link.generation,
            original_sha256=original_sha256,
            part=part,
            current=current,
            scan_page=scan_page,
            all_parts=all_parts,
        )
        self._answered(link)
        return result, current

    def _authorize_pick(
        self,
        owner: str,
        ticket: str,
        position: int,
        provider: str | None,
        owner_current: Callable[[], bool],
    ) -> tuple[_Result, Callable[[], bool]]:
        with self._lock:
            self._prune(self._clock())
            chosen = self._selected.get(ticket)
        if (
            chosen is None
            or chosen.link.owner != owner
            or (provider is not None and chosen.link.credentials.provider != provider)
            or type(position) is not int
            or not 1 <= position <= len(chosen.selection.choices)
        ):
            raise OSError("mail_selection_unavailable")

        def current() -> bool:
            return owner_current() and self._selection_current(ticket, chosen)

        return chosen, current
