"""The macOS-side providers a real Core needs: Keychain secrets, the Keychain rollback anchor, the folder-permission probe and the Apple Mail reader.

The Keychain commands go through an injectable runner, the permission probe and the mail reader work on ordinary folders and synthetic `.emlx` files, and the test suite
exercises all of them with those fixtures. Nothing here reads a live mailbox or a real folder permission in CI.
"""

from __future__ import annotations

import base64
import email.errors
import email.parser
import email.policy
import email.utils
import errno
import getpass
import hashlib
import json
import os
import re
import secrets
import shlex
import stat
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import threading
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any

from .access import GRANTED, MISSING, UNKNOWN, PermissionEvidence
from .attachment_review import MAX_REVIEW_MESSAGE_BYTES, AttachmentSnapshotChanged
from .designation import AnchorRecord, Intent, Pending, RecordAnchor
from .mail import _ID, MAX_BODY_CHARS, MAX_LIST_WORK, Listed, ListPage, MailError

SECURITY_TOOL = "security"
NOT_FOUND = 44  # `security` exit status for a missing item
Runner = Callable[..., "subprocess.CompletedProcess[str]"]


_PLAIN = re.compile(r"[A-Za-z0-9._-]+")
_ENCODED = "b64:"


def _encode(value: str) -> str:
    """What reaches `security -i`. Its command parser is not a shell's (a real macOS run showed single quotes and `$` in a value break it), so a value is sent as is only if it is
    made of letters, digits, `.`, `_` and `-` (the hex store keys); anything else travels as `b64:` plus base64 and is decoded on read."""
    if _PLAIN.fullmatch(value) and not value.startswith(_ENCODED):
        return value
    return _ENCODED + base64.b64encode(value.encode()).decode()


def _decode(stored: str) -> str:
    if stored.startswith(_ENCODED):
        try:
            return base64.b64decode(stored[len(_ENCODED) :], validate=True).decode()
        except (ValueError, UnicodeDecodeError):
            raise KeychainError("decode") from None
    return stored


class KeychainError(Exception):
    """The Keychain could not be read or written. Carries no secret and no output of the tool."""


class KeychainItems:
    """Generic-password items, one per name, via the `security` tool. Values travel to `security -i` on standard input, never on a command line."""

    def __init__(self, account: str | None = None, runner: Runner = subprocess.run) -> None:
        self._account, self._run = account or getpass.getuser(), runner

    def read(self, service: str) -> str | None:
        """Return the keychain password stored under the service name, or None when no entry exists."""
        done = self._run([SECURITY_TOOL, "find-generic-password", "-a", self._account, "-s", service, "-w"], capture_output=True, text=True, check=False)
        if done.returncode == NOT_FOUND:
            return None
        if done.returncode != 0:
            raise KeychainError("read")
        return _decode(str(done.stdout).strip())

    def write(self, service: str, value: str) -> None:
        """Store the value under the service name in the macOS keychain, replacing any existing entry."""
        command = f"add-generic-password -U -a {shlex.quote(self._account)} -s {shlex.quote(service)} -w {_encode(value)}\n"
        done = self._run([SECURITY_TOOL, "-i"], input=command, capture_output=True, text=True, check=False)
        if done.returncode != 0:
            raise KeychainError("write")

    def delete(self, service: str) -> None:
        """Remove the keychain entry for the service name; a missing entry is not an error."""
        done = self._run([SECURITY_TOOL, "delete-generic-password", "-a", self._account, "-s", service], capture_output=True, text=True, check=False)
        if done.returncode not in (0, NOT_FOUND):
            raise KeychainError("delete")

    def add_if_absent(self, service: str, value: str) -> None:
        """Add the item only if none exists: no `-U`, so an item already there (a competing start, an earlier run) is never replaced. A refusal because the item exists is expected and not an
        error here: the caller reads back what is really stored. (`security -i` does not reliably report a refused add in its exit status, so the read-back is the check, never the status.)"""
        command = f"add-generic-password -a {shlex.quote(self._account)} -s {shlex.quote(service)} -w {_encode(value)}\n"
        self._run([SECURITY_TOOL, "-i"], input=command, capture_output=True, text=True, check=False)

    def secret(self, name: str) -> str:
        """A 256-bit key of its own for each store (never shared), created on first use. First provisioning only ever adds: an existing key is never overwritten, so two starts that race, or a start
        after an interrupted restore, cannot orphan the data a key already protects. Whatever is stored after the add is what is used."""
        service = f"atlas-{name}"
        found = self.read(service)
        if found:
            return found
        self.add_if_absent(service, secrets.token_hex(32))
        stored = self.read(service)  # ours, or the one a competing start added first
        if not stored:
            raise KeychainError("verify")
        return stored


_CONNECTION_SCOPE_FILE = "connector-installation"
_CONNECTION_SCOPE = re.compile(rb"[a-f0-9]{32}\Z")


def _add_connection_scope(folder: int) -> None:
    candidate = ".connector-scope-" + secrets.token_hex(8)
    f = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    try:
        with os.fdopen(f, "wb") as stream:
            stream.write(secrets.token_hex(16).encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        with suppress(FileExistsError):  # another installer may already have published a complete, private scope
            os.link(candidate, _CONNECTION_SCOPE_FILE, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        os.fsync(folder)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(candidate, dir_fd=folder)


def connector_installation_scope(data_dir: Path) -> str:
    """A stable local Keychain namespace, never added to snapshots or replacement-device backups."""
    try:
        folder = os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            root = os.fstat(folder)
            if root.st_uid != os.getuid() or root.st_mode & 0o077:
                raise KeychainError("connector_scope")
            try:
                fd = os.open(_CONNECTION_SCOPE_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            except FileNotFoundError:
                _add_connection_scope(folder)
                fd = os.open(_CONNECTION_SCOPE_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            try:
                node = os.fstat(fd)
                if not stat.S_ISREG(node.st_mode) or node.st_uid != os.getuid() or node.st_mode & 0o077:
                    raise KeychainError("connector_scope")
                raw = os.read(fd, 33)
                if not _CONNECTION_SCOPE.fullmatch(raw):
                    raise KeychainError("connector_scope")
                now = os.stat(_CONNECTION_SCOPE_FILE, dir_fd=folder, follow_symlinks=False)
                current_root = data_dir.lstat()
                if (now.st_dev, now.st_ino) != (node.st_dev, node.st_ino) or (current_root.st_dev, current_root.st_ino) != (root.st_dev, root.st_ino):
                    raise KeychainError("connector_scope")
                return hashlib.sha256(raw + f":{root.st_dev}:{root.st_ino}".encode("ascii")).hexdigest()
            finally:
                os.close(fd)
        finally:
            os.close(folder)
    except OSError:
        raise KeychainError("connector_scope") from None


class KeychainSecrets:
    """Scope connector secrets to this installed data folder. Never fall back to another installation's item."""

    def __init__(self, items: KeychainItems, scope: str) -> None:
        if not re.fullmatch(r"[a-f0-9]{64}", scope):
            raise KeychainError("connector_scope")
        self._items, self._scope = items, scope

    def _service(self, name: str) -> str:
        return f"atlas-install-{self._scope}-{name}"

    def get(self, name: str) -> str | None:
        """Return the named secret from the keychain, or None when it is absent or unreadable."""
        try:
            return self._items.read(self._service(name))
        except KeychainError:
            return None

    def set(self, name: str, value: str) -> None:
        """Store the named secret in the keychain under this service's account."""
        self._items.write(self._service(name), value)

    def delete(self, name: str) -> None:
        """Remove the named secret from the keychain."""
        self._items.delete(self._service(name))


class KeychainAnchor(RecordAnchor):
    """The designation store's rollback anchor kept OUTSIDE its database, in a Keychain item. One small JSON record; the two-phase rules are `RecordAnchor`'s."""

    SERVICE = "atlas-designation-anchor"

    def __init__(self, items: KeychainItems, replacement: str | None = None) -> None:
        super().__init__()
        if replacement is not None and not re.fullmatch(r"[a-f0-9]{64}", replacement):
            raise KeychainError("anchor_scope")
        self._items = items
        self._service = self.SERVICE if replacement is None else f"{self.SERVICE}-replacement-{replacement}"

    def _load(self) -> AnchorRecord | None:
        try:
            raw = self._items.read(self._service)
        except KeychainError:
            raise OSError("anchor unavailable") from None
        if not raw:
            return None
        row = json.loads(raw)
        pending = row.get("pending")
        intent = pending.get("intent") if pending else None
        return AnchorRecord(
            row["seq"],
            row["head"],
            Pending(pending["seq"], pending["head"], Intent(intent["source_type"], intent["reason"], intent.get("request_id")) if intent else None)
            if pending
            else None,
        )

    def _save(self, record: AnchorRecord | None) -> None:
        try:
            if record is None:
                self._items.delete(self._service)
                return
            pending = record.pending
            row: dict[str, Any] = {"seq": record.seq, "head": record.head, "pending": None}
            if pending is not None:
                intent = pending.intent
                row["pending"] = {
                    "seq": pending.seq, "head": pending.head,
                    "intent": None if intent is None else {"source_type": intent.source_type, "reason": intent.reason, "request_id": intent.request_id},
                }  # fmt: skip
            self._items.write(self._service, json.dumps(row, separators=(",", ":")))
        except KeychainError:
            raise OSError("anchor unavailable") from None


class FolderPermissions:
    """The platform-permission provider, by probing: can this process actually list the folder? On macOS a folder the user has not allowed (TCC) fails with EPERM, so a listable folder is
    evidence of access and a refusal is evidence of its absence; a folder that is not there, or any other error, is no evidence at all (`unknown`). It asks the operating system fresh
    on every call and caches nothing. Verified with folders whose mode forbids listing (synthetic fixtures; the permission decision itself is the operating system's)."""

    def __init__(self, folders: dict[str, Path], clock: Callable[[], datetime] | None = None) -> None:
        self._folders = folders
        self._clock = clock or (lambda: datetime.now(UTC))

    def current(self, source_type: str) -> PermissionEvidence:
        """Return the permission evidence for a source type from its recorded folder and state."""
        path, state = self._folders.get(source_type), UNKNOWN
        if path is not None:
            try:
                with os.scandir(path):
                    state = GRANTED
            except PermissionError:
                state = MISSING
            except OSError:
                state = UNKNOWN
        return PermissionEvidence(source_type, state, self._clock())


MAX_HEADER_BYTES = 64 * 1024
MAX_MAIL_TREE_ENTRIES = MAX_LIST_WORK
MAX_EMLX_BYTES = 8 * 1024 * 1024  # a larger message is not read (it is reported as unreadable, never truncated)


Parts = tuple[str, ...]  # a file's place under the Mail root, one name per directory level (never a path that is reopened)


def _open_dir_nofollow(name: str, dir_fd: int | None = None) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)


def open_confined(root_fd: int, parts: Parts) -> int:
    """Open a regular file by walking `parts` from the pinned root descriptor, every directory and the file itself opened relative to the previous
    descriptor with O_NOFOLLOW: a symlink (or a directory replaced by one) at ANY level fails with OSError instead of leading outside the root.
    The caller reads from the returned descriptor and never reopens the name. A non-regular file (a FIFO, a device) is refused without blocking."""
    held = os.dup(root_fd)
    try:
        for name in parts[:-1]:
            nxt = _open_dir_nofollow(name, held)
            os.close(held)
            held = nxt
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=held)
    finally:
        os.close(held)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError("not a regular file")
    return fd


def _file_revision(entry: os.stat_result) -> str:
    """Opaque change marker for one listed inode, including edits that preserve size and mtime."""
    return ":".join(str(value) for value in (entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns))


MAX_COUNT_DIGITS = 10  # the byte-count line is ASCII decimal digits only, and short


class _Region:
    """Sequential, bounded reader over an open descriptor. It reads EXACTLY what it is asked for: `line()` takes one byte per `os.read` and stops at the newline, so a read can never run on past a
    MIME delimiter or past the blank line that ends a header block into a part nobody asked for (a buffered reader's read-ahead would). It never reads past the declared message length."""

    def __init__(self, fd: int, left: int) -> None:
        self.fd, self.left = fd, left

    def line(self, limit: int = MAX_EMLX_BYTES) -> bytes | None:
        """One line including its newline (or what is left of the message if it ends without one); None at the end of the message."""
        out = bytearray()
        while self.left > 0 and len(out) < limit:
            byte = os.read(self.fd, 1)
            if not byte:
                self.left = 0
                break
            self.left -= 1
            out += byte
            if byte == b"\n":
                break
        return bytes(out) if out else None

    def rest(self) -> bytes:
        """Everything that remains of the message. Only used where all of it is permitted text (a single-part text message)."""
        out = bytearray()
        while self.left > 0:
            chunk = os.read(self.fd, min(65536, self.left))
            if not chunk:
                break
            self.left -= len(chunk)
            out += chunk
        return bytes(out)


def _count_line(fd: int) -> int | None:
    """The byte-count line, read exactly (ASCII digits, at most MAX_COUNT_DIGITS, at most MAX_EMLX_BYTES) and checked against the file's real size; None if malformed or truncated."""
    digits = bytearray()
    while len(digits) <= MAX_COUNT_DIGITS:
        byte = os.read(fd, 1)
        if byte == b"\n":
            break
        if not byte:
            return None
        digits += byte
    else:
        return None
    text = bytes(digits).strip()
    if not text or not text.isascii() or not text.isdigit() or len(text) > MAX_COUNT_DIGITS:
        return None
    declared = int(text)
    return declared if declared <= MAX_EMLX_BYTES and os.fstat(fd).st_size >= len(digits) + 1 + declared else None


def _open_message(fd: int) -> tuple[_Region, Message] | None:
    """The count line and the top-level headers, nothing past the blank line that ends them."""
    declared = _count_line(fd)
    if declared is None:
        return None
    region = _Region(fd, declared)
    header = _header_block(region)
    return None if header is None else (region, header)


def _header_block(region: _Region) -> Message | None:
    """One MIME header block, read line by line up to and including its blank line (at most MAX_HEADER_BYTES); the region is left exactly at the start of the part's body."""
    raw = bytearray()
    while True:
        line = region.line(MAX_HEADER_BYTES)
        if line is None or len(raw) + len(line) > MAX_HEADER_BYTES:
            return None
        if line in (b"\n", b"\r\n"):
            return email.parser.BytesHeaderParser(policy=email.policy.default).parsebytes(bytes(raw) + b"\n")
        raw += line


def _delimiter(boundaries: list[bytes]) -> re.Pattern[bytes]:
    return re.compile(rb"--(" + b"|".join(re.escape(b) for b in boundaries) + rb")(--)?[ \t]*\r?\n?$")


def _scan_to_delimiter(region: _Region, boundaries: list[bytes], collect: bool) -> tuple[bytes, bytes | None, bool] | None:
    """Read line by line to the next MIME delimiter line of any open boundary and consume that line exactly, nothing more. Returns (the lines before it if `collect`, the boundary, whether it was the
    closing delimiter), or None at the end of the message. Only text parts are ever scanned this way: a part that is not text stops the read before its payload (see `_text_body`)."""
    pattern, out = _delimiter(boundaries), bytearray()
    while (line := region.line()) is not None:
        found = pattern.match(line)
        if found:
            body = bytes(out)
            for ending in (b"\r\n", b"\n"):  # the line ending before a delimiter belongs to the delimiter
                if body.endswith(ending):
                    body = body[: -len(ending)]
                    break
            return body, found.group(1), found.group(2) is not None
        if collect:
            out += line
    return None


def _is_attachment_like(part: Message) -> bool:
    """Anything that is not plain readable text, or is marked as an attachment, is a payload this reader must not read."""
    return part.get_content_disposition() == "attachment" or part.get_content_maintype() != "text"


def _text_body(header: Message, region: _Region, boundaries: list[bytes]) -> str | None:  # noqa: PLR0911 - one early exit per reason the message is unreadable; each stops the walk before reading further
    """The first text/plain part, found by walking the structure in order. Reading stops exactly after the delimiter line that ends it, so nothing of a later part is read. If a payload that is not
    text (an attachment, an image, any binary part) comes before it, the walk stops at that part's headers and the message is unreadable (None): its bytes are never read to look for the text."""
    stack = list(boundaries)

    def decode(part: Message, raw: bytes) -> str:
        rebuilt = email.parser.BytesParser(policy=email.policy.default).parsebytes(
            part.as_bytes(policy=email.policy.default).split(b"\n\n", 1)[0] + b"\n\n" + raw
        )
        return str(rebuilt.get_content())

    if not stack:  # a single-part message: all that remains is that part
        if header.get_content_type() != "text/plain" or _is_attachment_like(header):
            return ""
        return decode(header, region.rest())
    found = _scan_to_delimiter(region, stack, collect=False)  # the preamble
    while found is not None:
        _, boundary, closing = found
        if boundary != stack[-1]:
            return None  # delimiters nest last-in first-out: one that belongs to an enclosing multipart while an inner one is open is malformed, and not a byte more is read
        if closing:
            if len(stack) == 1:
                return ""  # the outermost multipart has closed: whatever follows (an epilogue, a sibling) is never read
            stack.pop()  # an inner multipart ended; keep looking in the outer one
            found = _scan_to_delimiter(region, stack, collect=False)
            continue
        part = _header_block(region)
        if part is None:
            return None
        inner = part.get_boundary()
        if part.get_content_maintype() == "multipart" and inner:
            stack.append(inner.encode())
            found = _scan_to_delimiter(region, stack, collect=False)
            continue
        if _is_attachment_like(part):
            return None  # a non-text payload before the text: never read it to find the text
        if part.get_content_type() == "text/plain":
            scanned = _scan_to_delimiter(region, stack, collect=True)
            return decode(part, scanned[0] if scanned is not None else b"")
        found = _scan_to_delimiter(region, stack, collect=False)  # other TEXT (HTML) before the plain text: body content, read through to its delimiter
    return ""


class EmlxMailbox:
    """The Apple Mail reader (the `Mailbox` the mail index takes): a folder of `.emlx` files, read-only, symlinks never followed at any level.

    Every operation pins the Mail root with a directory descriptor and reaches a message only by walking its directories and opening the file relative to that
    descriptor with O_NOFOLLOW at every step (`open_confined`); the message's identity and its body are read from the very descriptor that was opened (a read re-derives the identity from the bytes it
    just read and refuses the message if it no longer equals the identity it was listed under, so a regular file swapped for another message cannot deliver that message's body
    under the old identity), and a name is never validated and then reopened. A file or a parent directory swapped for a symlink between discovery and open therefore fails closed (the item is skipped or
    reads as missing); nothing outside the root is ever read, identified or indexed. (The designated root's own ancestors are the owner's designation, not walked here.)

    It returns ONLY the five stored fields (identity, sender, date, subject, plain-text body). Attachments are never decoded or opened: only text/plain parts of the message are read.
    Listing is newest-first by file modification time and paged; the order is a hope, never relied on by the Core. The format is handled from its documentation: a byte count line,
    that many bytes of RFC 822 message, then a property list that is ignored. The tests use synthetic `.emlx` files."""

    _before_open: Callable[[str, Parts], None] | None = None  # test seam: called just before each confined open (a race is staged here); None in production

    def __init__(self, root: Path) -> None:
        self._root = root
        self._cache: list[tuple[str, str, float, Parts]] = []
        self._by_id: dict[str, Parts] = {}
        self._attachment_ambiguous: set[str] = set()
        self._generation = 0
        self._listing_limited = False
        self._lock = threading.Lock()

    def _pin_root(self) -> int:
        return _open_dir_nofollow(os.fspath(self._root))

    def _candidates(self, root_fd: int, checkpoint: Callable[[], None]) -> tuple[list[Parts], bool]:
        """Walk only pinned directories, with an explicit work bound and no stack of open directory descriptors."""
        found: list[Parts] = []
        pending: list[Parts] = [()]
        visited = 0
        incomplete = False
        while pending:
            checkpoint()
            parts = pending.pop()
            try:
                fd = self._open_dir(root_fd, parts)
            except OSError as error:
                if parts and error.errno in {errno.ENOENT, errno.ENOTDIR, errno.ELOOP}:
                    incomplete = True
                    continue
                raise MailError("source_unavailable") from None
            try:
                with os.scandir(fd) as entries:
                    for entry in entries:
                        checkpoint()
                        if visited >= MAX_MAIL_TREE_ENTRIES:
                            return found, True
                        visited += 1
                        name = entry.name
                        if entry.is_dir(follow_symlinks=False):
                            pending.append((*parts, name))
                        elif name.endswith(".emlx") and entry.is_file(follow_symlinks=False):
                            found.append((*parts, name))
            except OSError:
                raise MailError("source_unavailable") from None
            finally:
                os.close(fd)
        return found, incomplete

    def _open_dir(self, root_fd: int, parts: Parts) -> int:
        held = os.dup(root_fd)
        try:
            for name in parts:
                nxt = _open_dir_nofollow(name, held)
                os.close(held)
                held = nxt
        except OSError:
            os.close(held)
            raise
        return held

    def _open(self, root_fd: int, parts: Parts) -> int:
        hook = self._before_open
        if hook is not None:
            hook("open", parts)
        return open_confined(root_fd, parts)

    def _scan(self, checkpoint: Callable[[], None] = lambda: None) -> None:
        checkpoint()
        found: dict[str, tuple[float, str, Parts, str]] = {}
        disputed: set[str] = set()
        duplicates: set[str] = set()
        try:
            root_fd = self._pin_root()
        except OSError:
            raise MailError("source_unavailable") from None  # not evidence that the actual mailbox is empty
        try:
            candidates, limited = self._candidates(root_fd, checkpoint)
            for parts in candidates:
                checkpoint()
                try:
                    fd = self._open(root_fd, parts)
                except OSError as error:
                    if error.errno in {errno.ENOENT, errno.ENOTDIR, errno.ELOOP}:
                        limited = True
                        continue
                    raise MailError("source_unavailable") from None
                with os.fdopen(fd, "rb", buffering=0) as handle:
                    checkpoint()
                    st = os.fstat(handle.fileno())
                    opened = _open_message(handle.fileno())  # the count line and headers only
                    header = opened[1] if opened else None
                    identity = self._identity(header, parts)
                    signature = self._visible_headers(header)
                if identity in disputed:
                    continue
                known = found.get(identity)
                if known is not None:
                    duplicates.add(identity)  # matching body headers do not establish matching attachments
                if known is not None and known[3] != signature:
                    disputed.add(identity)
                    found.pop(identity, None)
                    limited = True  # contradictory headers do not establish which copy is the real message
                    continue
                if known is None or (st.st_mtime, parts) > (known[0], known[2]):
                    found[identity] = (st.st_mtime, _file_revision(st), parts, signature)
            self._check_current_root(root_fd)
        finally:
            os.close(root_fd)
        ordered = sorted(found.items(), key=lambda kv: (-kv[1][0], kv[0]))
        checkpoint()
        with self._lock:
            self._cache = [(identity, version, mtime, parts) for identity, (mtime, version, parts, _) in ordered]
            self._by_id = {identity: parts for identity, _, _, parts in self._cache}
            self._attachment_ambiguous = duplicates
            self._generation += 1
            self._listing_limited = limited

    def _check_current_root(self, pinned: int) -> None:
        """A replaced root cannot publish its old or an empty snapshot."""
        try:
            new_fd = self._pin_root()
            try:
                current, scanned = os.fstat(new_fd), os.fstat(pinned)
            finally:
                os.close(new_fd)
        except OSError:
            raise MailError("source_unavailable") from None
        if (current.st_dev, current.st_ino) != (scanned.st_dev, scanned.st_ino):
            raise MailError("source_unavailable")

    @staticmethod
    def _visible_headers(header: Message | None) -> str:
        # Headers only. No ordinary scan ever reads attachment or message body bytes to deduplicate.
        fields = sorted(
            (key.lower(), " ".join(value.split()))
            for key, value in (() if header is None else header.raw_items())
            if key.lower() in {"from", "date", "subject"}
        )
        return hashlib.sha256(json.dumps(fields, ensure_ascii=True).encode("ascii")).hexdigest()

    @staticmethod
    def _identity(header: Message | None, parts: Parts) -> str:
        """An exact safe Message-ID, its opaque hash, or a confined file identity if the header is ambiguous or absent."""
        candidates = [value.strip() for key, value in header.raw_items() if key.lower() == "message-id"] if header is not None else []
        raw = candidates[0] if len(candidates) == 1 else ""
        if raw:
            if _ID.fullmatch(raw) and not raw.startswith("emlx."):
                return raw
            wire = json.dumps(raw, ensure_ascii=True).encode("ascii")
            return "emlx.mid." + hashlib.sha256(wire).hexdigest()[:32]
        return "emlx." + hashlib.sha256(os.sep.join(parts).encode()).hexdigest()[:24]

    def list_page(self, cursor: str | None, limit: int) -> ListPage:
        """Return one page of message listings, starting after the given cursor."""
        return self.list_page_guarded(cursor, limit, lambda: None)

    def list_page_guarded(self, cursor: str | None, limit: int, checkpoint: Callable[[], None]) -> ListPage:
        """Return one page of listings, calling the checkpoint during the scan so it can stop early."""
        if cursor is None:
            self._scan(checkpoint)
        checkpoint()
        with self._lock:
            generation = self._generation
            if cursor is None or cursor == "0":
                start = 0  # a fresh scan or the start of the already pinned snapshot
            else:
                matched = re.fullmatch(r"([0-9]{1,20}):([0-9]{1,12})", cursor)
                if matched is None or int(matched[1]) != generation:
                    raise MailError("source_unavailable")  # never combine pages from separate snapshots
                start = int(matched[2])
            window = self._cache[start : start + limit]
            total = len(self._cache)
            limited = self._listing_limited
        items = [Listed(identity, version, datetime.fromtimestamp(mtime, UTC).isoformat()) for identity, version, mtime, _ in window]
        end = start + limit
        return ListPage(items, f"{generation}:{end}" if end < total else None, limited)

    def read(self, message_id: str) -> dict[str, Any] | None:
        """Return the stored message with this id, or None when it is unknown."""
        return self.read_guarded(message_id, lambda: None)

    def read_guarded(self, message_id: str, checkpoint: Callable[[], None]) -> dict[str, Any] | None:
        """Return the stored message with this id, calling the checkpoint first and reading under the lock."""
        checkpoint()
        with self._lock:
            parts = self._by_id.get(message_id)
        if parts is None:
            self._scan(checkpoint)
            with self._lock:
                parts = self._by_id.get(message_id)
        checkpoint()
        message = None if parts is None else self._parse(message_id, parts)
        checkpoint()
        return message

    def attachment_snapshot(self, message_id: str, listed_version: str, *, checkpoint: Callable[[], None]) -> bytes:
        """Quarantine-only reader. Never called by ordinary Mail; both grants must be checked by the caller."""
        checkpoint()
        with self._lock:
            parts = None if message_id in self._attachment_ambiguous else self._by_id.get(message_id)
            generation = self._generation
        if parts is None:
            raise OSError("attachment message was not selected from this snapshot")
        root = self._pin_root()
        try:
            with os.fdopen(self._open(root, parts), "rb", buffering=0) as handle:
                checkpoint()
                payload = self._attachment_snapshot_fd(handle.fileno(), parts, message_id, listed_version, checkpoint)
                self._require_listed_attachment_path(root, parts, listed_version)
            checkpoint()
            with self._lock:
                if generation != self._generation:
                    raise AttachmentSnapshotChanged("attachment mailbox snapshot changed")
            return payload
        finally:
            os.close(root)

    def _require_listed_attachment_path(self, root: int, parts: Parts, version: str) -> None:
        # Re-open only for identity verification, never for a second read or a fallback.
        try:
            self._check_current_root(root)
        except MailError:
            raise AttachmentSnapshotChanged("attachment mailbox changed") from None
        try:
            pinned = open_confined(root, parts)
        except OSError:
            raise AttachmentSnapshotChanged("attachment message changed during review") from None
        try:
            if _file_revision(os.fstat(pinned)) != version:
                raise AttachmentSnapshotChanged("attachment message changed during review")
        finally:
            os.close(pinned)

    def _attachment_snapshot_fd(self, fd: int, parts: Parts, message_id: str, listed_version: str, checkpoint: Callable[[], None]) -> bytes:
        before = os.fstat(fd)
        size = _count_line(fd)
        if _file_revision(before) != listed_version:
            raise AttachmentSnapshotChanged("attachment message snapshot unavailable")
        if size is None or not 0 < size <= MAX_REVIEW_MESSAGE_BYTES:
            raise OSError("attachment message snapshot unavailable")
        start = os.lseek(fd, 0, os.SEEK_CUR)
        header = _header_block(_Region(fd, size))
        if header is None or self._identity(header, parts) != message_id:
            raise AttachmentSnapshotChanged("attachment message identity changed")
        os.lseek(fd, start, os.SEEK_SET)
        payload = bytearray()
        while len(payload) < size:
            checkpoint()
            chunk = os.read(fd, min(65536, size - len(payload)))
            if not chunk:
                raise OSError("incomplete attachment message")
            payload.extend(chunk)
        checkpoint()
        if _file_revision(os.fstat(fd)) != listed_version:
            raise AttachmentSnapshotChanged("attachment message changed during review")
        return bytes(payload)

    def _parse(self, message_id: str, parts: Parts) -> dict[str, Any] | None:
        try:
            root_fd = self._pin_root()
        except OSError:
            return None
        try:
            fd = self._open(root_fd, parts)
            with os.fdopen(fd, "rb", buffering=0) as handle:
                opened = _open_message(handle.fileno())
                if opened is None or self._identity(opened[1], parts) != message_id:
                    return None  # malformed or truncated, or the file now holds a different message than the one listed (replaced since): never returned under the old identity
                region, header = opened
                boundary = header.get_boundary() if header.get_content_maintype() == "multipart" else None
                try:
                    body = _text_body(header, region, [boundary.encode()] if boundary else [])
                    stamp = email.utils.parsedate_to_datetime(str(header.get("Date")))
                except (LookupError, ValueError, TypeError, UnicodeError, email.errors.MessageError):
                    return None
        except OSError:
            return None
        finally:
            os.close(root_fd)
        if body is None:
            return None
        return {
            "message_id": message_id,
            "sender": str(header.get("From", "")).strip(),
            "date": (stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)).isoformat(),
            "subject": str(header.get("Subject", "")).strip(),
            "body": body[: MAX_BODY_CHARS + 1],
        }
