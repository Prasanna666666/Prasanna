"""Malware check for mail: every body and attachment passes here before a dashboard, chat or the owner can use it.

Two checks, both on this computer. Fixed rules refuse what runs or hides what runs: programs, scripts, macro documents, active PDF content, and the same inside
archives. ClamAV's daemon (clamd, over its local socket) then scans the bytes against its signatures. A mail is CLEAN only when both passed. When clamd cannot
answer, its virus definitions are old, or a part cannot be looked into, the mail is UNCHECKED and is held back like a BLOCKED one: nothing is used because a check did not run.
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import io
import os
import socket
import struct
import threading
import time
import zipfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from email.message import Message
from pathlib import Path

CLEAN, BLOCKED, UNCHECKED = "clean", "blocked", "unchecked"
MAX_PART_BYTES = 25 * 1024 * 1024  # Gmail's own attachment limit
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_MEMBERS = 500
MAX_DEPTH = 2
TIMEOUT_SECONDS = 30
MAX_SIGNATURE_AGE_SECONDS = 72 * 3600  # ClamAV publishes daily; older definitions are not a check
MAX_REPLY_BYTES = 4096
SOCKETS = ("/opt/homebrew/var/run/clamav/clamd.sock", "/usr/local/var/run/clamav/clamd.sock", "/var/run/clamav/clamd.ctl")

_RUNS = frozenset(
    (  # noqa: SIM905 - a word list reads better than 55 quoted strings
        "app apk bat bin cmd com command cpl dll dmg docm dotm exe hta htm html img iso jar js jse lnk mobileconfig msi msp pkg potm pptm ps1 "
        "reg scpt scr sh shtml svg terminal vb vbe vbs webloc workflow wsf xlam xlsm xltm"
    ).split()
)
_PROGRAM_STARTS = (b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"#!")
_OLD_OFFICE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ACTIVE_PDF = (b"/JavaScript", b"/JS ", b"/JS(", b"/JS<", b"/Launch", b"/EmbeddedFile")


class ScannerUnavailable(Exception):
    """clamd did not give a verdict."""


@dataclass(frozen=True)
class Part:
    name: str  # the file name, or "" for the mail's own text
    data: bytes


@dataclass(frozen=True)
class Verdict:
    state: str
    reasons: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        return self.state == CLEAN


def _socket_path() -> str | None:
    chosen = os.environ.get("ATLAS_CLAMD_SOCKET")
    return chosen if chosen else next((path for path in SOCKETS if Path(path).exists()), None)


def _ask(target: str, command: bytes, data: bytes | None = None) -> str:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as link:
            link.settimeout(TIMEOUT_SECONDS)
            link.connect(target)
            link.sendall(command)
            if data is not None:
                for start in range(0, len(data), 65536):
                    chunk = data[start : start + 65536]
                    link.sendall(struct.pack("!L", len(chunk)) + chunk)
                link.sendall(struct.pack("!L", 0))
            reply = b""
            while not reply.endswith(b"\0") and len(reply) < MAX_REPLY_BYTES and (more := link.recv(1024)):
                reply += more
    except OSError as error:
        raise ScannerUnavailable("scanner_not_answering") from error
    return reply.rstrip(b"\0\n").decode("utf-8", "replace")


def _require_fresh(version: str) -> None:
    """clamd's VERSION reply is "ClamAV 1.4.2/27500/Fri Jan  1 08:00:00 2027": the date is when its definitions were built."""
    try:
        built = datetime.strptime(" ".join(version.split("/")[2].split()), "%a %b %d %H:%M:%S %Y")  # noqa: DTZ007 - clamd reports local time
    except (IndexError, ValueError) as error:
        raise ScannerUnavailable("no_definitions") from error
    if time.time() - built.timestamp() > MAX_SIGNATURE_AGE_SECONDS:
        raise ScannerUnavailable("old_definitions")


def clamd_scan(data: bytes, path: str | None = None) -> str | None:
    """The signature name clamd found in these bytes, or None when it found nothing. Raises ScannerUnavailable for anything but a clear, current answer."""
    target = path or _socket_path()
    if target is None:
        raise ScannerUnavailable("no_scanner")
    _require_fresh(_ask(target, b"zVERSION\0"))
    text = _ask(target, b"zINSTREAM\0", data)
    if text == "stream: OK":
        return None
    if text.startswith("stream: ") and text.endswith(" FOUND"):
        return text[len("stream: ") : -len(" FOUND")]
    raise ScannerUnavailable("scanner_error")


def _pdf(data: bytes) -> tuple[list[str], list[str]]:
    if any(mark in data for mark in _ACTIVE_PDF):
        return ["active_pdf"], []
    return ([], ["locked_pdf"]) if b"/Encrypt" in data else ([], [])


def _rules(name: str, data: bytes, depth: int, budget: list[int]) -> tuple[list[str], list[str]]:  # noqa: PLR0911 - one return per file kind
    """(why it is blocked, why it could not be looked into) for one file, following archives."""
    suffix = name.rsplit(".", 1)[-1].strip(" .").casefold() if "." in name else ""
    if name and suffix in _RUNS:
        return ["runs_code"], []
    if name and data.startswith(_PROGRAM_STARTS):
        return ["program"], []
    if data.startswith(_OLD_OFFICE):
        return (["macro"], []) if "_VBA_PROJECT".encode("utf-16-le") in data else ([], [])
    if data.startswith(b"%PDF"):
        return _pdf(data)
    if data.startswith(b"PK\x03\x04"):
        return _archive(data, depth, budget)
    if name and (data.startswith((b"Rar!", b"7z\xbc\xaf", b"\x1f\x8b", b"BZh", b"\xfd7zXZ")) or suffix in {"rar", "7z", "gz", "tgz", "bz2", "xz", "tar"}):
        return [], ["archive_not_opened"]
    return [], []


def _archive(data: bytes, depth: int, budget: list[int]) -> tuple[list[str], list[str]]:
    blocked: list[str] = []
    unread: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if depth >= MAX_DEPTH or len(members) > MAX_MEMBERS:
                return [], ["archive_too_deep"]
            for member in members:
                inside = member.filename.casefold()
                if inside.rsplit("/", 1)[-1] == "vbaproject.bin" or "/activex/" in f"/{inside}" or "/embeddings/" in f"/{inside}":
                    blocked.append("macro")
                    continue
                if member.flag_bits & 1:
                    unread.append("locked_archive")
                    continue
                budget[0] -= member.file_size
                if budget[0] < 0:
                    return blocked, [*unread, "archive_too_large"]
                if member.is_dir():
                    continue
                inner_blocked, inner_unread = _rules(member.filename, archive.read(member), depth + 1, budget)
                blocked += inner_blocked
                unread += inner_unread
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError, RuntimeError):
        unread.append("damaged_archive")
    return blocked, unread


def check_mail(parts: Iterable[Part], scan: Callable[[bytes], str | None] = clamd_scan) -> Verdict:
    """One verdict for a whole mail: its text and every attachment. One bad part blocks the mail; one unchecked part holds it back."""
    blocked: list[str] = []
    unread: list[str] = []
    seen = False
    for part in parts:
        seen = True
        if len(part.data) > MAX_PART_BYTES:
            unread.append("too_large")
            continue
        found_blocked, found_unread = _rules(part.name, part.data, 0, [MAX_UNPACKED_BYTES])
        blocked += found_blocked
        unread += found_unread
        try:
            signature = scan(part.data)
        except ScannerUnavailable as error:
            unread.append(str(error))
            continue
        if signature is not None:
            blocked.append("malware:" + signature[:120])
    if blocked:
        return Verdict(BLOCKED, tuple(dict.fromkeys(blocked)))
    if unread or not seen:
        return Verdict(UNCHECKED, tuple(dict.fromkeys(unread or ["nothing_to_check"])))
    return Verdict(CLEAN)


# -- whole messages, as every mail read path has them -----------------------------------------------------------------------------------------
_SCANNER_REASONS = frozenset({"no_scanner", "scanner_not_answering", "scanner_error", "no_definitions", "old_definitions"})
_REMEMBERED, _REMEMBER_SECONDS = 512, 3600.0
_seen: dict[str, tuple[float, Verdict]] = {}
_seen_lock = threading.Lock()


class MailHeld(OSError):
    """This message did not pass the check, so nothing in it may be used. The text is a fixed code."""

    def __init__(self, verdict: Verdict) -> None:
        super().__init__("mail_blocked" if verdict.state == BLOCKED else "mail_not_checked")
        self.verdict = verdict


_OWN_FIXTURE: ContextVar[bool] = ContextVar("atlas_own_fixture", default=False)


@contextmanager
def own_fixture() -> Iterator[None]:
    """Only for the install check's made-up message, which is fixed text in Atlas itself: the fixed rules still run, the virus scanner is not needed.
    On a first install the scanner may not be up yet, and the check must judge the model, not the scanner."""
    token = _OWN_FIXTURE.set(True)
    try:
        yield
    finally:
        _OWN_FIXTURE.reset(token)


def scan_now(data: bytes) -> str | None:
    """The scanner in use, looked up at call time."""
    return None if _OWN_FIXTURE.get() else clamd_scan(data)


def check_text(text: str) -> Verdict:
    """The verdict on one message already reduced to text."""
    return check_mail([Part("", text.encode("utf-8", errors="replace"))], scan_now)


def message_parts(raw: bytes) -> list[Part]:
    """The headers, every text body (plain and HTML alike) and every file of one message, decoded."""
    message: Message = email.message_from_bytes(raw, policy=email.policy.compat32)
    parts = [Part("", raw.split(b"\r\n\r\n", 1)[0].split(b"\n\n", 1)[0])]
    for leaf in message.walk():
        if leaf.is_multipart():
            continue
        payload = leaf.get_payload(decode=True)
        if not isinstance(payload, bytes):
            continue
        name = leaf.get_filename() or ("" if leaf.get_content_maintype() == "text" else "part")
        parts.append(Part(name, payload))
    return parts


def check_raw(raw: bytes) -> Verdict:
    """The verdict on a message's bytes; a clean or blocked one is remembered for an hour, so one message is not scanned at every read."""
    key, now = hashlib.sha256(raw).hexdigest(), time.monotonic()
    with _seen_lock:
        known = _seen.get(key)
        if known is not None and known[0] > now:
            return known[1]
    try:
        verdict = check_mail(message_parts(raw), scan_now)
    except (ValueError, TypeError, LookupError, RecursionError):
        return Verdict(UNCHECKED, ("damaged_message",))
    if verdict.state != UNCHECKED:
        with _seen_lock:
            _seen[key] = (now + _REMEMBER_SECONDS, verdict)
            while len(_seen) > _REMEMBERED:
                del _seen[next(iter(_seen))]
    return verdict


def require_clean(raw: bytes) -> bytes:
    """The bytes back when the message passed; otherwise MailHeld."""
    verdict = check_raw(raw)
    if not verdict.usable:
        raise MailHeld(verdict)
    return raw


def forget_verdicts() -> None:
    """Drop what was remembered (tests, and a change of scanner)."""
    with _seen_lock:
        _seen.clear()


def scanner_running() -> bool:
    """Whether clamd answers now with current definitions."""
    try:
        scan_now(b"atlas")
    except ScannerUnavailable:
        return False
    return True


def waits_for_scanner(reasons: Iterable[str]) -> bool:
    """Whether a held message only waits for the scanner, so checking it again later can clear it."""
    found = set(reasons)
    return bool(found) and found <= _SCANNER_REASONS


def held_label(state: str, reasons: Iterable[str]) -> str:
    """The plain words shown instead of a held message."""
    return "Blocked: " + ", ".join(reason.replace("_", " ") for reason in reasons) if state == BLOCKED else "Not checked yet"
