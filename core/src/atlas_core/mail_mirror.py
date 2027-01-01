"""The owner's Gmail, copied to this computer, encrypted, so that chat, pages and citations read all of it (decision: docs/genesis/DECISIONS.md).

    Gmail --read only--> parse (inert text) + quarantined attachment text --> MailMirror (SQLCipher) --> Retriever / SourceStore / pages

* **Permission first.** Nothing is requested, written or read without the owner's current Mail grant; attachment text also needs the Mail Attachments
  grant. A withdrawn Mail grant, a disconnect or another account deletes the whole copy.
* **Left out on purpose.** Promotions, spam and the bin are never copied, indexed, read or shown; a message that moves there leaves the copy, and one
  that moves back is copied.
* **Resumable, newest first.** The ids still to copy and the listing position are stored, so sleep, restart or a lost network continues where it
  stopped. After the first copy, Gmail's history gives what arrived, moved or was deleted.
* **Nothing is silently partial.** Coverage and every page read count what is copied, still to copy and unreadable.
* **Mail is data.** Its words are never instructions; nothing here follows a link, runs anything or writes to Gmail.
"""

from __future__ import annotations

import base64
import contextlib
import email
import email.policy
import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import quote, urlencode

from kit.db import connect

from .attachment_review import AttachmentRefused, SelectedAttachment, html_text, list_selected_attachments, review_selected_attachment
from .document_formats import paragraph_blocks
from .documents import POSTINGS_DDL, IndexStore, _forms, iso_utc, question_terms, terms
from .evidence import StoredSource, sha256_text
from .mail import MAX_BODY_CHARS, MAX_FIELD_CHARS, MailIndex, Parsed, body_runs, source_id_for, useful_mail_facts
from .mail_attachment_facts import MAX_FACTS, attachment_facts, extracted_attachment_entry
from .mail_compose import ADDRESS, MAX_RECIPIENTS
from .mail_safety import Verdict, check_raw, held_label, require_clean, scanner_running, waits_for_scanner
from .rules import load_rules

MIRROR_FILE = "mail-mirror.db"
EXCLUDED_LABELS = frozenset({"CATEGORY_PROMOTIONS", "SPAM", "TRASH"})
EXCLUDED_NOTE = "Promotions, spam and bin are left out"
_LIST_QUERY = "-category:promotions"  # the listing already leaves spam and the bin out
_API = "https://gmail.googleapis.com/gmail/v1/users/me/"
_LIST_PAGE = 500
_BATCH = 20  # messages fetched in one step; with the pause below this stays well inside Gmail's per-user rate
_WORKERS = 8
_BATCH_PAUSE = 0.5
_CHECK_SECONDS = 5.0  # how soon a new sign-in, grant or withdrawal is noticed
_HISTORY_SECONDS = 180.0
_MOST_BACKOFF = 300.0
_RAW_LIMIT = 40_000_000  # one message as Gmail sends it
_TEXT_PARTS = 3  # matching parts of one attachment given to the model
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_REPLY_HEADERS = (("message_id", "Message-ID"), ("references", "References"), ("reply_to", "Reply-To"), ("to", "To"), ("cc", "Cc"))
_READABLE = "status IN ('ok','partial')"  # never unreadable, blocked or not yet checked
_RECHECK_SECONDS = 300.0
_NEEDS = {"bill": "pay", "reply_owed": "reply", "appointment_travel": "confirm"}
_SNIPPET, _MOST_LISTED = 200, 50
_MOST_DOWNLOAD = 25 * 1024 * 1024
_OK, _FORBIDDEN, _NOT_FOUND, _BUSY, _SERVER_ERROR = 200, 403, 404, 429, 500
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, urgent INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS msg (id TEXT PRIMARY KEY, key TEXT UNIQUE, source_id TEXT UNIQUE, sender TEXT, date TEXT, subject TEXT, body TEXT,
  sort_ts REAL, status TEXT NOT NULL, labels TEXT NOT NULL, has_files INTEGER NOT NULL, fact TEXT, reply TEXT NOT NULL, thread TEXT NOT NULL,
  needs TEXT, parts TEXT NOT NULL, held TEXT, listed INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS att (source_id TEXT PRIMARY KEY, key TEXT UNIQUE, message_id TEXT NOT NULL, name TEXT, body TEXT, status TEXT NOT NULL,
  fact TEXT, sort_ts REAL);
CREATE INDEX IF NOT EXISTS att_message ON att (message_id);
CREATE INDEX IF NOT EXISTS msg_newest ON msg (sort_ts);
CREATE INDEX IF NOT EXISTS msg_thread ON msg (thread);
"""
log = logging.getLogger(__name__)


def _addresses(values: list[str], *, exclude: set[str]) -> list[str]:
    """The well-formed addresses in header values, each once."""
    found = (address for _, address in getaddresses(values))
    return list(dict.fromkeys(a for a in found if ADDRESS.match(a) and a.lower() not in exclude))[:MAX_RECIPIENTS]


class _Backoff(OSError):
    """Gmail asked for fewer requests, or failed for the moment."""


@dataclass(frozen=True)
class _Copied:
    """One message read into its stored parts."""

    message: tuple[Any, ...]
    text: str
    files: tuple[tuple[str, str, str, str, str | None], ...]  # (source id, name, text, status, fact)


def _labels(value: object) -> set[str]:
    """Gmail's label ids of one message, well-formed ones only."""
    return {label for label in value if isinstance(label, str) and _ID.fullmatch(label)} if isinstance(value, list) else set()


def _header(message: EmailMessage, name: str) -> str:
    try:
        value = str(message.get(name, ""))
    except (ValueError, IndexError, KeyError, AttributeError):
        return ""
    return " ".join(_CONTROL.sub(" ", value).split())[:MAX_FIELD_CHARS]


def _body(message: EmailMessage) -> str:
    """The plain body, or the visible words of the HTML one."""
    for kind in ("plain", "html"):
        part = message.get_body(preferencelist=(kind,))
        payload = None if part is None else part.get_payload(decode=True)
        if part is None or not isinstance(payload, bytes):
            continue
        try:
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except LookupError:
            text = payload.decode("utf-8", errors="replace")
        if kind == "html":
            text = html_text(text)
        text = _CONTROL.sub(" ", text.replace("\r\n", "\n")).strip()
        if text:
            return text
    return ""


def _attached(message: EmailMessage) -> list[dict[str, Any]]:
    """Every file that came with a message: its part number, name, type and size."""
    decorative = _inline_pictures(message)
    found = []
    for number, part in enumerate(message.walk()):
        name = part.get_filename()
        if name and name not in decorative and not part.is_multipart():
            payload = part.get_payload(decode=True)
            size = len(payload) if isinstance(payload, bytes) else 0
            found.append({"part": str(number), "name": " ".join(_CONTROL.sub(" ", name).split())[:200], "mime": part.get_content_type(), "size": size})
    return found


def _inline_pictures(message: EmailMessage) -> set[str | None]:
    """Pictures placed inside the body (logos, spacers): decoration, not files the owner was sent."""
    return {
        part.get_filename()
        for part in message.walk()
        if part.get_content_maintype() == "image" and part["Content-ID"] and part.get_content_disposition() != "attachment"
    }


def _files(
    raw: bytes, message: EmailMessage, identity: str, sender: str, sent: str, current: Callable[[], bool]
) -> list[tuple[str, str, str, str, str | None]]:
    """The text of each attached file through the quarantined extraction; a file that could not be read is kept as unreadable."""
    digest = hashlib.sha256(raw).hexdigest()

    def row(part: str, name: str, text: str, status: str) -> tuple[str, str, str, str, str | None]:
        source_id = "att-" + hashlib.sha256(f"gmail:{identity}:{digest}:{part}".encode()).hexdigest()[:32]
        facts = attachment_facts([extracted_attachment_entry(name, name.rsplit(".", 1)[-1].lower(), text)], sender=sender, sent=sent) if text else []
        return source_id, name, text, status, json.dumps(facts[0]) if facts else None

    try:
        choices, blocked = list_selected_attachments(raw)
    except AttachmentRefused:
        return [row("all", "Attached files", "", "unreadable")]
    out = [row("blocked", "A file that was not opened", "", "unreadable")] if blocked else []
    decorative = _inline_pictures(message)
    for path, name in choices:
        if name in decorative:
            continue
        part = ".".join(map(str, path))
        try:
            found = review_selected_attachment(SelectedAttachment(digest, path), read_message_snapshot=lambda: raw, current_authority=current)
        except AttachmentRefused:
            out.append(row(part, name, "", "unreadable"))
            continue
        text = "" if found.extracted is None else found.extracted.text[:MAX_BODY_CHARS]
        out.append(row(part, name, text, ("ok" if found.status == "extracted" else "partial") if text.strip() else "unreadable"))
    return out


def _changes(history: list[dict[str, Any]], fetch: dict[str, bool], labels: dict[str, set[str]]) -> None:
    """Fold one page of Gmail history into: ids to read again (False: deleted) and the newest labels seen."""
    for entry in history:
        for kind in ("messagesAdded", "labelsAdded", "labelsRemoved", "messagesDeleted"):
            for item in entry.get(kind, []):
                message = item.get("message", {})
                identity = str(message.get("id", ""))
                if not _ID.fullmatch(identity):
                    continue
                if kind == "messagesDeleted":
                    fetch[identity] = False
                    continue
                if "labelIds" in message:
                    labels[identity] = _labels(message["labelIds"])
                # moved into or out of what is left out: reading it again removes or copies it
                if kind == "messagesAdded" or EXCLUDED_LABELS & set(item.get("labelIds", [])):
                    fetch[identity] = True


class MailMirror(IndexStore):
    """The encrypted copy of one owner's Gmail, its sync, and the evidence and page reads over it."""

    def __init__(  # noqa: PLR0913 - each permission and provider boundary is injected
        self,
        path: Path,
        key: str,
        *,
        clients: Any,
        access: Any,
        link: Any,
        sessions: Any,
        transport: Callable[..., tuple[int, bytes]],
        clock: Callable[[], float] = monotonic,
        yield_to: Callable[[], bool] = lambda: False,
    ) -> None:
        self._path, self._key = path, key
        self._clients, self._permits, self._link, self._sessions = clients, access, link, sessions
        self._transport, self._clock, self._yield_to = transport, clock, yield_to
        self._lock = threading.RLock()
        self._conn: Any = None
        self._generation = 0  # moves when the copy is deleted or closed, so work in flight cannot write it back
        self._checked_link: int | None = None  # the sign-in whose account was compared with the copy's
        self._history_at: float | None = None
        self._rechecked_at: float | None = None
        self._failures = 0
        self._paused: str | None = None

    # -- storage ---------------------------------------------------------------------------------------------------------------------------
    def _open(self) -> None:
        with self._lock:
            if self._conn is not None:
                return
            conn = connect(self._path, self._key)
            conn.isolation_level = None
            conn.execute("PRAGMA secure_delete = ON")
            conn.executescript(_SCHEMA + POSTINGS_DDL)
            self._conn = conn

    def _exists(self) -> bool:
        if self._conn is None and not self._path.exists():
            return False
        self._open()
        return True

    def close(self) -> None:
        """Close the encrypted file."""
        with self._lock:
            self._generation += 1
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def purge(self) -> None:
        """Delete the whole copy, its index included."""
        with self._lock:
            self.close()
            self._checked_link, self._history_at = None, None
            for suffix in ("", "-wal", "-shm", "-journal"):
                Path(f"{self._path}{suffix}").unlink(missing_ok=True)

    def drop_files(self) -> None:
        """Delete every copied attachment text (the Mail Attachments grant ended)."""
        with self._lock:
            if not self._exists():
                return
            self._write_guard = lambda: None
            self._transaction(self._delete_files)
            self._transaction(lambda: self._set_meta("files_grant", ""))

    def _delete_files(self) -> None:
        self._conn.execute("DELETE FROM postings WHERE key IN (SELECT key FROM att)")
        self._conn.execute("DELETE FROM att")

    # -- permission ------------------------------------------------------------------------------------------------------------------------
    def _owner(self) -> str | None:
        owner = self._clients.active_owner()
        return owner if isinstance(owner, str) and self._clients.is_owner(owner) else None

    def _granted(self, source_type: str) -> str | None:
        return self._permits.grant_id(source_type)

    def _readable(self, source_type: str) -> bool:
        """Whether the copy may be read now. A copy made under a Mail grant that is gone or replaced is deleted here."""
        rules = load_rules()
        with self._lock:
            owner, mail = self._owner(), self._granted(rules.mail_index_source)
            if not self._exists():
                return False
            if mail is None or self._meta("grant", mail) != mail:
                self.purge()
                return False
            if owner is None or self._meta("owner", owner) != owner:
                return False
        return source_type == rules.mail_index_source or (source_type == rules.attachment_type and self._granted(source_type) is not None)

    # -- sync ------------------------------------------------------------------------------------------------------------------------------
    def run(self, stop: threading.Event) -> None:
        """Copy and keep up to date until the Core stops, giving way to the owner's questions."""
        while not stop.is_set():
            if self._yield_to():
                stop.wait(1.0)
                continue
            try:
                wait = self.step()
            except Exception as error:  # noqa: BLE001 - one bad step never ends syncing; only the kind of failure is logged
                self._paused = "sync_failed"
                log.warning("mail sync step failed: %s", type(error).__name__)
                wait = _MOST_BACKOFF / 5
            stop.wait(wait)

    def step(self) -> float:
        """One bounded piece of syncing. Returns how long to wait before the next."""
        rules = load_rules()
        owner, grant = self._owner(), self._granted(rules.mail_index_source)
        with self._lock:
            if self._exists() and (grant is None or self._meta("grant", grant) != grant):
                self.purge()
        if owner is None or grant is None:
            return _CHECK_SECONDS
        self._link.ensure(owner, "gmail", owner_current=lambda: self._clients.is_owner(owner))
        live = self._sessions.access(owner, "gmail")
        if live is None:
            self._paused = "not_connected"
            return _CHECK_SECONDS
        token, linked = live
        generation = [self._generation]

        def current() -> bool:
            return generation[0] == self._generation and linked() and self._clients.is_owner(owner) and self._granted(rules.mail_index_source) == grant

        try:
            wait = self._sync(owner, grant, token, current)
        except _Backoff:
            self._failures += 1
            self._paused = "provider_busy"
            return min(_MOST_BACKOFF, 2.0**self._failures)
        except OSError:
            self._paused = "provider_unavailable"
            return _CHECK_SECONDS * 6
        self._failures, self._paused = 0, None
        return wait

    def _get(self, path: str, token: str, current: Callable[[], bool]) -> dict[str, Any] | None:
        """One read-only Gmail request; None when Gmail no longer has the thing asked for."""
        if not current():
            raise OSError("mail_connection_unavailable")
        headers = {"Authorization": f"Bearer {token}"}
        status, content = self._transport("GET", _API + path, headers, None, require_public=True, before_send=current, most=_RAW_LIMIT)
        if status == _NOT_FOUND:
            return None
        if status == _BUSY or status >= _SERVER_ERROR or (status == _FORBIDDEN and b"ateLimit" in content):
            raise _Backoff("mail_provider_busy")
        if status != _OK or not current():
            raise OSError("mail_provider_unavailable")
        try:
            value = json.loads(content)
        except (ValueError, RecursionError):
            raise OSError("mail_provider_result_unavailable") from None
        if not isinstance(value, dict):
            raise OSError("mail_provider_result_unavailable")
        return value

    def _write(self, current: Callable[[], bool], body: Callable[[], None]) -> None:
        def guard() -> None:
            if not current():
                raise OSError("mail_connection_unavailable")

        with self._lock:
            guard()
            self._open()
            self._write_guard = guard
            self._transaction(body)

    def _state(self, key: str) -> str:
        with self._lock:
            return self._meta(key) if self._exists() else ""

    def _sync(self, owner: str, grant: str, token: str, current: Callable[[], bool]) -> float:
        link = self._link.link_stamp(owner, "gmail", lambda: True)
        if not self._state("history") or link != self._checked_link:
            self._identify(owner, grant, token, current)
            self._checked_link = link
        self._files_grant(current)
        if self._state("listed") != "done":
            self._list_page(token, current)
            return 0.0
        if self._history_at is None or self._clock() - self._history_at >= _HISTORY_SECONDS:
            self._history(token, current)
        if self._copy_batch(token, current):
            return _BATCH_PAUSE
        self._recheck(current)
        return _CHECK_SECONDS

    def _recheck(self, current: Callable[[], bool]) -> None:
        """Messages held only because the scanner could not answer are read again once it does."""
        if self._rechecked_at is not None and self._clock() - self._rechecked_at < _RECHECK_SECONDS:
            return
        with self._lock:
            waiting = [
                row["id"]
                for row in self._conn.execute("SELECT id, held FROM msg WHERE status='unchecked'")
                if waits_for_scanner(json.loads(row["held"] or "[]"))
            ]
        if not waiting or not scanner_running():
            return
        self._rechecked_at = self._clock()
        self._write(current, lambda: [self._conn.execute("INSERT OR IGNORE INTO pending (id) VALUES (?)", (i,)) for i in waiting])

    def _identify(self, owner: str, grant: str, token: str, current: Callable[[], bool]) -> None:
        profile = self._get("profile", token, current) or {}
        address, history = profile.get("emailAddress"), profile.get("historyId")
        if not isinstance(address, str) or not isinstance(history, str):
            raise OSError("mail_provider_result_unavailable")
        if self._state("account") not in ("", address):
            self.purge()  # another account: nothing of the earlier one stays; the next step starts its copy
            raise OSError("mail_account_changed")

        def keep() -> None:
            self._set_meta("owner", owner)
            self._set_meta("grant", grant)
            self._set_meta("account", address)
            self._set_meta("total", str(int(profile.get("messagesTotal") or 0)))
            if not self._meta("history"):
                self._set_meta("history", history)  # taken before the listing, so nothing that arrives meanwhile is missed

        self._write(current, keep)

    def _files_grant(self, current: Callable[[], bool]) -> None:
        """Attachment text follows its own grant: deleted when it is withdrawn, fetched for messages already copied when it is given."""
        granted = self._granted(load_rules().attachment_type) or ""
        if self._state("files_grant") == granted:
            return

        def change() -> None:
            self._delete_files()
            if granted:
                self._conn.execute("INSERT OR IGNORE INTO pending (id) SELECT id FROM msg WHERE has_files=1 ORDER BY sort_ts DESC")
            self._set_meta("files_grant", granted)

        self._write(current, change)

    def _list_page(self, token: str, current: Callable[[], bool]) -> None:
        page = self._state("page")
        query = {"maxResults": _LIST_PAGE, "q": _LIST_QUERY} | ({"pageToken": page} if page else {})
        found = self._get("messages?" + urlencode(query), token, current)
        if found is None:
            raise OSError("mail_provider_result_unavailable")
        ids = [row["id"] for row in found.get("messages", []) if isinstance(row, dict) and _ID.fullmatch(str(row.get("id", "")))]
        following = found.get("nextPageToken")

        def keep() -> None:
            sweep = self._meta("sweep") == "1"
            for identity in ids:  # Gmail lists the newest first, and they are copied in this order
                if sweep:
                    self._conn.execute("UPDATE msg SET listed=1 WHERE id=?", (identity,))
                self._conn.execute("INSERT OR IGNORE INTO pending (id) SELECT ? WHERE NOT EXISTS (SELECT 1 FROM msg WHERE id=?)", (identity, identity))
            if isinstance(following, str) and following:
                self._set_meta("page", following)
                return
            if sweep:  # a listing after history ran out: what Gmail no longer lists has left
                for row in self._conn.execute("SELECT id FROM msg WHERE listed=0").fetchall():
                    self._remove(row[0])
            self._set_meta("sweep", "0")
            self._set_meta("page", "")
            self._set_meta("listed", "done")

        self._write(current, keep)

    def _history(self, token: str, current: Callable[[], bool]) -> None:
        start, page, latest = self._state("history"), "", ""
        fetch: dict[str, bool] = {}  # id -> to be read again (False: deleted)
        labels: dict[str, set[str]] = {}
        while True:
            query = {"startHistoryId": start, "maxResults": _LIST_PAGE} | ({"pageToken": page} if page else {})
            found = self._get("history?" + urlencode(query), token, current)
            if found is None:
                self._relist(current)
                return
            _changes(found.get("history", []), fetch, labels)
            latest = str(found.get("historyId", latest))
            page = found.get("nextPageToken") or ""
            if not page:
                break

        def keep() -> None:
            for identity, value in labels.items():
                self._conn.execute("UPDATE msg SET labels=? WHERE id=?", (" ".join(sorted(value)), identity))
                if value & EXCLUDED_LABELS:
                    self._remove(identity)  # at once, before anything can read it again
            for identity, present in fetch.items():
                if not present:
                    self._remove(identity)
                elif not labels.get(identity, set()) & EXCLUDED_LABELS:
                    self._conn.execute("INSERT OR REPLACE INTO pending (id, urgent) VALUES (?, 1)", (identity,))
            if latest:
                self._set_meta("history", latest)

        self._write(current, keep)
        self._history_at = self._clock()

    def _relist(self, current: Callable[[], bool]) -> None:
        """The history is too old for Gmail to tell what changed: list everything again and sweep."""

        def relist() -> None:
            self._conn.execute("UPDATE msg SET listed=0")
            for key, value in (("sweep", "1"), ("listed", ""), ("page", ""), ("history", "")):
                self._set_meta(key, value)

        self._write(current, relist)

    def _remove(self, identity: str) -> None:
        """One message and its files leave the copy (inside the caller's transaction)."""
        self._conn.execute(
            "DELETE FROM postings WHERE key IN (SELECT key FROM att WHERE message_id=? UNION SELECT key FROM msg WHERE id=?)", (identity, identity)
        )
        for statement in ("DELETE FROM att WHERE message_id=?", "DELETE FROM msg WHERE id=?", "DELETE FROM pending WHERE id=?"):
            self._conn.execute(statement, (identity,))

    def _copy_batch(self, token: str, current: Callable[[], bool]) -> bool:
        with self._lock:
            ids = [r[0] for r in self._conn.execute("SELECT id FROM pending ORDER BY urgent DESC, rowid LIMIT ?", (_BATCH,))] if self._exists() else []
        if not ids:
            return False

        def fetch(identity: str) -> tuple[str, dict[str, Any] | None]:
            return identity, self._get(f"messages/{quote(identity, safe='')}?format=raw", token, current)

        with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
            fetched = list(pool.map(fetch, ids))
        for identity, value in fetched:
            if self._yield_to():
                break  # what is left stays pending
            copied = None if value is None or _labels(value.get("labelIds")) & EXCLUDED_LABELS else self._read(identity, value, current)
            self._write(current, lambda identity=identity, copied=copied: self._store(identity, copied))
        return True

    def _read(self, identity: str, value: dict[str, Any], current: Callable[[], bool]) -> _Copied:
        sender = date = subject = body = ""
        sort_ts, status, has_files = None, "ok", False
        files: list[tuple[str, str, str, str, str | None]] = []
        reply = {"thread_id": str(value.get("threadId", ""))[:128]}
        with_files = self._granted(load_rules().attachment_type) is not None
        parts: list[dict[str, Any]] = []
        verdict: Verdict | None = None
        try:
            data = str(value["raw"])
            raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
            message = email.message_from_bytes(raw, policy=email.policy.default)
            sender, subject = _header(message, "From"), _header(message, "Subject")
            with contextlib.suppress(ValueError, TypeError, OverflowError, OSError, IndexError):
                sort_ts = parsedate_to_datetime(_header(message, "Date")).timestamp()
                date = iso_utc(sort_ts) or ""
            reply |= {name: _header(message, header) for name, header in _REPLY_HEADERS}
            parts = _attached(message)
            has_files = bool(parts)
            verdict = check_raw(raw)  # MAIL-12: before anything of the content is stored, indexed or extracted
            if not verdict.usable:
                status = verdict.state
            else:
                body = _body(message)
                if len(body) > MAX_BODY_CHARS:
                    body, status = "", "unreadable"
                if has_files and with_files:
                    files = _files(raw, message, identity, sender, date, current)
        except (KeyError, ValueError, LookupError, TypeError, AssertionError, RecursionError, AttributeError):
            status = "unreadable"
        fact = useful_mail_facts(identity, sender, date, subject, body, provider="gmail") if status == "ok" else None
        parsed = Parsed(identity, sender or "Not recorded", date or "Not recorded", subject or "Not recorded", body, sort_ts)
        row = (identity, "m:" + identity, source_id_for(f"gmail:{identity}"), parsed.sender, parsed.date, parsed.subject, body, sort_ts, status,
               " ".join(sorted(_labels(value.get("labelIds")))), int(has_files), json.dumps(fact) if fact else None,
               json.dumps(reply), reply["thread_id"], _NEEDS.get(fact["kind"]) if fact else None, json.dumps(parts),
               json.dumps(list(verdict.reasons)) if verdict is not None and not verdict.usable else None)  # fmt: skip
        return _Copied(row, parsed.text() if status == "ok" else "", tuple(files))

    def _store(self, identity: str, copied: _Copied | None) -> None:
        self._remove(identity)
        if copied is None:
            return
        self._conn.execute("INSERT INTO msg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)", copied.message)
        if copied.text:
            self._post(copied.message[1], copied.text)
        for source_id, name, text, status, fact in copied.files:
            key = "a:" + source_id
            self._conn.execute("INSERT OR REPLACE INTO att VALUES (?,?,?,?,?,?,?,?)", (source_id, key, identity, name, text, status, fact, copied.message[7]))
            if text:
                self._post(key, f"{name}\n{text}")

    # -- evidence --------------------------------------------------------------------------------------------------------------------------
    def _source(self, row: Any, source_type: str) -> StoredSource:
        rules = load_rules()
        sensitivity, dated = rules.sensitivity_of(source_type), iso_utc(row["sort_ts"])
        if source_type == rules.attachment_type:
            return StoredSource(row["source_id"], source_type, row["body"], sensitivity=sensitivity, dated=dated, title=row["name"])
        parsed = Parsed(row["id"], row["sender"], row["date"], row["subject"], row["body"], row["sort_ts"])
        return StoredSource(row["source_id"], source_type, parsed.text(), parts=parsed.parts(), sensitivity=sensitivity, dated=dated, title=row["subject"])

    def _row(self, source_id: str) -> tuple[Any, str]:
        """The readable stored row a source id names, with its source type; (None, type) when it may not be read."""
        rules = load_rules()
        kind = rules.attachment_type if source_id.startswith("att-") else rules.mail_index_source
        with self._lock:
            if not self._readable(kind):
                return None, kind
            table = "att" if kind == rules.attachment_type else "msg"
            row = self._conn.execute(f"SELECT * FROM {table} WHERE source_id=? AND {_READABLE}", (source_id,)).fetchone()  # nosec B608 - fixed names
        return row, kind

    def get(self, source_id: str) -> StoredSource | None:
        """The stored text a citation points at, under the current grants; no network."""
        row, kind = self._row(source_id)
        return None if row is None else self._source(row, kind)

    def items(self, source_type: str) -> Iterator[tuple[str, str, str]]:
        """Every readable item of one mail source, newest first, as (source id, version digest, full text), for a whole-item reader."""
        if not self._readable(source_type):
            return
        table = "att" if source_type == load_rules().attachment_type else "msg"
        with self._lock:
            ids = [r[0] for r in self._conn.execute(f"SELECT source_id FROM {table} WHERE {_READABLE} ORDER BY sort_ts DESC")]  # nosec B608 - fixed names
        for source_id in ids:
            source = self.get(source_id)
            if source is not None:
                yield source_id, source.version_sha256, source.text

    def fingerprints(self, source_type: str) -> dict[str, tuple[str, str]] | None:
        """Source id -> (a cheap version mark, when it was sent) of every readable item, without opening it; None when it may not be read. A
        message never changes in Gmail, so the length of its stored text marks the copy."""
        with self._lock:
            if not self._readable(source_type):
                return None
            table = "att" if source_type == load_rules().attachment_type else "msg"
            rows = self._conn.execute(f"SELECT source_id, sort_ts, length(body) AS size FROM {table} WHERE {_READABLE}").fetchall()  # nosec B608 - fixed names
        return {r["source_id"]: (f"{r['size']}@{r['sort_ts']}", iso_utc(r["sort_ts"])) for r in rows}

    def reply_seed(self, source_id: str, reply_all: bool = False) -> dict[str, Any] | None:
        """The recipients, subject and thread headers of a reply to one copied message; None when it may not be read."""
        row, kind = self._row(source_id)
        if row is None or kind != load_rules().mail_index_source:
            return None
        headers = json.loads(row["reply"])
        with self._lock:
            mine = self._meta("account").lower()
        sender = headers.get("reply_to") or row["sender"]
        to = _addresses([sender], exclude={mine}) or _addresses([headers.get("to", "")], exclude={mine})
        copied = _addresses([headers.get("to", ""), headers.get("cc", "")], exclude={mine, *(a.lower() for a in to)}) if reply_all else []
        subject = "" if row["subject"] == "Not recorded" else row["subject"]
        original = headers.get("message_id", "")
        return {
            "to": to,
            "cc": copied,
            "subject": (subject if subject.lower().startswith("re:") else f"Re: {subject}")[:300],
            "thread_id": headers.get("thread_id", ""),
            "in_reply_to": original[:998],
            "references": " ".join(f"{headers.get('references', '')} {original}".split()[-20:])[:4000],
        }

    def flags(self, source_id: str) -> tuple[tuple[str, ...], bool] | None:
        """(Gmail label ids, including CATEGORY_*, and whether files came with it) of the message an item belongs to; None when not readable."""
        row, kind = self._row(source_id)
        if row is not None and kind == load_rules().attachment_type:
            with self._lock:
                row = self._conn.execute("SELECT * FROM msg WHERE id=?", (row["message_id"],)).fetchone()
        return None if row is None else (tuple(row["labels"].split()), bool(row["has_files"]))

    def search(self, source_type: str, query: str) -> list[dict[str, Any]]:
        """The best passages of the whole copy for these words, exact spans, newest first among equals."""
        words = question_terms(query)
        if not words or not self._readable(source_type):
            return []
        attachments = source_type == load_rules().attachment_type
        table = "att" if attachments else "msg"

        def fetch(keys: list[str]) -> list[Any]:
            return self._conn.execute(f"SELECT * FROM {table} WHERE key IN ({','.join('?' for _ in keys)})", keys).fetchall()  # nosec B608 - fixed names

        with self._lock:
            weights = self._weights(words)
            if not weights:
                return []
            found = self._rank(
                weights,
                self._scored(weights, f"JOIN {table} i ON i.key=p.key", "i.sort_ts"),
                fetch,
                self._file_passages if attachments else self._mail_passages,
                lambda row: (-(row["sort_ts"] or 0.0), row["key"]),
                lambda row: row["status"] in ("ok", "partial"),
                self._file_around if attachments else MailIndex._around,  # the same choice of parts as the local mail index
            )
        return found if self._readable(source_type) else []

    @staticmethod
    def _key_of(row: Any) -> str:
        return str(row["key"])

    @staticmethod
    def _passage(source: StoredSource, locator: dict[str, str], start: int, end: int) -> dict[str, Any]:
        evidence = {"source_id": source.source_id, "source_type": source.source_type, "version_sha256": sha256_text(source.text)}
        return {"evidence": evidence | {"locator": locator, "span": {"start": start, "end": end}}, "text": source.text[start:end]}

    def _mail_passages(self, row: Any) -> list[dict[str, Any]]:
        source = self._source(row, load_rules().mail_index_source)
        parsed = Parsed(row["id"], row["sender"], row["date"], row["subject"], row["body"], row["sort_ts"])
        body = source.parts["body"][0]
        spans = [("headers", a, b, False) for a, b in parsed.header_spans()] + [("body", body + a, body + b, q) for a, b, q in body_runs(parsed.body)]
        return [
            self._passage(source, {"kind": "message_part", "message_part": part}, start, end) | ({"attribution": "quoted"} if quoted else {})
            for part, start, end, quoted in spans
            if end > start
        ]

    def _file_passages(self, row: Any) -> list[dict[str, Any]]:
        source = self._source(row, load_rules().attachment_type)
        return [self._passage(source, {"kind": "span_only"}, start, end) for start, end in paragraph_blocks(source.text)]

    @staticmethod
    def _file_around(_row: Any, passages: list[dict[str, Any]], scores: list[float], _window: int) -> list[dict[str, Any]]:
        best = sorted(range(len(passages)), key=lambda n: (-scores[n], n))[:_TEXT_PARTS]
        return [passages[n] for n in sorted(best) if scores[n] > 0]

    # -- pages and coverage -------------------------------------------------------------------------------------------------------------------
    def begin_reading(self) -> None:
        """Coverage is the state of the copy, so a question starts nothing."""

    def coverage(self, source_type: str) -> dict[str, Any]:
        """How much of this source is copied and readable, in the form the indexes report it."""
        report: dict[str, Any] = {
            "searched": 0,
            "total": 0,
            "pending": 0,
            "failed": 0,
            "failed_reasons": {},
            "scan_complete": False,
            "paused": None,
            "excluded": EXCLUDED_NOTE,
        }
        with self._lock:
            if not self._readable(source_type):
                return report | {"coverage_limited": True, "complete": False}
            table = "att" if source_type == load_rules().attachment_type else "msg"
            states = dict(self._conn.execute(f"SELECT status, count(*) FROM {table} GROUP BY status").fetchall())  # nosec B608 - fixed names
            searched = states.get("ok", 0) + states.get("partial", 0)
            held = {
                reason: states[state]
                for state, reason in (("unreadable", "unreadable"), ("blocked", "blocked"), ("unchecked", "not_checked"))
                if state in states
            }
            failed = sum(held.values())
            pending = self._conn.execute("SELECT count(*) FROM pending").fetchone()[0]
            listed = self._meta("listed") == "done"
            if not listed:  # Gmail's own count of the mailbox (left-out mail included), until every id is known
                copied = self._conn.execute("SELECT count(*) FROM msg").fetchone()[0]
                pending = max(pending, int(self._meta("total", "0")) - copied)
        limited = self._paused is not None  # offline or signed out: the copy may be behind
        return report | {
            "searched": searched,
            "total": searched + failed + pending,
            "pending": pending,
            "failed": failed,
            "failed_reasons": held,
            "scan_complete": listed,
            "coverage_limited": limited,
            "complete": listed and not pending and not failed and not limited,
        }

    def _facts(self, table: str, source_type: str, limit: int) -> dict[str, Any]:
        with self._lock:
            if not self._readable(source_type):
                return {"state": "not_connected", "items": []}
            rows = self._conn.execute(f"SELECT fact FROM {table} WHERE fact IS NOT NULL ORDER BY sort_ts DESC LIMIT ?", (limit,)).fetchall()  # nosec B608 - fixed names
        report = self.coverage(source_type)
        sync = {
            "copied": report["searched"],
            "total": report["total"],
            "unreadable": report["failed"],
            "complete": report["complete"],
            "excluded": EXCLUDED_NOTE,
        }
        return {"state": "available", "items": [json.loads(r[0]) for r in rows], "sync": sync}

    # -- the Mail screen ------------------------------------------------------------------------------------------------------------------------
    def _entry(self, row: Any) -> dict[str, Any]:
        """One message as the Mail screen lists it. A held message shows who sent it and its subject, and nothing of what is inside."""
        usable = row["status"] not in ("blocked", "unchecked")
        entry = {
            "id": row["source_id"],
            "from": row["sender"],
            "subject": row["subject"],
            "date": iso_utc(row["sort_ts"]),
            "snippet": " ".join(row["body"].split())[:_SNIPPET] if usable else "",
            "needs": row["needs"] if usable else None,
            "attachments": json.loads(row["parts"]) if usable else [],
        }
        return entry if usable else entry | {"held": held_label(row["status"], json.loads(row["held"] or "[]"))}

    def screen_list(self, view: str, query: str = "", limit: int = _MOST_LISTED) -> dict[str, Any]:
        """The Mail screen: newest first, or only what waits for the owner; `query` narrows to messages holding its words."""
        rules = load_rules()
        with self._lock:
            if not self._readable(rules.mail_index_source):
                return {"status": "off", "synced": 0, "total": 0, "scanner": "running" if scanner_running() else "not_running", "messages": []}
            where, values = ["1"], []
            if view == "needs_you":  # a message the owner already answered in its thread no longer waits
                where.append(
                    "needs IS NOT NULL AND ' '||labels||' ' NOT LIKE '% SENT %' AND NOT EXISTS (SELECT 1 FROM msg s WHERE s.thread=msg.thread "
                    "AND s.thread<>'' AND s.sort_ts>msg.sort_ts AND ' '||s.labels||' ' LIKE '% SENT %')"
                )
            for word in terms(query):  # every word typed, each in its singular or plural form
                forms = sorted({word, *_forms(word)})
                where.append(f"key IN (SELECT key FROM postings WHERE term IN ({','.join('?' for _ in forms)}))")  # nosec B608 - placeholders only
                values += forms
            rows = self._conn.execute(
                f"SELECT * FROM msg WHERE {' AND '.join(where)} ORDER BY sort_ts DESC LIMIT ?",  # nosec B608 - fixed clauses; values are bound
                [*values, max(1, min(limit, _MOST_LISTED))],
            ).fetchall()
        report = self.coverage(rules.mail_index_source)
        return {
            "status": "ready" if report["scan_complete"] and not report["pending"] else "syncing",
            "synced": report["searched"] + report["failed"],
            "total": report["total"],
            "scanner": "running" if scanner_running() else "not_running",
            "messages": [self._entry(row) for row in rows],
        }

    def screen_open(self, source_id: str) -> dict[str, Any] | None:
        """One message with its words and what a reply needs; None when it is not there. A held message carries no words."""
        rules = load_rules()
        with self._lock:
            if not self._readable(rules.mail_index_source):
                return None
            row = self._conn.execute("SELECT * FROM msg WHERE source_id=?", (source_id,)).fetchone()
        if row is None:
            return None
        headers = json.loads(row["reply"])
        entry = self._entry(row)
        return entry | {
            "text": "" if "held" in entry else row["body"],
            "to": headers.get("to", ""),
            "cc": headers.get("cc", ""),
            "thread_id": headers.get("thread_id", ""),
            "message_id_header": headers.get("message_id", ""),
            "references": headers.get("references", ""),
        }

    def screen_attachment(self, source_id: str, part: str) -> dict[str, Any] | None:
        """One file of one message, fetched now from Gmail and checked again before it is handed over. Raises MailHeld when it may not be."""
        rules = load_rules()
        with self._lock:
            owner, grant = self._owner(), self._granted(rules.mail_index_source)
            if owner is None or not self._readable(rules.attachment_type):
                return None
            row = self._conn.execute("SELECT * FROM msg WHERE source_id=?", (source_id,)).fetchone()
        wanted = None if row is None else next((p for p in json.loads(row["parts"]) if p["part"] == part), None)
        live = self._sessions.access(owner, "gmail")
        if wanted is None or live is None:
            return None
        token, linked = live
        generation = self._generation

        def current() -> bool:
            return generation == self._generation and linked() and self._granted(rules.mail_index_source) == grant

        value = self._get(f"messages/{quote(row['id'], safe='')}?format=raw", token, current)
        if value is None:
            return None
        data = str(value.get("raw", ""))
        raw = require_clean(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
        message = email.message_from_bytes(raw, policy=email.policy.default)
        for number, found in enumerate(message.walk()):
            payload = found.get_payload(decode=True) if str(number) == part and found.get_filename() else None
            if isinstance(payload, bytes) and len(payload) <= _MOST_DOWNLOAD:
                return {"name": wanted["name"], "mime": wanted["mime"], "data_base64": base64.b64encode(payload).decode("ascii")}
        return None

    def list_useful_mail(self, limit: int = 30) -> dict[str, Any]:
        """The newest messages that ask something of the owner, from the whole copy."""
        return self._facts("msg", load_rules().mail_index_source, max(0, min(limit, 100)))

    def list_mail_attachments(self) -> dict[str, Any]:
        """Content-free facts of the newest attached files, under both grants."""
        return self._facts("att", load_rules().attachment_type, MAX_FACTS)


class MirroredAndLive:
    """The Gmail copy beside a provider that is read live, behind the one interface chat, pages and citations use."""

    def __init__(self, mirror: MailMirror, live: Any) -> None:
        self.mirror, self.live = mirror, live

    def search(self, source_type: str, query: str) -> list[dict[str, Any]]:
        """Both sources' passages."""
        return self.mirror.search(source_type, query) + self.live.search(source_type, query)

    def get(self, source_id: str) -> StoredSource | None:
        """The text behind a citation of either source."""
        return self.mirror.get(source_id) or self.live.get(source_id)

    def begin_reading(self) -> None:
        """Start a question's coverage."""
        self.live.begin_reading()

    def coverage(self, source_type: str) -> dict[str, Any]:
        """Both sources' counts together; limited or unfinished when either is."""
        copy, live = self.mirror.coverage(source_type), self.live.coverage(source_type)
        total = {key: copy[key] + live[key] for key in ("searched", "total", "pending", "failed")}
        return (
            copy
            | total
            | {
                "coverage_limited": copy["coverage_limited"] or live["coverage_limited"],
                "scan_complete": copy["scan_complete"] and live["scan_complete"],
                "complete": copy["complete"] and live["complete"],
            }
        )

    @staticmethod
    def _both(copy: dict[str, Any], live: dict[str, Any], limit: int) -> dict[str, Any]:
        state = "available" if "available" in (copy["state"], live["state"]) else copy["state"]
        sync = {"sync": copy["sync"]} if "sync" in copy else {}
        return {"state": state, "items": (copy["items"] + live["items"])[:limit]} | sync

    # -- the Mail screen ------------------------------------------------------------------------------------------------------------------------
    def _entry(self, row: Any) -> dict[str, Any]:
        """One message as the Mail screen lists it. A held message shows who sent it and its subject, and nothing of what is inside."""
        usable = row["status"] not in ("blocked", "unchecked")
        entry = {
            "id": row["source_id"],
            "from": row["sender"],
            "subject": row["subject"],
            "date": iso_utc(row["sort_ts"]),
            "snippet": " ".join(row["body"].split())[:_SNIPPET] if usable else "",
            "needs": row["needs"] if usable else None,
            "attachments": json.loads(row["parts"]) if usable else [],
        }
        return entry if usable else entry | {"held": held_label(row["status"], json.loads(row["held"] or "[]"))}

    def screen_list(self, view: str, query: str = "", limit: int = _MOST_LISTED) -> dict[str, Any]:
        """The Mail screen: newest first, or only what waits for the owner; `query` narrows to messages holding its words."""
        rules = load_rules()
        words = question_terms(query) if query else []
        with self._lock:
            if not self._readable(rules.mail_index_source):
                return {"status": "off", "synced": 0, "total": 0, "scanner": "running" if scanner_running() else "not_running", "messages": []}
            where, values = ["1"], []
            if view == "needs_you":  # a message the owner already answered in its thread no longer waits
                where.append(
                    "needs IS NOT NULL AND ' '||labels||' ' NOT LIKE '% SENT %' AND NOT EXISTS (SELECT 1 FROM msg s WHERE s.thread=msg.thread "
                    "AND s.thread<>'' AND s.sort_ts>msg.sort_ts AND ' '||s.labels||' ' LIKE '% SENT %')"
                )
            if words:
                where.append(f"key IN (SELECT key FROM postings WHERE term IN ({','.join('?' for _ in words)}) GROUP BY key HAVING count(*)=?)")
                values += [*words, len(set(words))]
            rows = self._conn.execute(
                f"SELECT * FROM msg WHERE {' AND '.join(where)} ORDER BY sort_ts DESC LIMIT ?",  # nosec B608 - fixed clauses; values are bound
                [*values, max(1, min(limit, _MOST_LISTED))],
            ).fetchall()
        report = self.coverage(rules.mail_index_source)
        return {
            "status": "ready" if report["scan_complete"] and not report["pending"] else "syncing",
            "synced": report["searched"] + report["failed"],
            "total": report["total"],
            "scanner": "running" if scanner_running() else "not_running",
            "messages": [self._entry(row) for row in rows],
        }

    def screen_open(self, source_id: str) -> dict[str, Any] | None:
        """One message with its words and what a reply needs; None when it is not there. A held message carries no words."""
        rules = load_rules()
        with self._lock:
            if not self._readable(rules.mail_index_source):
                return None
            row = self._conn.execute("SELECT * FROM msg WHERE source_id=?", (source_id,)).fetchone()
        if row is None:
            return None
        headers = json.loads(row["reply"])
        entry = self._entry(row)
        return entry | {
            "text": "" if "held" in entry else row["body"],
            "to": headers.get("to", ""),
            "cc": headers.get("cc", ""),
            "thread_id": headers.get("thread_id", ""),
            "message_id_header": headers.get("message_id", ""),
            "references": headers.get("references", ""),
        }

    def screen_attachment(self, source_id: str, part: str) -> dict[str, Any] | None:
        """One file of one message, fetched now from Gmail and checked again before it is handed over. Raises MailHeld when it may not be."""
        rules = load_rules()
        with self._lock:
            owner, grant = self._owner(), self._granted(rules.mail_index_source)
            if owner is None or not self._readable(rules.attachment_type):
                return None
            row = self._conn.execute("SELECT * FROM msg WHERE source_id=?", (source_id,)).fetchone()
        wanted = None if row is None else next((p for p in json.loads(row["parts"]) if p["part"] == part), None)
        live = self._sessions.access(owner, "gmail")
        if wanted is None or live is None:
            return None
        token, linked = live
        generation = self._generation

        def current() -> bool:
            return generation == self._generation and linked() and self._granted(rules.mail_index_source) == grant

        value = self._get(f"messages/{quote(row['id'], safe='')}?format=raw", token, current)
        if value is None:
            return None
        data = str(value.get("raw", ""))
        raw = require_clean(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
        message = email.message_from_bytes(raw, policy=email.policy.default)
        for number, found in enumerate(message.walk()):
            payload = found.get_payload(decode=True) if str(number) == part and found.get_filename() else None
            if isinstance(payload, bytes) and len(payload) <= _MOST_DOWNLOAD:
                return {"name": wanted["name"], "mime": wanted["mime"], "data_base64": base64.b64encode(payload).decode("ascii")}
        return None

    def list_useful_mail(self, limit: int = 30) -> dict[str, Any]:
        """Useful mail of both sources."""
        return self._both(self.mirror.list_useful_mail(limit), self.live.list_useful_mail(limit), max(0, min(limit, 100)))

    def list_mail_attachments(self) -> dict[str, Any]:
        """Attachment facts of both sources."""
        return self._both(self.mirror.list_mail_attachments(), self.live.list_mail_attachments(), MAX_FACTS)
