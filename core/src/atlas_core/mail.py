"""Legacy local MailIndex (WP3.3), READ-ONLY and BODY-ONLY, behind the platform seam `Mailbox`.

    Explicitly configured mailbox adapter --guard--> parse (strict, bounded) --> MailIndex (own encrypted SQLite) --> Retriever / SourceStore

    Production Gmail does not enter this index: the live provider connector is read through `LiveMailEvidence` and the same chat/page evidence interfaces.

* **Nothing is read from this legacy adapter unless the owner grant AND the platform permission are current.** The adapter is wrapped so that EVERY call (listing, reading) first runs the access guard; the
  index cannot be built without one. Policy is unchanged: this module only produces and keeps material for the existing gate (`GatedRetrieval`, `ContextBuilder`, `GatedModel`).
* **Stored fields are trusted fields; message text is not.** Sender, date and subject are the STORED fields of the message record, rendered by the Core as the `headers` part. The body
  is a separate `body` part, so text inside a body that looks like "From: ..." can never be cited as the sender: a sender/date citation resolves only into the headers part.
* **Exact evidence.** One passage = one stored header line (locator `message_part: headers`) or one paragraph of the body (locator `message_part: body`), each with its exact span and
  the hash of the whole stored text as the version. A message that changed or disappeared is unresolvable (re-read and re-hashed on every resolution).
* **Attachments do not exist in this index.** Only five fields are ever taken from the ordinary adapter (id, sender, date, subject, body); anything else it returns is ignored and never stored. Provider-backed attachment content is read on demand through the same live connector, only under the distinct `mail_attachment` grant and the quarantined extraction functions.
* **Hostile content is data.** A body can say anything; it widens no scope, changes no grant and triggers nothing (there is no action path here at all).
"""

from __future__ import annotations

import hashlib
import heapq
import inspect
import json
import re
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from kit.db import connect

from .access import AccessCheck
from .attachment_review import (
    MAX_REVIEW_MESSAGE_BYTES,
    AttachmentRefused,
    AttachmentSnapshotChanged,
    MailboxAttachmentTarget,
    ReviewedAttachment,
    SelectedAttachment,
    list_selected_attachments,
    review_selected_attachment,
    search_mailbox_snapshot,
)
from .document_formats import paragraph_blocks
from .documents import FETCH_CHUNK, TRIAGE_LIMIT, IndexStore, iso_utc, matched, question_terms
from .evidence import StoredSource, sha256_text
from .evidence import dated as _dated
from .mail_attachment_facts import MAX_FACTS, AttachmentStore, attachment_facts, stated_amount
from .mail_safety import check_text, require_clean
from .policy import PermissionRevoked
from .rules import Rules, load_rules
from .understanding import ACTIONS

DERIVED_LIMIT = 3  # worked-out pages in one result
MESSAGE_PARTS = 8  # matching parts one message may give, so that one long thread does not fill the result
MAX_BODY_CHARS = 1_000_000  # a larger body is 'oversized': reported, never truncated
MAX_FIELD_CHARS = 500
MAX_UNOPENED = 50  # attached files that were not opened, kept by name so the owner can be told
MAX_MESSAGES = 50_000  # at most this many messages are ever admitted to one scan: the NEWEST ones; a larger mailbox says so and coverage is never complete
MAX_MALFORMED_ROWS = (
    1_000  # at most this many malformed listing entries are recorded (as identity-free failed rows); the rest only keep the scan from being complete
)
PAGE_SIZE = 500  # the most the Core asks for, and accepts, in one adapter call: nothing unbounded is ever materialised
MAX_LIST_WORK = 200_000  # the most listing entries examined in one scan, whatever the adapter does
SCHEMA_VERSION = 6  # Must track documents.SCHEMA_VERSION: shared postings upgrades also persist the durable file-version identity introduced in v6.
_ID = re.compile(r"[A-Za-z0-9._@<>+=-]{1,200}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class _ListingDeferred(Exception):
    """The owner has foreground work; leave the last committed mailbox snapshot intact."""


class MailError(Exception):
    """A message that cannot be taken in full. `reason` is a code (never content): malformed_message, oversized, corrupt or unreadable."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Listed:
    """What listing a mailbox returns: an identity, an adapter-supplied change marker (NOT trusted for correctness: every read is re-hashed) and the stored date for ordering."""

    message_id: str
    version: str
    date: str | None


@dataclass(frozen=True)
class ListPage:
    """One page of mailbox listings with the cursor for the next page and coverage flags."""

    items: list[Listed]
    next_cursor: str | None  # None: this was the last page
    coverage_limited: bool = False  # the provider reached a bound or sampled only a window
    window: tuple[str, str] | None = None  # exact UTC Calendar window used by the adapter, never a date inferred from its rows


_WINDOW_ENDPOINTS = 2


def _valid_window(window: object) -> bool:
    if not isinstance(window, tuple) or len(window) != _WINDOW_ENDPOINTS or not all(isinstance(value, str) and value.endswith("Z") for value in window):
        return False
    try:
        start, end = (datetime.fromisoformat(value) for value in window)
        return start < end
    except (ValueError, TypeError):
        return False


def _valid_page(page: object) -> bool:
    return (
        isinstance(page, ListPage)
        and isinstance(page.items, (list, tuple))
        and type(page.coverage_limited) is bool
        and (page.next_cursor is None or isinstance(page.next_cursor, str))
        and (page.window is None or (page.coverage_limited and _valid_window(page.window)))
    )


class Mailbox(Protocol):
    """The platform seam. The real Apple Mail adapter (not built, never pointed at a real mailbox in this stage) returns ONLY these fields; the Core ignores any other key.

    Listing is PAGED and BOUNDED: `list_page(cursor, limit)` returns at most `limit` entries and a cursor for the next page. Newest-first is a hope, never a guarantee, and the Core
    never relies on it: it examines up to a fixed amount of work (MAX_LIST_WORK entries) whatever the order, keeps the newest of what it saw, and reports the scan incomplete when
    the mailbox was not fully seen. An adapter that DOES list newest first therefore gets the newest messages admitted, and one that does not still gets the newest of its window."""

    def list_page(self, cursor: str | None, limit: int) -> ListPage:
        """Return one page of message listings from the mailbox, starting after the cursor."""

    def read(self, message_id: str) -> dict[str, Any] | None:
        """Return the full stored message for this id, or None when it is not in the mailbox."""


class InMemoryMailbox:
    """SYNTHETIC fixtures only. `attachment_reads` counts any access to the attachments a fixture may carry: the Core must leave it at zero. `order` is how listing orders the
    messages: "newest_first" (the contract), "by_id" or "as_given" (deliberately NOT date-ordered, to prove the Core does not rely on it)."""

    def __init__(self, messages: Iterable[dict[str, Any]] = (), order: str = "newest_first") -> None:
        self.messages = {m["message_id"]: dict(m) for m in messages}
        self.order = order
        self.lists = 0  # list_page calls
        self.listed = 0  # entries handed out
        self.max_page = 0  # the largest page handed out
        self.reads = 0
        self.attachment_reads = 0
        self.overshoot = 0  # a misbehaving adapter returns this many more than asked

    def _sequence(self) -> list[str]:
        ids = list(self.messages)
        if self.order == "by_id":
            return sorted(ids)
        if self.order == "as_given":
            return ids
        return sorted(ids, key=lambda i: (_epoch_or_floor(self.messages[i].get("date")), i), reverse=True)

    def list_page(self, cursor: str | None, limit: int) -> ListPage:
        """Return a page of the fake mailbox listings and count the call."""
        self.lists += 1
        start = int(cursor or 0)
        ids = self._sequence()
        take = ids[start : start + limit + self.overshoot]
        self.listed += len(take)
        self.max_page = max(self.max_page, len(take))
        items = [Listed(i, hashlib.sha256(json.dumps(self._stored(i), sort_keys=True).encode()).hexdigest(), self.messages[i].get("date")) for i in take]
        end = start + limit
        return ListPage(items, str(end) if end < len(ids) else None)

    def read(self, message_id: str) -> dict[str, Any] | None:
        """Return the stored fake message for this id and count the read."""
        self.reads += 1
        return self._stored(message_id) if message_id in self.messages else None

    def _stored(self, message_id: str) -> dict[str, Any]:
        message = self.messages[message_id]
        return {k: message.get(k) for k in ("message_id", "sender", "date", "subject", "body")}  # attachments never leave the fixture

    def _attachments(self, message_id: str) -> Any:  # test-only: the Core never calls it
        self.attachment_reads += 1
        return self.messages[message_id].get("attachments")


@dataclass(frozen=True)
class Parsed:
    """A parsed message with its sender, date, subject and body text."""

    message_id: str
    sender: str
    date: str
    subject: str
    body: str
    sort_ts: float | None

    def text(self) -> str:
        """Return the message as one text block of header lines followed by the body."""
        return "\n".join((f"From: {self.sender}", f"Date: {self.date}", f"Subject: {self.subject}", self.body))

    def parts(self) -> dict[str, tuple[int, int]]:
        """Map the header and body parts of the text to their start and end offsets."""
        head = len(f"From: {self.sender}\nDate: {self.date}\nSubject: {self.subject}")
        return {"headers": (0, head), "body": (head + 1, len(self.text()))}

    def header_spans(self) -> list[tuple[int, int]]:
        """Return the start and end offsets of each header line in the text."""
        spans, start = [], 0
        for line in (f"From: {self.sender}", f"Date: {self.date}", f"Subject: {self.subject}"):
            spans.append((start, start + len(line)))
            start += len(line) + 1
        return spans


# UC-047: where quoted or forwarded text starts. From such a line on, a body is someone else's earlier message, never the stored sender's own words.
_FORWARD_START = re.compile(
    r"^[ \t]*(?:-{2,}[ \t]*(?:forwarded message|original message)[ \t]*-{2,}|begin forwarded message:|on .{1,300} wrote:)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def quoted_from(body: str) -> int:
    """Offset in `body` where a forwarded or replied-to message begins, or len(body) when there is none."""
    found = _FORWARD_START.search(body)
    return found.start() if found else len(body)


def is_quoted(body: str, start: int, end: int, forward_at: int) -> bool:
    """A paragraph is quoted when it lies in a forwarded or replied-to block, or when every line of it is '>'-quoted."""
    lines = [line for line in body[start:end].splitlines() if line.strip()]
    return start >= forward_at or (bool(lines) and all(line.lstrip().startswith(">") for line in lines))


def body_runs(body: str) -> list[tuple[int, int, bool]]:
    """(start, end, quoted) spans of a body. Paragraphs are split further at every line whose attribution differs (UC-047), so the
    sender's own lines and the quoted lines inside one paragraph are each labelled on their own. Spans are trimmed and never empty."""
    forward_at = quoted_from(body)
    runs: list[tuple[int, int, bool]] = []
    for para_start, para_end in paragraph_blocks(body):
        current: tuple[int, int, bool] | None = None
        pos = para_start
        for line in body[para_start:para_end].split("\n"):
            line_start, line_end = pos, pos + len(line)
            pos = line_end + 1
            quoted = is_quoted(body, line_start, line_end, forward_at)
            if current is not None and current[2] == quoted:
                current = (current[0], line_end, quoted)
                continue
            if current is not None:
                runs.append(current)
            current = (line_start, line_end, quoted)
        if current is not None:
            runs.append(current)
    trimmed: list[tuple[int, int, bool]] = []
    for start, end, quoted in runs:
        piece = body[start:end]
        low, high = start + len(piece) - len(piece.lstrip()), start + len(piece.rstrip())
        if high > low:
            trimmed.append((low, high, quoted))
    return trimmed


def _field(raw: dict[str, Any], key: str, *, multiline: bool = False, limit: int = MAX_FIELD_CHARS) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise MailError("malformed_message")
    if len(value) > limit:
        raise MailError("oversized")
    if _CONTROL.search(value if not multiline else value.replace("\n", "").replace("\r", "").replace("\t", "")):
        raise MailError("corrupt")  # also refuses a header line smuggled in through a sender or subject (a newline)
    return value


def to_epoch(stamp: str) -> float:
    """Convert an ISO timestamp to Unix seconds, treating a naive time as UTC."""
    moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()


def _epoch_or_floor(stamp: Any) -> float:
    """The order key of a listed date: an unusable or missing date sorts as the oldest."""
    try:
        return to_epoch(stamp) if isinstance(stamp, str) and stamp else float("-inf")
    except ValueError:
        return float("-inf")


def parse(raw: dict[str, Any] | None, *, allow_unknown_date: bool = False) -> Parsed:
    """Strict and bounded. Only five fields are read; a missing, mistyped, oversized, control-character or unparseable-date record is an explicit outcome, never repaired."""
    if not isinstance(raw, dict):
        raise MailError("unreadable")
    message_id = _field(raw, "message_id", limit=200)
    if not _ID.match(message_id):
        raise MailError("malformed_message")
    stamp: float | None
    if allow_unknown_date and raw.get("date") == "":
        date, stamp = "Not recorded", None
    else:
        date = _field(raw, "date", limit=64)
        try:
            stamp = to_epoch(date)
        except (ValueError, OverflowError, OSError):
            raise MailError("malformed_message") from None
    body = raw.get("body")
    if not isinstance(body, str):
        raise MailError("malformed_message")
    if len(body) > MAX_BODY_CHARS:
        raise MailError("oversized")
    if "\x00" in body:
        raise MailError("corrupt")
    return Parsed(message_id, _field(raw, "sender"), date, _field(raw, "subject"), body, stamp)


def _valid_entry(item: Any) -> Listed | None:
    """A listing entry is used only if it has exactly the right shape: a `Listed` with a well-formed string identity, a non-empty string change marker and a string-or-absent date."""
    if not isinstance(item, Listed):
        return None
    ok = isinstance(item.message_id, str) and bool(_ID.match(item.message_id)) and isinstance(item.version, str) and bool(item.version)
    return item if ok and (item.date is None or isinstance(item.date, str)) else None


UNDATED_SOURCES = frozenset(load_rules().raw["undated_sources"])  # these hold plans and lists the owner keeps without a date


def source_id_for(message_id: str) -> str:
    """An opaque identifier that carries none of the message (the contract's Opaque pattern)."""
    return "m" + hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:24]


class _Guarded:
    """The only handle the index keeps on the adapter: every call first runs the access guard (owner grant AND platform permission, checked now)."""

    def __init__(self, mailbox: Mailbox, guard: Callable[[], None]) -> None:
        self._mailbox, self._guard = mailbox, guard
        self.derived = str(inspect.getattr_static(mailbox, "DERIVED", ""))  # how the ids of worked-out pages start

    @property
    def keeps_words_elsewhere(self) -> bool:
        """Whether the message bodies stay with the provider and are fetched only to be read."""
        return callable(getattr(self._mailbox, "words", None))

    def words(self, message_id: str) -> str | None:
        """The words of one message, fetched now under the owner's grant and not stored."""
        self._guard()
        found: str | None = self._mailbox.words(message_id, self._guard)  # type: ignore[attr-defined]  # only asked where keeps_words_elsewhere
        self._guard()
        return found

    @property
    def unopened(self) -> list[tuple[str, str]]:
        """The attached files of the message read last that were not opened."""
        return list(getattr(self._mailbox, "unopened", []))

    def list_page(self, cursor: str | None, limit: int, yield_to: Callable[[], bool] | None = None) -> ListPage:
        """Return one page of listings, with checkpoints that stop early when the caller asks to yield."""

        def checkpoint() -> None:
            self._guard()
            if yield_to is not None and yield_to():
                raise _ListingDeferred

        checkpoint()
        method = getattr(self._mailbox, "list_page_guarded", None)
        page = method(cursor, limit, checkpoint) if callable(method) else self._mailbox.list_page(cursor, limit)
        checkpoint()
        return page

    def read(self, message_id: str) -> dict[str, Any] | None:
        """Return a message through the guarded mailbox read, stopping if authority has been lost."""
        self._guard()
        method = getattr(self._mailbox, "read_guarded", None)
        message = method(message_id, self._guard) if callable(method) else self._mailbox.read(message_id)
        self._guard()
        return message

    def supports_attachment_snapshot(self) -> bool:
        """Report whether the underlying mailbox can provide attachment snapshots."""
        return callable(getattr(self._mailbox, "attachment_snapshot", None))

    def review_snapshot(self, message_id: str, version: str, checkpoint: Callable[[], None]) -> bytes:
        """Separate capability; ordinary listing and reading cannot call it."""
        self._guard()
        checkpoint()
        reader = getattr(self._mailbox, "attachment_snapshot", None)
        if not callable(reader):
            raise AttachmentRefused("attachment_message_unavailable")
        raw = reader(message_id, version, checkpoint=checkpoint)
        checkpoint()
        self._guard()
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_REVIEW_MESSAGE_BYTES:
            raise AttachmentRefused("attachment_message_oversized")
        return raw


_SCHEMA = """
CREATE TABLE IF NOT EXISTS msgs (
  message_id TEXT PRIMARY KEY, source_id TEXT UNIQUE NOT NULL, status TEXT NOT NULL, reason TEXT, version TEXT, content_sha TEXT, sort_ts REAL,
  sender TEXT, date TEXT, subject TEXT, body TEXT, seen_gen INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS msgs_order ON msgs (status, sort_ts DESC, message_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


USEFUL_SCAN_LIMIT = 500
_ISO_DAY = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")


def _valid_day(text: str) -> bool:
    try:
        datetime.strptime(text, "%Y-%m-%d")  # noqa: DTZ007 - a day, without a time
    except ValueError:
        return False
    return True


# Ordered: the first kind whose words match wins. Used only until the local model has read the message (understanding.py).
_USEFUL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bill", re.compile(r"\b(invoice|bill|payment due|amount due|pay by|payment reminder|overdue)\b", re.I)),
    ("appointment_travel", re.compile(r"\b(appointment|booking|reservation|itinerary|flight|check-in|boarding pass|hotel)\b", re.I)),
    ("delivery", re.compile(r"\b(delivered|delivery|shipment|shipped|out for delivery|tracking number|parcel)\b", re.I)),
    ("reply_owed", re.compile(r"\b(please reply|reply by|let me know|can you confirm|could you confirm|rsvp)\b", re.I)),
    ("deadline", re.compile(r"\b(deadline|due by|due on|expires|expiry|last day|respond by)\b", re.I)),
)


def useful_kind(subject: str, body: str) -> str | None:
    """The kind of owner-actionable item a message is, or None when it carries nothing to act on."""
    text = f"{subject}\n{body}"
    for kind, pattern in _USEFUL_RULES:
        if pattern.search(text):
            return kind
    return None


def useful_mail_facts(
    message_id: str, sender: str | None, date: str | None, subject: str | None, body: str, *, provider: str | None = None
) -> dict[str, Any] | None:
    """Project the same deterministic, content-free actionable facts for a live provider message as the legacy MailIndex."""
    kind = useful_kind(subject or "", body)
    if kind is None:
        return None
    sent = None
    if date:
        try:
            sent = iso_utc(to_epoch(date))
        except (ValueError, OverflowError, OSError):
            sent = None
    stated = stated_amount(body, alone=True) if kind == "bill" else None
    due = _ISO_DAY.search(body)
    return {
        "source_id": source_id_for(f"{provider}:{message_id}" if provider else message_id),
        "kind": kind,
        "sender": sender or "",
        "date": sent,
        "amount": stated[0] if stated else None,
        "due": due.group(0) if due and _valid_day(due.group(0)) else None,
    }


class MailIndex(IndexStore):
    """The encrypted, restart-safe index of one mailbox. A message's state change (and its stored fields) commits as ONE transaction; re-running any step is harmless."""

    def __init__(  # noqa: PLR0913 - separate source permissions and selected-attachment authority
        self,
        path: Path,
        key: str | None,
        mailbox: Mailbox,
        source_type: str,
        rules: Rules | None = None,
        sensitivity: str | None = None,
        *,
        access: AccessCheck,
        attachment_permitted: Callable[[], bool] | None = None,
        attachment_store: AttachmentStore | None = None,
    ) -> None:
        rules = rules or load_rules()
        label = sensitivity or rules.sensitivity_of(source_type)
        if label not in rules.raw["sensitivity_order"]:
            raise ValueError("unknown sensitivity")
        self.source_type, self.label, self._access = source_type, label, access
        self._attachment_scope = rules.attachment_type if source_type == rules.mail_index_source else None
        self._attachment_permitted = attachment_permitted
        self._attachment_store = attachment_store  # read-only attachment entries; None: no attachment facts
        self._mailbox = _Guarded(mailbox, self._require)
        self.written: Callable[[], int | None] | None = getattr(mailbox, "written", None)  # Atlas's own store: its count of changes, no content
        self._write_guard = self._require
        self.hook: Callable[[str], None] | None = None  # tests: called at each boundary; an exception inside a transaction rolls it back (a simulated crash)
        self.cancelled = threading.Event()
        self._lock = threading.RLock()
        self._conn = connect(path, key)
        try:  # ATLAS-CORE-084: a constructor that fails after acquiring its connection closes it here, at the acquisition site
            self._conn.isolation_level = None
            self._conn.execute("PRAGMA secure_delete = ON")  # purged message text is overwritten in the file, not merely unlinked
            with self._lock:
                self._conn.executescript(_SCHEMA)
                if self._conn.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                    raise ValueError("newer index than this code understands")
            self._prepare_understood("msgs")
            self._prepare_postings(self._texts)
        except BaseException:
            self._conn.close()
            raise

    def not_understood(self, limit: int) -> list[tuple[str, str, str]]:
        """The newest messages the model has not read. A connector that leaves the mail where it is gives the words now, for this one reading."""
        found = super().not_understood(limit)
        if not self._mailbox.keeps_words_elsewhere:
            return found
        with self._lock:
            names = {str(r[0]): str(r[1]) for r in self._conn.execute("SELECT source_id, message_id FROM msgs WHERE status='indexed'")}
        items = []
        for source_id, version, text in found:
            if source_id in names:
                items.append((source_id, version, self._mailbox.words(names[source_id]) or text))
                self._keep_unopened(source_id, self._mailbox.unopened)
        return items

    def _keep_unopened(self, source_id: str, files: Sequence[tuple[str, str]]) -> None:
        """Remember which attached files were not opened and why, newest last, in the encrypted index; the owner is told."""
        kept = [row for row in self._unopened() if row[0] != source_id]
        rows = [*kept, *([source_id, name[:120], reason] for name, reason in files)][-MAX_UNOPENED:]
        if rows != self._unopened():
            self._transaction(lambda: self._set_meta("unopened", json.dumps(rows)))

    def _unopened(self) -> list[list[str]]:
        try:
            rows = json.loads(self._meta("unopened", "[]"))
        except ValueError:
            return []
        return rows if isinstance(rows, list) else []

    def unopened(self) -> list[dict[str, str]]:
        """The attached files that were not opened, newest first, for messages that still exist."""
        if not self._access.permitted(self.source_type):
            return []
        with self._lock:
            here = {str(row[0]) for row in self._conn.execute("SELECT source_id FROM msgs WHERE status='indexed'")}
        return [{"name": name or "a file", "reason": reason} for source_id, name, reason in reversed(self._unopened()) if source_id in here]

    def _newest_items(self) -> str:
        words = "'From: ' || coalesce(sender, '') || char(10) || 'Subject: ' || coalesce(subject, '') || char(10) || coalesce(body, '')"
        return f"SELECT source_id, content_sha, {words} AS words FROM msgs WHERE status='indexed' ORDER BY sort_ts DESC, source_id LIMIT {USEFUL_SCAN_LIMIT}"  # nosec B608 - fixed SQL, a constant limit

    def close(self) -> None:
        """Close the underlying database connection."""
        self._conn.close()

    def _require(self) -> None:
        if not self._access.permitted(self.source_type):
            raise PermissionRevoked([{"source_type": self.source_type, "reason_code": "grant_revoked"}])

    # -- scanning: what the mailbox lists now (identities, change markers, dates: no body) ---------------------------------------------------------------------
    def scan(self, *, yield_to: Callable[[], bool] | None = None) -> bool:
        """Record what the mailbox holds now: at most MAX_MESSAGES, the newest. New or changed messages become pending (their stored text is dropped at once), vanished ones are
        forgotten, and the scan counts as complete only when this whole step has committed. The (possibly slow) listing runs OUTSIDE the index lock, and every write re-checks
        access inside its own transaction, so a revocation during the listing can never leave listed metadata behind."""
        self._require()
        self._transaction(lambda: self._set_meta("scan_state", "running"))
        self._hit("scan:begin")
        try:
            report = self._list_bounded(yield_to=yield_to)
            if report is None or (yield_to is not None and yield_to()):
                return False
            self._transaction(lambda: self._apply_scan(*report, yield_to=yield_to))
        except _ListingDeferred:
            return False  # keep the previous generation and don't infer deletions from preemption
        return True

    def _check_page(self, page: Any, pages: int, window: tuple[str, str] | None) -> None:
        """A page of the wrong shape ends the scan before anything is written."""
        if not _valid_page(page):
            raise MailError("malformed_listing")  # nothing has been written: the previous index stands, and this scan never completes
        if (page.window is not None and self.source_type != "calendar") or (pages > 1 and page.window != window):
            raise MailError("malformed_listing")

    @staticmethod
    def _admit_page(heap: list[tuple[float, str, int, Listed]], items: Any, work: int, malformed: int) -> tuple[int, int]:
        """Keep the newest valid entries of one page; count the malformed ones. Returns the work and malformed counts."""
        for raw in items[:PAGE_SIZE]:
            work += 1
            item = _valid_entry(raw)
            if item is None:
                malformed += 1
                continue
            heapq.heappush(heap, (_epoch_or_floor(item.date), item.message_id, work, item))
            if len(heap) > MAX_MESSAGES:
                heapq.heappop(heap)
        return work, malformed

    def _list_bounded(self, *, yield_to: Callable[[], bool] | None = None) -> tuple[list[Listed], int, bool, tuple[str, str] | None] | None:
        """The newest MAX_MESSAGES VALID entries of the mailbox, by consuming bounded pages, plus how many entries were malformed, plus whether the mailbox was NOT fully admitted.
        Memory is bounded by MAX_MESSAGES and work by MAX_LIST_WORK (and the number of pages by a fixed count), whatever the adapter returns. Everything the adapter returns is
        untrusted: a page of the wrong shape ends the scan with a non-content error before anything is written; an entry of the wrong shape or type is counted, never used.
        There is NO early stop: a sorted prefix proves nothing about the pages not yet seen, so the work budget is always used (and only the newest entries seen are kept). Entries
        beyond the work bound are never seen; that makes the scan incomplete, never complete."""
        heap: list[
            tuple[float, str, int, Listed]
        ] = []  # a min-heap: the oldest admitted entry is the one to drop (the counter keeps ties from ever comparing entries)
        cursor: str | None = None
        work = pages = malformed = 0
        over, exhausted = False, False
        window: tuple[str, str] | None = None
        while pages <= 2 * (MAX_LIST_WORK // PAGE_SIZE) + 2:
            if yield_to is not None and yield_to():
                return None
            self._require()
            pages += 1
            page = self._mailbox.list_page(cursor, PAGE_SIZE, yield_to)
            self._check_page(page, pages, window)
            window = page.window
            over = over or page.coverage_limited or len(page.items) > PAGE_SIZE  # a larger page is never consumed past the limit
            work, malformed = self._admit_page(heap, page.items, work, malformed)
            cursor = page.next_cursor
            if cursor is None:
                exhausted = True
                break
            if work >= MAX_LIST_WORK:
                break
        newest = [entry[3] for entry in sorted(heap, key=lambda e: (e[0], e[1], e[2]), reverse=True)]
        return newest, malformed, not exhausted or over or work - malformed > MAX_MESSAGES, window

    def _apply_scan(
        self, listed: list[Listed], malformed: int, cut_off: bool, window: tuple[str, str] | None, *, yield_to: Callable[[], bool] | None = None
    ) -> None:
        def checkpoint() -> None:
            if yield_to is not None and yield_to():
                raise _ListingDeferred

        gen = int(self._meta("generation", "0")) + 1
        for item in listed:
            checkpoint()
            self._note(item, gen)
            self._hit("scan:staged")
        for ordinal in range(min(malformed, MAX_MALFORMED_ROWS)):
            checkpoint()
            self._note_malformed(ordinal, gen)  # a failed row with a synthetic identity: the malformed value itself is never stored
        checkpoint()
        self._hit("scan:mid")
        self._conn.execute("DELETE FROM postings WHERE key IN (SELECT message_id FROM msgs WHERE seen_gen < ?)", (gen,))
        self._conn.execute("DELETE FROM msgs WHERE seen_gen < ?", (gen,))
        self._set_meta("generation", str(gen))
        self._set_meta("scan_cut_off", "1" if cut_off or malformed > MAX_MALFORMED_ROWS else "0")
        self._set_meta("scan_window_start", window[0] if window is not None else "")
        self._set_meta("scan_window_end", window[1] if window is not None else "")
        self._set_meta("scan_state", "done")

    def _note_malformed(self, ordinal: int, gen: int) -> None:
        placeholder = f"malformed:listing:{ordinal}"  # ":" is not in a valid message identity (_ID), so no provider message can carry this id
        self._conn.execute(
            "INSERT OR REPLACE INTO msgs (message_id, source_id, status, reason, version, sort_ts, seen_gen) VALUES (?,?,?,?,?,?,?)",
            (placeholder, source_id_for(placeholder), "failed", "malformed_message", None, None, gen),
        )

    def _note(self, item: Listed, gen: int) -> None:
        """A VALID listing entry (its identity is a well-formed string): new or changed ones become pending, unchanged ones are kept."""
        row = self._conn.execute("SELECT status, version FROM msgs WHERE message_id=?", (item.message_id,)).fetchone()
        if row is not None and row["version"] == item.version and row["status"] in ("indexed", "pending"):
            self._conn.execute("UPDATE msgs SET seen_gen=? WHERE message_id=?", (gen, item.message_id))
            return  # unchanged since it was last indexed (or judged)
        try:
            stamp = to_epoch(item.date) if item.date else None
        except ValueError:
            stamp = None
        self._conn.execute("DELETE FROM postings WHERE key=?", (item.message_id,))
        self._conn.execute(
            "INSERT OR REPLACE INTO msgs (message_id, source_id, status, reason, version, sort_ts, seen_gen) VALUES (?,?,?,?,?,?,?)",
            (item.message_id, source_id_for(item.message_id), "pending", None, item.version, stamp, gen),
        )

    # -- indexing: parse and store, a bounded slice at a time, newest first ----------------------------------------------------------------------------------------
    def run(self, max_messages: int = 10, *, yield_to: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Index at most `max_messages` pending messages, newest first (by stored date), then return, so a question is never queued behind a whole ingestion."""
        self._require()
        done = 0
        with self._lock:
            self._transaction(lambda: self._set_meta("paused", ""))
        for message_id in self._pending(max_messages):
            if self.cancelled.is_set():
                self._transaction(lambda: self._set_meta("paused", "cancelled"))
                break
            if yield_to is not None and yield_to():
                break
            self._index_one(message_id)
            done += 1
        return {"indexed_now": done, **self.coverage()}

    def _pending(self, limit: int) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT message_id FROM msgs WHERE status='pending' ORDER BY (sort_ts IS NULL), sort_ts DESC, message_id LIMIT ?", (limit,)
            ).fetchall()
        return [r["message_id"] for r in rows]

    def _index_one(self, message_id: str) -> None:
        self._hit("msg:before")
        parsed: Parsed | None = None
        status, reason = "indexed", None
        try:
            parsed = parse(self._mailbox.read(message_id), allow_unknown_date=self.source_type in UNDATED_SOURCES)
            if parsed.message_id != message_id:
                raise MailError("malformed_message")  # a record that is not the one asked for
            if not check_text("\n".join((parsed.subject, parsed.sender, parsed.body))).usable:  # MAIL-12: checked before anything is stored or indexed
                raise MailError("unreadable")  # read again at the next listing, so a scanner that was down is caught up
        except MailError as error:
            parsed, status, reason = None, "failed", error.reason
        self._hit("msg:extracted")
        self._transaction(lambda: self._store(message_id, status, reason, parsed))
        self._hit("msg:after_commit")

    def _store(self, message_id: str, status: str, reason: str | None, parsed: Parsed | None) -> None:
        fields: tuple[Any, ...] = (None, None, None, None, None, None)
        if parsed is not None:
            fields = (sha256_text(parsed.text()), parsed.sort_ts, parsed.sender, parsed.date, parsed.subject, parsed.body)
        changed = self._conn.execute(
            "UPDATE msgs SET status=?, reason=?, content_sha=?, sort_ts=CASE WHEN ?='indexed' THEN ? ELSE sort_ts END, "
            "sender=?, date=?, subject=?, body=? WHERE message_id=? AND status='pending'",
            (status, reason, fields[0], status, *fields[1:], message_id),
        ).rowcount
        if changed and parsed is not None:
            self._post(message_id, parsed.text())
        self._hit("msg:mid_commit")

    def _discard_cached_text(self) -> None:
        self._conn.execute(
            "UPDATE msgs SET status='pending', reason=NULL, content_sha=NULL, sender=NULL, date=NULL, subject=NULL, body=NULL WHERE status='indexed'"
        )

    def forget(self, record_id: str) -> None:
        """GDPR Art. 17: erase one record's stored text, status and postings from this index (a record source keeps its id as the message id)."""

        def wipe() -> None:
            self._conn.execute("DELETE FROM postings WHERE key IN (SELECT message_id FROM msgs WHERE message_id=? OR source_id=?)", (record_id, record_id))
            self._conn.execute("DELETE FROM msgs WHERE message_id=? OR source_id=?", (record_id, record_id))

        self._transaction(wipe)

    def purge(self) -> None:
        """Drop every stored message and status: used when the source is revoked or re-designated."""

        def wipe() -> None:
            self._conn.execute("DELETE FROM msgs")
            self._conn.execute("DELETE FROM postings")
            self._conn.execute("DELETE FROM meta")

        self._transaction(wipe, guarded=False)  # the purge is what a revocation triggers: it must always be able to run
        with self._lock:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # the WAL's copies of the purged pages go to the file and the WAL is reset

    # -- coverage ------------------------------------------------------------------------------------------------------------------------------------------
    def coverage(self) -> dict[str, Any]:
        """Summarise indexed message counts by status and by reason for coverage reporting."""
        derived = self._mailbox.derived  # pages the Core works out from the items are read by the chat, and are not items of the owner's
        own = (len(derived), derived) if derived else (1, "")
        with self._lock:
            counts = {
                r["status"]: r["n"]
                for r in self._conn.execute("SELECT status, count(*) AS n FROM msgs WHERE substr(message_id, 1, ?) != ? GROUP BY status", own)
            }
            reasons = {r["reason"]: r["n"] for r in self._conn.execute("SELECT reason, count(*) AS n FROM msgs WHERE reason IS NOT NULL GROUP BY reason")}
            failed_reasons = {
                r["reason"]: r["n"]
                for r in self._conn.execute("SELECT reason, count(*) AS n FROM msgs WHERE status='failed' AND reason IS NOT NULL GROUP BY reason")
            }
            missing = self._conn.execute("SELECT count(*) AS n FROM msgs WHERE sort_ts IS NULL AND status != 'failed'").fetchone()["n"]
            newest = self._conn.execute("SELECT max(sort_ts) AS t FROM msgs WHERE status='indexed'").fetchone()["t"]
            listing_finished = self._meta("scan_state") == "done"
            limited = listing_finished and self._meta("scan_cut_off") == "1"
            scan_done = listing_finished and not limited
            start, end = self._meta("scan_window_start"), self._meta("scan_window_end")
            paused = self._meta("paused") or None
        out = {
            "total": sum(counts.values()),
            "searched": counts.get("indexed", 0),
            "pending": counts.get("pending", 0),
            "failed": counts.get("failed", 0),
            "missing_timestamps": missing,
            "reasons": reasons,
            "failed_reasons": failed_reasons,
            "scan_complete": scan_done,
            **({"coverage_limited": True} if limited else {}),
            **({"coverage_window": {"starts_at": start, "ends_at": end}} if limited and start and end else {}),
            "paused": paused,
            "newest_ts": None if newest is None else float(newest),  # seconds since the epoch, UTC: compared as numbers, formatted only for display
        }
        out["complete"] = scan_done and paused is None and out["pending"] == 0 and out["failed"] == 0
        return out

    def unreadable(self, limit: int = TRIAGE_LIMIT, *, offset: int = 0) -> tuple[list[dict[str, Any]], bool]:
        """Failed message bodies, not attachments. Return no mailbox IDs, envelope fields, paths or body text."""
        if not self._access.permitted(self.source_type):
            return [], False
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_id, reason, sort_ts FROM msgs WHERE status='failed' ORDER BY sort_ts DESC, source_id LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
        reasons = {"malformed_message": "corrupt", "corrupt": "corrupt", "oversized": "too_large"}
        return [
            {
                "file_id": r["source_id"], "format": "message",
                "reason_code": reasons.get(r["reason"], "extraction_failed"),
                "size_bytes": None, "modified": None, "message_date": iso_utc(r["sort_ts"]),
            }
            for r in rows[:limit]
        ], len(rows) > limit  # fmt: skip

    def _unreadable_count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM msgs WHERE status='failed'").fetchone()[0])

    def list_useful(self, limit: int = 30) -> list[dict[str, Any]]:
        """Indexed messages that carry something the owner may need to act on, newest first: a bill or payment, an appointment or travel booking, a delivery, a reply owed, or a deadline. Deterministic keyword rules over the stored text; the result holds the kind, sender and date only (no subject, no body text, no mailbox id, no attachment)."""
        self._require()
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_id, sender, subject, body, sort_ts FROM msgs WHERE status='indexed' ORDER BY sort_ts DESC, source_id LIMIT ?",
                (USEFUL_SCAN_LIMIT,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        cap = max(0, min(limit, 100))
        read = self.understood()
        for r in rows:
            if len(out) >= cap:
                break
            if (known := read.get(r["source_id"])) is not None:  # the model has read this message: what it says it is, and what code could confirm
                kind, _, day, money = known
                if kind in ACTIONS:
                    out.append({"source_id": r["source_id"], "kind": kind, "sender": r["sender"], "date": iso_utc(r["sort_ts"]), "amount": money, "due": day})
                continue
            if (kind := useful_kind(r["subject"] or "", r["body"] or "") or "") == "":
                continue
            body = r["body"] or ""
            stated = stated_amount(body, alone=True) if kind == "bill" else None
            due = _ISO_DAY.search(body)
            out.append(
                {
                    "source_id": r["source_id"],
                    "kind": kind,
                    "sender": r["sender"],
                    "date": iso_utc(r["sort_ts"]),
                    "amount": stated[0] if stated else None,
                    "due": due.group(0) if due and _valid_day(due.group(0)) else None,
                }
            )
        return out

    @property
    def attachment_store_connected(self) -> bool:
        """INS-01 / PAGE-01: whether an attachment index is connected here. False means the attachment facts are not built (status not_built)."""
        return self._attachment_store is not None

    def list_attachment_facts(self, limit: int = MAX_FACTS) -> list[dict[str, Any]]:
        """INS-01 / PAGE-01: read-only facts about the attachments of indexed messages (name, type, date, sender, amount, due date), newest message first.
        Empty unless the mail grant and the mail-attachment grant both hold now and an attachment store is connected. No text, no mailbox id."""
        self._require()
        if self._attachment_store is None or not self._attachment_allowed(lambda: True):
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_id, content_sha, sender, sort_ts FROM msgs WHERE status='indexed' AND content_sha IS NOT NULL "
                "ORDER BY sort_ts DESC, source_id LIMIT ?",
                (USEFUL_SCAN_LIMIT,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        cap = max(0, min(limit, MAX_FACTS))
        for r in rows:
            if len(out) >= cap:
                break
            entries = self._attachment_store.stored(str(r["source_id"]), str(r["content_sha"]))
            for fact in attachment_facts(entries or [], sender=str(r["sender"] or ""), sent=iso_utc(r["sort_ts"]) or ""):
                if len(out) >= cap:
                    break
                out.append(fact)
        return out

    def fingerprints(self) -> dict[str, tuple[str, str | None]] | None:
        """UC-005: every indexed item's content hash and date, by source id (no content). None while this source is not permitted."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            rows = self._conn.execute("SELECT source_id, content_sha, sort_ts FROM msgs WHERE status='indexed'").fetchall()
        return {r["source_id"]: (str(r["content_sha"]), _dated(r["sort_ts"])) for r in rows}

    # -- the source store: what a citation is checked against ----------------------------------------------------------------------------------------------------
    def get(self, source_id: str) -> StoredSource | None:
        """The message as indexed, but only while the mailbox still holds exactly those stored fields. Changed, deleted, malformed now, or access ended: None (fail closed)."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM msgs WHERE source_id=? AND status='indexed'", (source_id,)).fetchone()
        if row is None:
            return None
        parsed = self._current(row)
        if parsed is None:
            return None
        return StoredSource(row["source_id"], self.source_type, parsed.text(), parts=parsed.parts(), sensitivity=self.label, dated=_dated(row["sort_ts"]))

    def priority_metadata(self, source_id: str) -> tuple[str, str, str] | None:
        """Read only one currently verified message's subject, date and exact version for an owner mark."""
        if not self._access.permitted(self.source_type):
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM msgs WHERE source_id=? AND status='indexed'", (source_id,)).fetchone()
        parsed = self._current(row) if row is not None else None
        if parsed is None or not self._access.permitted(self.source_type):
            return None
        return parsed.subject, parsed.date, str(row["content_sha"])

    def attachment_review_available(self, current_authority: Callable[[], bool]) -> bool:
        """Report whether attachment review is possible, given the mailbox and the current authority."""
        return self._mailbox.supports_attachment_snapshot() and self._attachment_allowed(current_authority)

    def review_attachment_choices(self, source_id: str, expected_body: str, current_authority: Callable[[], bool]) -> dict[str, Any]:
        """Owner request only: list one chosen message's quarantined choices; never add them to the index."""
        raw = self._attachment_bytes(source_id, expected_body, current_authority)
        choices, blocked = list_selected_attachments(raw)
        self._require_attachment(current_authority)
        return {
            "message_sha256": hashlib.sha256(raw).hexdigest(),
            "choices": [{"path": list(path), "name": label} for path, label in choices],
            "blocked": blocked,
        }

    def review_attachment(
        self,
        source_id: str,
        expected_body: str,
        selection: SelectedAttachment,
        current_authority: Callable[[], bool],
    ) -> ReviewedAttachment:
        """Read only one exact selected MIME part with an independent, still-current review grant."""
        return review_selected_attachment(
            selection,
            read_message_snapshot=lambda: self._attachment_bytes(source_id, expected_body, current_authority),
            current_authority=lambda: self._attachment_allowed(current_authority),
        )

    def attachment_search_targets(self, limit: int, current_authority: Callable[[], bool]) -> tuple[tuple[MailboxAttachmentTarget, ...], bool]:
        """Return up to limit attachment search targets that the current authority allows."""
        self._require_attachment(current_authority)
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_id,content_sha,version FROM msgs WHERE status='indexed' AND content_sha IS NOT NULL AND version IS NOT NULL "
                "ORDER BY sort_ts DESC,message_id LIMIT ?",
                (limit + 1,),
            ).fetchall()
        self._require_attachment(current_authority)
        partial = len(rows) > limit or not self.coverage()["complete"]
        return tuple(MailboxAttachmentTarget(str(row["source_id"]), str(row["content_sha"]), str(row["version"])) for row in rows[:limit]), partial

    def search_attachment_message(
        self,
        target: MailboxAttachmentTarget,
        pattern: re.Pattern[str],
        current_authority: Callable[[], bool],
        before_deadline: Callable[[], bool],
    ) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]], bool]:
        """Search one message's attachment for the pattern and return the matches and scan counts."""
        raw = self._attachment_bytes(target.source_id, target.body_version, current_authority, expected_listing=target.listing_version)
        found, scans, partial = search_mailbox_snapshot(raw, pattern, lambda: self._attachment_allowed(current_authority), before_deadline)
        row = self._attachment_row(target.source_id)
        self._require_attachment(current_authority)
        if row is None or row["content_sha"] != target.body_version or row["version"] != target.listing_version:
            raise AttachmentRefused("attachment_message_changed")
        return str(row["subject"] or ""), hashlib.sha256(raw).hexdigest(), found, scans, partial

    def inspect_mailbox_attachment(
        self,
        target: MailboxAttachmentTarget,
        selection: SelectedAttachment,
        current_authority: Callable[[], bool],
    ) -> ReviewedAttachment:
        """Review the selected attachment of a mailbox message from a snapshot of its bytes."""
        return review_selected_attachment(
            selection,
            read_message_snapshot=lambda: self._attachment_bytes(
                target.source_id,
                target.body_version,
                current_authority,
                expected_listing=target.listing_version,
            ),
            current_authority=lambda: self._attachment_allowed(current_authority),
        )

    def _attachment_allowed(self, current_authority: Callable[[], bool]) -> bool:
        # The caller binds the active owner and the grant generations; the
        # data layer also requires both scopes independently at every byte boundary.
        return (
            self._attachment_scope is not None
            and current_authority()
            and self._access.permitted(self.source_type)
            and (self._attachment_permitted() if self._attachment_permitted is not None else self._access.permitted(self._attachment_scope))
        )

    def _require_attachment(self, current_authority: Callable[[], bool]) -> None:
        if not self._attachment_allowed(current_authority):
            raise AttachmentRefused("attachment_permission_changed")

    def _attachment_row(self, source_id: str):
        with self._lock:
            return self._conn.execute("SELECT * FROM msgs WHERE source_id=? AND status='indexed'", (source_id,)).fetchone()

    def _attachment_bytes(
        self,
        source_id: str,
        expected_body: str,
        current_authority: Callable[[], bool],
        *,
        expected_listing: str | None = None,
    ) -> bytes:
        def checkpoint() -> None:
            self._require_attachment(current_authority)

        checkpoint()
        row = self._attachment_row(source_id)
        if (
            row is None
            or row["content_sha"] != expected_body
            or not row["version"]
            or (expected_listing is not None and row["version"] != expected_listing)
            or self._current(row) is None
        ):
            checkpoint()
            raise AttachmentRefused("attachment_message_changed")
        try:
            raw = require_clean(self._mailbox.review_snapshot(row["message_id"], row["version"], checkpoint))
        except PermissionRevoked:
            raise AttachmentRefused("attachment_permission_changed") from None
        except AttachmentSnapshotChanged:
            raise AttachmentRefused("attachment_message_changed") from None
        except OSError:
            raise AttachmentRefused("attachment_message_unavailable") from None
        if self._current(row) is None or self._attachment_row(source_id) != row:
            checkpoint()
            raise AttachmentRefused("attachment_message_changed")
        checkpoint()
        return raw

    def _current(self, row: Any) -> Parsed | None:
        try:
            parsed = parse(self._mailbox.read(row["message_id"]), allow_unknown_date=self.source_type in UNDATED_SOURCES)
        except (MailError, PermissionRevoked):
            return None
        if parsed.message_id == row["message_id"] and sha256_text(parsed.text()) != row["content_sha"]:
            self._requeue(
                row["message_id"]
            )  # the bytes changed under an unchanged marker (same size, same mtime): never serve the old text, and index the new text again
            return None
        return parsed if parsed.message_id == row["message_id"] else None

    def _requeue(self, message_id: str) -> None:
        def mark() -> None:
            self._conn.execute("DELETE FROM postings WHERE key=?", (message_id,))
            self._conn.execute("UPDATE msgs SET status='pending', reason=NULL, version=NULL WHERE message_id=? AND status='indexed'", (message_id,))

        try:
            self._transaction(mark)
        except Exception:  # noqa: BLE001  (a store that cannot be written right now stays honest: the text is already refused, the next scan will see it)
            return

    # -- the retriever --------------------------------------------------------------------------------------------------------------------------------------------
    def search(self, source_type: str, query: str) -> Iterable[dict[str, Any]]:
        """Passages (a stored header line, or one paragraph of a body) with exact spans and `message_part` locators, best match first, newest first among equals. Messages that
        changed since they were indexed are skipped, never answered from their old text."""
        words = question_terms(query)
        if source_type != self.source_type or not words:
            return []
        self._require()
        derived = self._mailbox.derived
        if not derived:
            return self._best(words)
        # worked-out pages have places of their own, so they never push the owner's own records out of the result
        pages, own = self._best(words, derived, True)[:DERIVED_LIMIT], self._best(words, derived, False)
        # and they only speak when they answer the question as well as a record does: a monthly total has "home" in it, but is not the home insurance
        return [page for page in pages if not own or matched(words, page["text"]) >= matched(words, own[0]["text"])] + own

    def _best(self, words: list[str], derived: str = "", worked_out: bool = False) -> list[dict[str, Any]]:
        weights = self._weights(words)
        scored = [
            row for row in self._scored(weights, "JOIN msgs m ON m.message_id=p.key", "m.sort_ts") if not derived or row[0].startswith(derived) == worked_out
        ]
        found = self._rank(
            weights,
            scored,
            self._fetch,
            self._passages,
            lambda row: (-(row["sort_ts"] or 0.0), row["message_id"]),
            lambda row: self.get(row["source_id"]) is not None,
            self._around,
        )
        return [passage for passage in found if bool(passage.get("derived")) == worked_out]

    @staticmethod
    def _key_of(row: Any) -> str:
        return str(row["message_id"])

    @staticmethod
    def _around(_row: Any, passages: list[dict[str, Any]], scores: list[float], _window: int) -> list[dict[str, Any]]:
        """The parts of a message that match, best first, and its own words with them: a subject matches the question, and the answer stands in the message."""
        ranked = sorted(range(len(passages)), key=lambda n: (-scores[n], n))
        chosen = [n for n in ranked if scores[n] > 0][:MESSAGE_PARTS]
        if not any(passages[n]["evidence"]["locator"]["message_part"] == "body" for n in chosen):
            chosen += [n for n, p in enumerate(passages) if p["evidence"]["locator"]["message_part"] == "body" and "attribution" not in p][:1]
        return [passages[n] for n in chosen]

    def _fetch(self, keys: list[str]) -> list[Any]:
        rows: list[Any] = []
        with self._lock:
            for at in range(0, len(keys), FETCH_CHUNK):
                part = keys[at : at + FETCH_CHUNK]
                rows += self._conn.execute(f"SELECT * FROM msgs WHERE status='indexed' AND message_id IN ({','.join('?' for _ in part)})", part).fetchall()  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        return rows

    def _texts(self) -> Iterator[tuple[str, str]]:
        for row in self._conn.execute("SELECT * FROM msgs WHERE status='indexed'"):
            yield row["message_id"], Parsed(row["message_id"], row["sender"], row["date"], row["subject"], row["body"], row["sort_ts"] or 0.0).text()

    def _passages(self, row: Any) -> list[dict[str, Any]]:
        parsed = Parsed(row["message_id"], row["sender"], row["date"], row["subject"], row["body"], row["sort_ts"] or 0.0)
        text, version = parsed.text(), sha256_text(parsed.text())
        body_start = parsed.parts()["body"][0]
        spans = [("headers", a, b, False) for a, b in parsed.header_spans()] + [
            ("body", body_start + a, body_start + b, quoted) for a, b, quoted in body_runs(parsed.body)
        ]
        return [
            {
                "evidence": {
                    "source_id": row["source_id"],
                    "source_type": self.source_type,
                    "version_sha256": version,
                    "locator": {"kind": "message_part", "message_part": part},
                    "span": {"start": start, "end": end},
                },
                "text": text[start:end],
                **({"derived": True} if self._mailbox.derived and row["message_id"].startswith(self._mailbox.derived) else {}),
                **({"attribution": "quoted"} if quoted else {}),  # UC-047: not the stored sender's own words
            }
            for part, start, end, quoted in spans
            if end > start
        ]


__all__ = ["InMemoryMailbox", "ListPage", "Listed", "MailError", "MailIndex", "Mailbox", "Parsed", "is_quoted", "parse", "quoted_from", "source_id_for"]
