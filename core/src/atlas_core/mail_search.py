"""Search, sort and filter the owner's mail, including the text inside attachments.

Works on messages the owner has granted: each message is its stored fields (id, sender, date, subject, body) plus its raw
RFC 822 bytes when attachment search is granted. Nothing here opens a mailbox by itself; the caller passes the bytes it
was allowed to read. Attachment text is kept only in an encrypted index (AES-256-GCM, one file per message, bound to the
message id), keyed by the owner's key from the platform key store. A changed message is read again; a removed one is dropped on the next
index run. An attachment that cannot be read is reported as "not searched" with a reason, never silently skipped.

Query: words are ANDed; "a phrase" must match exactly; -word excludes. Matching is whole-word and case-insensitive.

A mail request typed as a sentence (`parse_request`) is read by fixed rules only, never by a model: a part the rules cannot read is named and nothing is
guessed.
"""

from __future__ import annotations

import contextlib
import email
import email.policy
import email.utils
import hashlib
import json
import os
import re
import secrets
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .document_formats import EXTRACTORS, ExtractionError

MAX_QUERY_CHARS = 300
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024  # a mail-level cap; a file between the cap and the extractor limit is 'oversized' from the registry
MAX_LINES_PER_ATTACHMENT = 2000
MAX_HITS = 200
KEY_BYTES = 32
NONCE_BYTES = 12
MAGIC = b"ATMX1"
SORTS = ("date", "sender", "subject")
# A declared type that names its format wins; any other type is read by the attachment's file extension (never guessed from the bytes).
_DECLARED_SUFFIX = {
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/pdf": ".pdf",
}
_DECLARED_TEXT = ("text/plain", "text/markdown", "text/csv")
_REASON_CODE = {"unsupported_format": "format_not_supported"}  # registry reason codes that the mail index reports under its older names


class MailSearchError(Exception):
    """Error raised for an invalid or unsupported mail search, carrying a short code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ---------- query ----------


@dataclass(frozen=True)
class Query:
    """A parsed mail search with its required words and excluded words."""

    words: tuple[str, ...]
    excluded: tuple[str, ...]

    def patterns(self, terms: Iterable[str]) -> list[re.Pattern[str]]:
        """Compile case-insensitive whole-word regular expressions for the given terms."""
        return [re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)", re.IGNORECASE) for t in terms]


def parse_query(text: str) -> Query:
    """Parse a search string into a Query, rejecting empty or over-long input."""
    if not isinstance(text, str) or not text.strip():
        raise MailSearchError("empty_query")
    if len(text) > MAX_QUERY_CHARS:
        raise MailSearchError("query_too_long")
    words: list[str] = []
    excluded: list[str] = []
    for match in re.finditer(r'(-?)(?:"([^"]+)"|(\S+))', text):
        negative, phrase, word = match.group(1) == "-", match.group(2), match.group(3)
        term = (phrase if phrase is not None else word).strip()
        if not term or term == "-":
            continue
        (excluded if negative else words).append(term)
    if not words and not excluded:
        raise MailSearchError("empty_query")
    if not words:
        raise MailSearchError("only_exclusions")
    return Query(tuple(words), tuple(excluded))


def _matches(query: Query, text: str) -> bool:
    return all(p.search(text) for p in query.patterns(query.words)) and not any(p.search(text) for p in query.patterns(query.excluded))


# ---------- a mail request typed as a sentence ----------


@dataclass(frozen=True)
class MailRequest:
    """How one sentence was understood. With a `problem` nothing may be searched; the other fields are then incomplete."""

    words: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()
    sender: str | None = None
    since: str | None = None  # ISO date, inclusive
    until: str | None = None  # ISO date, inclusive
    with_attachments: bool = False
    sort: str = "date"
    descending: bool = True
    problem: str | None = None


_ASK = r"(?:please\s+)?(?:(?:can|could|would)\s+you\s+(?:please\s+)?)?"
_DETERMINERS = r"(?:(?:all|any|the|my|of|me)\s+)*"
_NOUN = r"(?:e-?mails?|mails?|messages?|gmail|inbox)"
# "show me my emails ...": a command and then a mail word. After a singular mail word only a rule may follow ("find email address" is not one).
_COMMAND = re.compile(
    _ASK + r"(?:show|find|search|list|get|fetch)\s+" + _DETERMINERS + r"(?P<noun>(?:(?:g?mail|inbox)\s+)?" + _NOUN + r")(?![\w'-])", re.IGNORECASE
)
# "emails from Amy ...": a mail word directly followed by a rule.
_BARE = re.compile(_DETERMINERS + r"(?P<noun>e-?mails?|g?mail)(?![\w'-])", re.IGNORECASE)
_STARTER = re.compile(
    r"""\s*(?:,\s*)?(?:$|["“]|-\w|(?:from|about|containing|mentioning|regarding|saying|with|without|since|before|after|between|not|newest|oldest|sort|sorted"""
    r"""|for|that\s+(?:mention|contain|say|have)s?)(?![\w'-]))""",
    re.IGNORECASE,
)
_TOKENS = re.compile(r"""(-?)(?:"([^"]*)"|“([^”]*)”)|(,)|([^\s,"“”]+)""")
_MONTHS = {
    name: number
    for number, full in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1)
    for name in (full, full[:3])
}
_ARTICLES = frozenset({"a", "an", "the"})
_INTRODUCERS = frozenset({"about", "containing", "mentioning", "regarding", "saying", "for"})
_CLAUSES = _INTRODUCERS | frozenset({"from", "with", "without", "since", "before", "after", "between", "not", "newest", "oldest", "sort", "sorted", "that"})
# Words that read as an instruction the rules do not know. In quotes they are ordinary words.
_UNREAD = frozenset(
    """or but except excluding without no unread read starred what why how when where which who whom should does did say says said to sent received by
    older newer latest recent recently newest oldest first last this next today yesterday tomorrow after until till during attachment attachments
    have has order""".split()  # noqa: SIM905
)


class _Unclear(Exception):
    pass


def _is_request(text: str) -> str | None:
    """The part after the opening words of a clear mail request, or None when the text is not clearly one."""
    found = _COMMAND.match(text)
    if found:
        rest = text[found.end() :]
        return rest if found["noun"].lower().endswith(("s", "gmail", "inbox")) or _STARTER.match(rest) else None
    found = _BARE.match(text)
    if not found:
        return None
    rest = text[found.end() :]
    # without a command, anything with a question mark ("mail from the council says I owe. Right?") stays a question
    return rest if "?" not in rest and _STARTER.match(rest) and rest.strip(" ,.?!") else None


def _bare(token: tuple[str, str, bool]) -> str:
    """The lower-case word of an unquoted token; empty for a quoted phrase or a comma."""
    return "" if token[2] else token[1].lower()


def _date(tokens: list[tuple[str, str, bool]], at: int, clause: str) -> tuple[date, int]:
    """One explicit date (2026-03-05, 5 March 2026 or March 5, 2026) starting at `at`: (day, next position)."""
    words = [_bare(t) for t in tokens[at : at + 4]]
    words += [""] * (4 - len(words))
    unclear = _Unclear(f'Give a full date after "{clause}", for example 2026-03-05 or 5 March 2026.')
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", words[0]):
            return date.fromisoformat(words[0]), at + 1
        day = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", words[0])
        if day and words[1] in _MONTHS and re.fullmatch(r"\d{4}", words[2]):
            return date(int(words[2]), _MONTHS[words[1]], int(day[1])), at + 3
        day = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", words[1])
        year = 3 if words[2] == "," else 2
        if words[0] in _MONTHS and day and re.fullmatch(r"\d{4}", words[year]):
            return date(int(words[year]), _MONTHS[words[0]], int(day[1])), at + year + 1
    except ValueError:
        raise unclear from None
    raise unclear


def _name(tokens: list[tuple[str, str, bool]], at: int) -> tuple[str, int]:
    """The sender after "from": a quoted name, one word, or several words when the further ones are capitalised."""
    if at < len(tokens) and tokens[at][2]:
        if tokens[at][0] == "-":
            raise _Unclear('Leaving a sender out is not supported; say who the mail is "from".')
        return tokens[at][1], at + 1
    name: list[str] = []
    while at < len(tokens) and _bare(tokens[at]) not in ("", ",", "and") and _bare(tokens[at]) not in _CLAUSES:
        name.append(tokens[at][1])
        at += 1
    if name and name[0].lower() in ("last", "this", "next", "today", "yesterday", *_MONTHS.keys() - {"may"}):
        raise _Unclear(f'"from {name[0]}" reads like a date. Use since, before or between with full dates, or put a sender\'s name in quotes.')
    refused = _UNREAD | _ARTICLES | frozenset(_MONTHS) - {"may"}
    if not name or any(w.lower() in refused for w in name) or name[0].startswith("-") or any(not w[0].isupper() for w in name[1:]):
        raise _Unclear('Atlas could not tell where the sender\'s name ends. Put it in quotes, for example from "Amy Jones".')
    return " ".join(name), at


def _tokenise(rest: str) -> list[tuple[str, str, bool]]:
    """(minus sign, text, quoted) for each word, quoted phrase and comma, without a closing "please" or "thanks"."""
    if rest.count('"') % 2 or rest.count("“") != rest.count("”"):
        raise _Unclear("A quotation mark is not closed.")
    tokens: list[tuple[str, str, bool]] = []
    for sign, plain, curly, comma, word in _TOKENS.findall(rest):
        if comma:
            tokens.append(("", ",", False))
        elif word:
            clean = word.rstrip(".?!:;")
            if clean:
                tokens.append(("", clean, False))
        else:
            phrase = (plain or curly).strip()
            if phrase:
                tokens.append((sign, phrase, True))
    while tokens and _bare(tokens[-1]) in ("please", "thanks", ","):
        tokens.pop()
    return tokens


class _Reader:
    """Reads the tokens of one request, one rule at a time, in the order the rules are listed in `_rule`."""

    def __init__(self, tokens: list[tuple[str, str, bool]]) -> None:
        self.tokens = tokens
        self.at = 0
        self.words: list[str] = []
        self.excluded: list[str] = []
        self.found: dict[str, Any] = {}
        self.after_exclusion = False

    def read(self) -> MailRequest:
        """Parse all tokens and return the resulting mail request."""
        while self.at < len(self.tokens):
            self._step()
        return self._request()

    def _following(self) -> str:
        return _bare(self.tokens[self.at]) if self.at < len(self.tokens) else ""

    def _once(self, key: str, value: object, what: str) -> None:
        if key in self.found:
            raise _Unclear(f"The {what} is given twice.")
        self.found[key] = value

    def _step(self) -> None:
        token = self.tokens[self.at]
        sign, text, quoted = token
        low = _bare(token)
        self.at += 1
        following = self._following()
        if quoted:
            (self.excluded if sign else self.words).append(text)
            self.after_exclusion = bool(sign)
        elif low == "," or low in _ARTICLES:
            return
        elif low == "and":
            if self.after_exclusion and following not in _CLAUSES and not following.startswith("-"):
                raise _Unclear('It is unclear whether the word after "and" is also left out. Write "not" before each word to leave out.')
        else:
            self.after_exclusion = False
            self._rule(text, low, following)

    def _rule(self, text: str, low: str, following: str) -> None:
        if low == "not" or (text.startswith("-") and len(text) > 1):
            self._leave_out(text, low)
        elif low == "from":
            name, self.at = _name(self.tokens, self.at)
            self._once("sender", name, "sender")
        elif low in _INTRODUCERS:
            return
        elif low == "that" and following in ("mention", "mentions", "contain", "contains", "say", "says", "have", "has"):
            self.at += 0 if following in ("have", "has") else 1
        elif low in ("with", "have", "has"):
            self._with(low)
        elif low in ("since", "before", "between"):
            self._dates(low)
        elif low in ("newest", "oldest") and following == "first":
            self._once("order", ("date", low == "newest"), "order")
            self.at += 1
        elif low in ("sort", "sorted"):
            self._sort(following)
        else:
            self._plain(text, low, following)

    def _leave_out(self, text: str, low: str) -> None:
        term = text[1:]
        if low == "not":
            while self._following() in _ARTICLES:
                self.at += 1
            if self.at == len(self.tokens) or self.tokens[self.at][1] == "," or self._following() in _CLAUSES | _UNREAD:
                raise _Unclear('Say which word to leave out after "not".')
            term = self.tokens[self.at][1]
            self.at += 1
        self.excluded.append(term)
        self.after_exclusion = True

    def _with(self, low: str) -> None:
        skip = self.at
        while skip < len(self.tokens) and _bare(self.tokens[skip]) in _ARTICLES:
            skip += 1
        target = _bare(self.tokens[skip]) if skip < len(self.tokens) else ""
        if target in ("attachment", "attachments"):
            self.found["attachments"] = True
        elif not (low == "with" and target in ("word", "words", "phrase")):
            raise _Unclear('After "with" Atlas understands "attachments" or "the words ...".')
        self.at = skip + 1

    def _dates(self, low: str) -> None:
        first, self.at = _date(self.tokens, self.at, low)
        if low == "since":
            self._once("since", first, "start date")
        elif low == "before":
            self._once("until", first - timedelta(days=1), "end date")
        else:
            if self._following() != "and":
                raise _Unclear('Write two full dates as "between 2026-03-01 and 2026-03-31".')
            last, self.at = _date(self.tokens, self.at + 1, low)
            self._once("since", first, "start date")
            self._once("until", last, "end date")

    def _sort(self, following: str) -> None:
        key = self.at + 1 if following == "by" else self.at
        by = _bare(self.tokens[key]) if key < len(self.tokens) else ""
        if by not in SORTS:
            raise _Unclear('Atlas can sort by date, sender or subject, or show "newest first" or "oldest first".')
        self._once("order", (by, by == "date"), "order")
        self.at = key + 1

    def _plain(self, text: str, low: str, following: str) -> None:
        dated = low in ("in", "on") and (following in _MONTHS or re.match(r"\d", following))
        if not re.search(r"\w", text) or re.match(r"[a-z_]+:\S", low) or low in _UNREAD or dated:
            raise _Unclear(f'Atlas could not tell what "{text}" means here. If it is a word the message must hold, put it in quotes.')
        self.words.append(text)

    def _request(self) -> MailRequest:
        since, until = self.found.get("since"), self.found.get("until")
        if since and until and since > until:
            raise _Unclear("The dates leave no day to search: the start is after the end.")
        if not self.words and not self.found.get("sender"):
            raise _Unclear('Give at least one word the message must hold, or a sender, for example "emails from Amy about the boiler".')
        sort, descending = self.found.get("order", ("date", True))
        return MailRequest(
            tuple(self.words),
            tuple(self.excluded),
            self.found.get("sender"),
            since.isoformat() if since else None,
            until.isoformat() if until else None,
            bool(self.found.get("attachments")),
            sort,
            descending,
        )


def parse_request(text: str) -> MailRequest | None:
    """A typed sentence as mail rules; None when it is not clearly a mail request."""
    stripped = text.strip()
    rest = _is_request(stripped)
    if rest is None:
        return None
    if len(stripped) > MAX_QUERY_CHARS:
        return MailRequest(problem=f"A mail request can be at most {MAX_QUERY_CHARS} characters.")
    try:
        return _Reader(_tokenise(rest)).read()
    except _Unclear as unclear:
        return MailRequest(problem=str(unclear))
    except OverflowError:
        return MailRequest(problem="That date is out of range.")


# ---------- attachments ----------


@dataclass
class Attachment:
    """An attachment's name with whether it was searched and, if not, the reason."""

    name: str
    status: str  # "searched" or "not_searched"
    reason: str = ""
    lines: list[str] = field(default_factory=list)


def _document_lines(suffix: str, payload: bytes) -> tuple[list[str], str]:
    """The text lines of one attachment, read by the shared format registry (document_formats.EXTRACTORS) with the same refusal, limit and
    OCR-needed states as the document index. Returns the lines and a partial reason ('' when all of it was read)."""
    extractor = EXTRACTORS.get(suffix)
    if extractor is None:
        raise MailSearchError("pdf_parser_not_installed" if suffix == ".pdf" else "format_not_supported")
    try:
        result = extractor.extract(payload)
    except ExtractionError as error:
        raise MailSearchError(_REASON_CODE.get(error.reason, error.reason)) from None
    if result.review_pages:
        partial = "ocr_required"  # some pages have no readable text: they are named as not read, never guessed
    elif result.unread_document_parts:
        partial = "unread_document_parts"
    else:
        partial = ""
    return [line for line in result.text.splitlines() if line.strip()], partial


def extract(raw: bytes) -> list[Attachment]:
    """Every attachment of one message: its text where it can be read, or the reason it was not searched."""
    message = email.message_from_bytes(raw, policy=email.policy.default)
    result: list[Attachment] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        disposition = part.get_content_disposition()
        ctype = part.get_content_type()
        if disposition != "attachment" and ctype in ("text/plain", "text/html"):
            continue  # the body, already searched as body text
        name = part.get_filename() or "(unnamed)"
        decoded = part.get_payload(decode=True)
        payload = decoded if isinstance(decoded, bytes) else b""
        if len(payload) > MAX_ATTACHMENT_BYTES:
            result.append(Attachment(name, "not_searched", "too_large"))
            continue
        if ctype in _DECLARED_TEXT:
            # The declared charset is honoured once here; the registry then reads UTF-8 only. An unknown or undecodable charset is unreadable.
            try:
                payload = payload.decode(part.get_content_charset() or "utf-8", errors="strict").encode("utf-8")
            except (UnicodeDecodeError, LookupError):
                result.append(Attachment(name, "not_searched", "unreadable"))
                continue
        suffix = _DECLARED_SUFFIX.get(ctype) or PurePosixPath(name).suffix.lower()
        try:
            lines, partial = _document_lines(suffix, payload)
        except MailSearchError as error:
            result.append(Attachment(name, "not_searched", error.code))
            continue
        if len(lines) > MAX_LINES_PER_ATTACHMENT:
            result.append(Attachment(name, "searched", "first_lines_only", lines[:MAX_LINES_PER_ATTACHMENT]))
        else:
            result.append(Attachment(name, "searched", partial, lines))
    return result


# ---------- encrypted index ----------


class AttachmentIndex:
    """Attachment text kept encrypted on the owner's machine, one file per message. A file opens only with its own key and its own message."""

    def __init__(self, root: Path, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) != KEY_BYTES:
            raise MailSearchError("keychain_unavailable")
        self.root = Path(root)
        self._key = key

    def _path(self, message_id: str) -> Path:
        return self.root / (hashlib.sha256(message_id.encode("utf-8")).hexdigest() + ".idx")

    def _aad(self, message_id: str) -> bytes:
        return hashlib.sha256(message_id.encode("utf-8")).digest()

    def _write(self, message_id: str, record: dict[str, Any]) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        nonce = secrets.token_bytes(NONCE_BYTES)
        sealed = AESGCM(self._key).encrypt(nonce, json.dumps(record).encode("utf-8"), self._aad(message_id))
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".idx-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(MAGIC + nonce + sealed)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._path(message_id))
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def _read(self, message_id: str) -> dict[str, Any] | None:
        path = self._path(message_id)
        if not path.is_file():
            return None
        blob = path.read_bytes()
        if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + NONCE_BYTES:
            return None
        nonce = blob[len(MAGIC) : len(MAGIC) + NONCE_BYTES]
        try:
            data = json.loads(AESGCM(self._key).decrypt(nonce, blob[len(MAGIC) + NONCE_BYTES :], self._aad(message_id)))
        except (InvalidTag, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def ensure(self, message_id: str, version: str | None, raw: bytes) -> list[dict[str, Any]]:
        """Attachment entries for a message. Re-reads the message only when its version changed. The version is the mail row's content_sha; with no
        version (the row has none) the entries are extracted for this search only and nothing is stored, so no entry is ever read as current."""
        if version is None:
            return [a.__dict__ for a in extract(raw)]
        record = self._read(message_id)
        if record is None or record.get("version") != version:
            record = {"version": version, "attachments": [a.__dict__ for a in extract(raw)]}
            self._write(message_id, record)
        return record["attachments"]

    def stored(self, message_id: str, version: str) -> list[dict[str, Any]] | None:
        """Read-only: the stored attachment entries of one message, only while its stored version is exactly `version`. Never extracts or writes."""
        record = self._read(message_id)
        if record is None or record.get("version") != version or not isinstance(record.get("attachments"), list):
            return None
        return list(record["attachments"])

    def forget(self, message_id: str) -> bool:
        """Delete the index file for one message and report whether one existed."""
        path = self._path(message_id)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True

    def clear(self) -> int:
        """Delete every index file under the root and return how many were removed."""
        removed = 0
        if self.root.is_dir():
            for path in self.root.glob("*.idx"):
                path.unlink()
                removed += 1
        return removed


# ---------- one original message ----------


def from_original(message_id: str, raw: bytes) -> dict[str, Any]:
    """The fields `run` searches, from one original message. The sender is only ever the stored From header, never text in the body. A date that
    cannot be read is left empty. `body_read` is False when the message has no plain text that can be decoded: its body is then not searched."""
    try:
        message = email.message_from_bytes(raw, policy=email.policy.default)
        sender, subject = str(message.get("From") or ""), str(message.get("Subject") or "")
        stamp = str(message.get("Date") or "")
    except Exception:  # noqa: BLE001  (hostile headers: the message is reported as unreadable)
        raise MailSearchError("bad_message") from None
    try:
        moment = email.utils.parsedate_to_datetime(stamp)
        date = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC).isoformat()
    except (ValueError, TypeError, OverflowError):
        date = ""
    try:
        part = message.get_body(preferencelist=("plain",))
        body = None if part is None or part.get_content_type() != "text/plain" else part.get_content()
    except Exception:  # noqa: BLE001  (an unknown charset or a broken part)
        body = None
    text = body.replace("\r\n", "\n") if isinstance(body, str) else ""
    return {"id": message_id, "sender": sender, "date": date, "subject": subject, "body": text, "body_read": isinstance(body, str), "raw": raw}


# ---------- search, sort, filter ----------


@dataclass(frozen=True)
class Filters:
    """Optional search filters, such as an ISO date range and a sender match."""

    since: str | None = None  # ISO date, inclusive
    until: str | None = None  # ISO date, inclusive
    sender: str | None = None  # contains, case-insensitive
    with_attachments: bool = False


def _day(stamp: str) -> str:
    return stamp[:10]


def _has_attachment(raw: bytes) -> bool:
    """True when the message has an attachment part. A body-only message is not an attachment, whatever its raw bytes are; bytes that do not parse are kept."""
    try:
        message = email.message_from_bytes(raw, policy=email.policy.default)
    except Exception:  # noqa: BLE001  (a message that cannot be parsed is not dropped by the filter)
        return True
    return any(not part.is_multipart() and (part.get_filename() or part.get_content_disposition() == "attachment") for part in message.walk())


def _passes(message: dict[str, Any], filters: Filters) -> bool:
    day = _day(str(message.get("date") or ""))
    if not day and (filters.since or filters.until):
        return False  # a message with no readable date is in no date range
    if filters.since and day < filters.since:
        return False
    if filters.until and day > filters.until:
        return False
    if filters.sender and filters.sender.lower() not in str(message.get("sender") or "").lower():
        return False
    raw = message.get("raw")
    return not (filters.with_attachments and not (raw and _has_attachment(raw)))


def _attachment_matches(parsed: Query, message: dict[str, Any], index: AttachmentIndex | None, not_searched: list[dict[str, str]]) -> list[dict[str, str]]:
    """Search the attachments of one message; parts not searched are recorded in ``not_searched``."""
    attachment_hits: list[dict[str, str]] = []
    raw = message.get("raw")
    if raw is None or index is None:
        return attachment_hits
    content_sha = message.get("content_sha")
    version = str(content_sha) if content_sha else None  # the mail row's content_sha is the entry version the reader checks
    for entry in index.ensure(str(message["id"]), version, raw):
        if entry["status"] != "searched" or entry["reason"]:
            # A part that was not searched, or only its first lines, is reported with its reason, never silently.
            not_searched.append({"message": str(message["id"]), "attachment": entry["name"], "reason": entry["reason"] or "not_searched"})
        if entry["status"] != "searched":
            continue
        for line in entry["lines"]:
            if _matches(parsed, line):
                attachment_hits.append({"attachment": entry["name"], "line": line[:400]})
    return attachment_hits


def _message_hit(parsed: Query, message: dict[str, Any], index: AttachmentIndex | None, not_searched: list[dict[str, str]]) -> dict[str, Any] | None:
    """Return the hit row for one message, or None when neither its text nor its attachments match."""
    body_text = f"{message.get('subject') or ''}\n{message.get('sender') or ''}\n{message.get('body') or ''}"
    matched_in: list[str] = []
    if _matches(parsed, body_text):
        matched_in.append("message")
    attachment_hits = _attachment_matches(parsed, message, index, not_searched)
    if attachment_hits:
        matched_in.append("attachment")
    if not matched_in:
        return None
    return {
        "id": message["id"],
        "sender": message.get("sender") or "",
        "date": message.get("date") or "",
        "subject": message.get("subject") or "",
        "matched_in": sorted(set(matched_in)),
        "attachment_hits": attachment_hits[:20],
    }


def _sort_key(sort: str) -> Callable[[dict[str, Any]], str]:
    return {"date": lambda h: h["date"], "sender": lambda h: h["sender"].lower(), "subject": lambda h: h["subject"].lower()}[sort]


def run(
    messages: Iterable[dict[str, Any]],
    query: str | Query,
    index: AttachmentIndex | None = None,
    *,
    sort: str = "date",
    descending: bool = True,
    filters: Filters = Filters(),  # noqa: B008  (a frozen value object)
) -> dict[str, Any]:
    """Search the messages. Each message: id, sender, date (ISO), subject, body, and optionally raw (bytes) for attachment search."""
    if sort not in SORTS:
        raise MailSearchError("bad_sort")
    parsed = query if isinstance(query, Query) else parse_query(query)  # an already parsed Query may hold no word (sender only)
    rows = [m for m in messages if _passes(m, filters)]
    if any(not str(m.get("id") or "").strip() for m in rows):
        raise MailSearchError("bad_message")  # every message needs an id: the attachment index is keyed by it
    hits: list[dict[str, Any]] = []
    not_searched: list[dict[str, str]] = []
    for message in rows:
        hit = _message_hit(parsed, message, index, not_searched)
        if hit is not None:
            hits.append(hit)
    key = _sort_key(sort)
    hits.sort(key=key, reverse=descending)
    return {
        "hits": hits[:MAX_HITS],
        "total": len(hits),
        "truncated": len(hits) > MAX_HITS,
        "not_searched": not_searched,
    }
