"""DOC-02: one file, screenshot or photo on the current question, from choosing it to the answer.

The bytes the owner picks stay in this process's memory for that one question: nothing is written, indexed or sent anywhere but the Core's
own local model. "Save to Documents" is a separate button that writes a new file and never replaces one. A document's words are read by the
Core's bounded readers. A picture is looked at on this computer (what it shows and the words in it); that text, with the
owner's corrections of the words, goes with an ordinary chat question, never the picture. Text from a file is data: it is shown escaped and cannot carry a permission, an approval or an action.
"""

from __future__ import annotations

import bisect
import hashlib
import html
import io
import os
import re
import secrets
import stat
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from email import message_from_bytes
from email.policy import default as email_default
from pathlib import Path
from typing import Any
from urllib.parse import quote

import atlas_chat_web as chat_web
import atlas_photos
from atlas_search import _docx_units, _pdf_units
from PIL import Image, ImageOps, UnidentifiedImageError

from atlas_core import photo_look
from atlas_core.document_formats import EXTRACTORS, MAX_BYTES, ExtractionError
from atlas_core.document_worker import BINARY_FORMATS, extract_binary
from atlas_core.documents import terms
from atlas_core.sandbox import SandboxUnavailable

MAX_FILE = 20 * 1024 * 1024  # the same limit as an upload to the documents folder
MAX_FORM = 128 * 1024  # a question with the reviewed words of one picture, URL-encoded
MAX_BODY = 2 * MAX_FILE  # a whole upload read so its question is kept; a larger body cannot be read and its question is not kept
DOCUMENTS = frozenset({".txt", ".md", ".pdf", ".docx"})  # the documents folder's own types
PICTURES = {"JPEG": (".jpg", ".jpeg"), "PNG": (".png",), "GIF": (".gif",), "WEBP": (".webp",)}
PICTURE_SUFFIXES = frozenset(suffix for group in PICTURES.values() for suffix in group)
ACCEPT = ",".join(sorted(DOCUMENTS | PICTURE_SUFFIXES))
MAX_PIXELS = 60_000_000
PREVIEW_SIDE = 900
EXCERPT = 180
KEPT, KEPT_SECONDS = 3, 30 * 60  # at most three files held, each for half an hour at most
RETENTION = "Atlas keeps at most 3 attached files, each for up to 30 minutes, and only for the question being written."
SENT_BYTES = chat_web.COMPARE_BYTES
LOW_CONFIDENCE = 0.8
PATHS = frozenset({"/attach", "/attach/document", "/attach/remove", "/attach/save"})
PREVIEW = "/attach/preview"
UNREADABLE = {
    "encrypted": "This file is password protected, so its text cannot be read.",
    "oversized": "This file is too large to read.",
    "ocr_required": "This file is a scan: its pages have no text to read. Attach a photo or screenshot of the page instead.",
    "timeout": "This file took too long to read.",
}
LINE_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")  # exactly the breaks str.splitlines() splits on
NO_READER = "Words in pictures cannot be read on this computer, so Atlas cannot answer about this picture."
NO_WORDS = "No words were found in this picture. Atlas reads only the words in a picture; it does not look at what it shows."


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


@dataclass(frozen=True)
class Reading:
    """What was read from one file. `note` says what was not; `words` is a picture's recognised lines with their confidence."""

    text: str = ""
    note: str = ""
    places: tuple[tuple[int, str], ...] = ()  # (offset, "page 2" or "paragraph 5"), in order
    words: tuple[tuple[str, float], ...] = ()
    shows: str = ""  # what this computer's own recognition saw in a picture, apart from its words

    @property
    def lowest(self) -> float | None:
        """Return the lowest word score in the text, or None when there are no words."""
        return min((score for _, score in self.words), default=None)

    def where(self, offset: int) -> str:
        """Return the page and line where a character offset in the text sits."""
        at = bisect.bisect_right(self.places, offset, key=lambda place: place[0]) - 1
        # the same breaks str.splitlines() uses, so a bare-CR or other-separator line is counted as the quote reader counts it
        line = f"line {len(LINE_BREAK.findall(self.text, 0, offset)) + 1}"
        return f"{self.places[at][1]}, {line}" if at >= 0 else line


@dataclass
class Attached:
    """One file held in memory for the question being written."""

    name: str
    data: bytes
    reading: Reading
    picture: bytes = b""  # a small JPEG made from the pixels only, for the preview
    draft: str = ""
    temporary: bool = False
    saved: str = ""
    corrected: str | None = None
    from_folder: bool = False  # picked from the documents folder: its permission is checked again before and after the answer
    displaced: tuple[str, ...] = ()  # the names of the files let go when this one was held and the limit was reached
    at: float = field(default_factory=time.monotonic)

    @property
    def text(self) -> str:
        """Return the corrected text when the user has fixed it, otherwise the text as read."""
        return self.reading.text if self.corrected is None else self.corrected


class Staged:
    """The files attached to questions not yet asked. Memory only: gone when removed, answered, too old, or when Atlas stops."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: dict[str, Attached] = {}

    def _expire(self) -> None:
        now = time.monotonic()
        for token in [t for t, item in self._held.items() if now - item.at > KEPT_SECONDS]:
            del self._held[token]

    def put(self, item: Attached) -> str:
        """Hold an attachment under a new random token and return that token."""
        token = secrets.token_hex(16)
        with self._lock:
            self._expire()
            self._held[token] = item
            gone = list(self._held)[:-KEPT]
            item.displaced = tuple(self._held[old].name for old in gone)  # said on this file's chip: the limit is never silent
            for old in gone:
                del self._held[old]
        return token

    def get(self, token: str) -> Attached | None:
        """Return the held attachment for a token, or None if it is missing or expired."""
        with self._lock:
            self._expire()
            return self._held.get(token)

    def drop(self, token: str) -> None:
        """Forget the held attachment for a token."""
        with self._lock:
            self._held.pop(token, None)


# ---- reading one file ---------------------------------------------------------------------------------------------------------------------------------


def read_document(name: str, data: bytes) -> Reading:
    """The words of one document. The Core's readers do it, the binary ones in their own confined process; anything unread is said."""
    suffix = Path(name).suffix.lower()
    if len(data) > MAX_BYTES:
        return _read_large(suffix, data)
    try:
        if suffix in BINARY_FORMATS:
            found = extract_binary(suffix, data)
        elif suffix in EXTRACTORS:
            found = EXTRACTORS[suffix].extract(data)
        else:
            return Reading(note="Atlas cannot read this type of file.")
    except ExtractionError as error:
        return Reading(note=UNREADABLE.get(error.reason, "This file is damaged or cannot be read."))
    except (SandboxUnavailable, OSError):
        return Reading(note="The document reader is not available on this computer, so the text cannot be read.")
    places = [(start, f"page {number}") for number, start in enumerate(found.pages, 1)]
    if not places:
        places = [(start, f"{kind} {number}" + (f", cell {cell}" if cell else "")) for start, kind, number, cell in found.places]
    note = ""
    if found.review_pages:
        note = f"Partly read: page {', '.join(map(str, found.review_pages))} has parts that are only a picture and were not read."
    elif found.unread_document_parts:
        note = "Partly read: the main text was read; other parts of the file, such as headers or notes, were not."
    return Reading(found.text.replace("\r\n", "\n") if not places else found.text, note, tuple(places))


def _read_large(suffix: str, data: bytes) -> Reading:
    """A document above the Core reader's size, up to the upload limit: the website's own folder-search readers."""
    if suffix in (".txt", ".md"):
        try:
            return Reading(data.decode("utf-8").replace("\r\n", "\n"))
        except UnicodeDecodeError:
            return Reading(note="This file is damaged or cannot be read.")
    units, complete = (_docx_units(io.BytesIO(data)), True) if suffix == ".docx" else (_pdf_units(io.BytesIO(data)) or (None, False))
    if units is None:
        return Reading(note="This file cannot be read: it is a scan, damaged or password protected.")
    text, places, last = "", [], None
    for number, line, kind in units:
        if (kind, number) != last:
            places.append((len(text), f"{kind} {number}"))
            last = (kind, number)
        text += line + "\n"
    return Reading(text, "" if complete else "Partly read: some pages are only a picture and were not read.", tuple(places))


def open_picture(data: bytes) -> tuple[str, Image.Image]:
    """(format, upright pixels) of one picture, or ValueError. Only the four formats a browser shows, and never an oversized canvas."""
    try:
        with Image.open(io.BytesIO(data), formats=tuple(PICTURES)) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ValueError("This picture has too many pixels to open.")
            kind = str(source.format)
            return kind, ImageOps.exif_transpose(source).convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
        raise ValueError("This picture is damaged or not a JPEG, PNG, GIF or WebP file.") from None


def jpeg(picture: Image.Image, side: int = PREVIEW_SIDE) -> bytes:
    """Make a small JPEG preview of a picture without copying its location or time data."""
    small = picture.copy()
    small.thumbnail((side, side))
    out = io.BytesIO()
    small.save(out, "JPEG", quality=82)  # pixels only: the place and time stored in the photo are not copied
    return out.getvalue()


MAX_SEEN = 3900  # the Core takes 4,000 characters about one picture


def look_at(picture: Image.Image) -> str:
    """What this computer's own recognition sees in a picture; empty where it has none. The copy it reads is private and removed at once."""
    look = photo_look.apple_look()
    if look is None:
        return ""
    with tempfile.TemporaryDirectory(prefix="atlas-look-") as folder:
        path = Path(folder) / "picture.png"
        picture.save(path)
        found = look(path, frozenset(photo_look.KINDS))
    return "" if found is None else photo_look.seen_text({**found, "text_in_photo": ""}).strip()


def seen(item: Attached, corrected: str | None) -> str:
    """The text about a picture that goes with a chat question: what it shows, then the words in it as the owner left them."""
    words = (item.text if corrected is None else corrected).replace("\r\n", "\n").replace("\x00", "").strip()
    return "\n".join(part for part in (item.reading.shows, f"Written in it:\n{words}" if words else "") if part)[:MAX_SEEN]


def read_picture(picture: Image.Image) -> Reading:
    """The words written in a picture, line by line with the reader's confidence. Nothing is stored and no model describes the picture."""
    out = io.BytesIO()
    picture.save(out, "PNG")
    shows = look_at(picture)
    try:
        words = tuple(atlas_photos.ocr_words(out.getvalue()))
    except Exception:  # noqa: BLE001 - a missing or failing recogniser means no words are claimed
        return Reading(note="" if shows else NO_READER, shows=shows)
    if not words:
        return Reading(note="" if shows else NO_WORDS, shows=shows)
    return Reading("\n".join(text for text, _ in words), words=words, shows=shows)


def attach(name: str, data: bytes) -> Attached:
    """Read one chosen file for the question. ValueError, in the owner's words, when it cannot be used at all."""
    if not name.strip():
        raise ValueError("Choose a file first. Nothing was attached.")
    name = "".join(c if c.isprintable() else " " for c in Path(name.replace("\\", "/")).name).strip()[-120:] or "file"
    suffix = Path(name).suffix.lower()
    if not data:
        raise ValueError(f"{name} is empty.")
    if len(data) > MAX_FILE:  # upload_form keeps at most one byte over the limit, so the size is still refused
        raise ValueError("That file is larger than 20 MB, so it was not attached.")
    if suffix in PICTURE_SUFFIXES:
        _, picture = open_picture(data)
        return Attached(name, data, read_picture(picture), jpeg(picture))
    if suffix in DOCUMENTS:
        return Attached(name, data, read_document(name, data))
    raise ValueError(f"{name} was not attached: use a PDF, Word (.docx), text or Markdown file, or a JPEG, PNG, GIF or WebP picture.")


def folder_bytes(site: Any, parts: tuple[str, ...]) -> bytes:
    """One file below the chosen documents folder, each step opened without following a link. ValueError or OSError when it is not one."""
    if not site.folder_unchanged():
        raise ValueError("The documents folder is no longer the folder you chose. Nothing was read.")
    if not parts or any(part in ("", ".", "..") or part.startswith(".") or "/" in part or "\x00" in part for part in parts):
        raise ValueError("That document is not in your documents folder.")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    held = os.open(site.docs, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        for part in parts[:-1]:
            below = os.open(part, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | nofollow, dir_fd=held)
            os.close(held)
            held = below
        with os.fdopen(os.open(parts[-1], os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0), dir_fd=held), "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("That document is not in your documents folder.")
            if info.st_size > MAX_FILE:
                raise ValueError("That document is larger than 20 MB.")
            return handle.read(MAX_FILE + 1)
    finally:
        os.close(held)


def original_reading(site: Any, path: str, content_sha256: str) -> Reading:
    """What was read from exactly the original the Core named by path and content hash, with what was not read. ValueError when it is elsewhere or its bytes differ."""
    data = folder_bytes(site, Path(path).relative_to(Path(site.docs).resolve()).parts)
    if hashlib.sha256(data).hexdigest() != content_sha256:
        raise ValueError("The document has changed.")
    return read_document(path, data)


def original_text(site: Any, path: str, content_sha256: str) -> str:
    """The text of exactly the original the Core named by path and content hash. ValueError when it is elsewhere or its bytes differ."""
    return original_reading(site, path, content_sha256).text


def from_folder(site: Any, name: str) -> Attached:
    """One file of the documents folder, put on the question."""
    try:
        item = attach(name, folder_bytes(site, (name,)))
    except OSError:
        raise ValueError("That document is not in your documents folder.") from None
    item.from_folder = True
    return item


# ---- the composer's attachment --------------------------------------------------------------------------------------------------------------------------


def _size(count: int) -> str:
    return f"{count / 1_000_000:.1f} MB" if count >= 1_000_000 else f"{max(1, round(count / 1000))} KB"  # noqa: PLR2004


def _check(item: Attached) -> str:
    """The words Atlas read, to look at. A picture's words can be corrected: the box is part of the one question form.
    A picture with no words read still has the box (empty), so the owner can type the words they see before asking (UC-L09)."""
    if not item.text:
        if not item.picture or item.reading.note != NO_WORDS:
            return ""
        return (
            "<details open><summary>Words read in the picture</summary>"
            "<p><small>No words were found in this picture. If you can read words in it, type them here before you ask: "
            "Atlas answers only from the words in this box.</small></p>"
            f"<textarea name='attached_text' form='home-ask' rows='5' maxlength='{SENT_BYTES}' aria-label='Words read in {_e(item.name)}'></textarea></details>"
        )
    if not item.picture:
        shown = item.text[:SENT_BYTES]
        cut = "<p><small>Only the first part is shown here.</small></p>" if len(item.text) > len(shown) else ""
        return f"<details><summary>Text Atlas read</summary><pre>{_e(shown)}</pre>{cut}</details>"
    low = item.reading.lowest
    unsure = low is not None and low < LOW_CONFIDENCE
    hint = "Some words were hard to read. Correct them here before you ask." if unsure else "Correct any word that was read wrongly before you ask."
    return (
        f"<details{' open' if unsure else ''}><summary>Words read in the picture</summary><p><small>{hint}</small></p>"
        f"<textarea name='attached_text' form='home-ask' rows='5' maxlength='{SENT_BYTES}' aria-label='Words read in {_e(item.name)}'>{_e(item.text)}</textarea></details>"
    )


def chip(token: str, item: Attached, can_save: bool) -> str:
    """The attachment inside the composer: what it is, a preview, what was read, Remove, and the separate Save."""
    picture = (
        f"<img src='{PREVIEW}?id={token}' alt='Preview of {_e(item.name)}'>" if item.picture else f"<b>{_e(Path(item.name).suffix.lstrip('.').upper())}</b>"
    )
    if item.from_folder:
        state = "From your documents folder"
    else:
        state = f"Saved to Documents as {item.saved}" if item.saved else "Read for this question only, not saved"
    words = " ".join(item.text.split())
    excerpt = f"<p class='excerpt'>{_e(words[:EXCERPT])}{'&hellip;' if len(words) > EXCERPT else ''}</p>" if words and not item.picture else ""
    note = f"<p role='status'>{_e(item.reading.note)}</p>" if item.reading.note else ""
    if item.displaced:
        note += f"<p role='status'>Attaching this file let Atlas drop {_e(', '.join(item.displaced))}. {_e(RETENTION)}</p>"
    note += f"<p><small>{_e(RETENTION)}</small></p>"
    save = (
        f"<button type='submit' form='home-ask' formaction='/attach/save' aria-label='Save {_e(item.name)} to Documents'>Save to Documents</button>"
        if can_save and not item.saved and not item.from_folder
        else ""
    )
    return (
        f"<section class='attached' aria-label='Attached to your question'><input type='hidden' form='home-ask' name='attached' value='{token}'>"
        f"<div class='thumb'>{picture}</div><div class='about'><strong>{_e(item.name)}</strong><small>{_size(len(item.data))} &middot; {_e(state)}</small>"
        f"{excerpt}{note}{_check(item)}</div><div class='acts'>{save}"
        f"<button type='submit' form='home-ask' formaction='/attach/remove' aria-label='Remove {_e(item.name)}'>Remove</button></div></section>"
    )


def folder_chip(site: Any, name: str) -> str:
    """ "Ask about this" from Documents: the document is named on the question and is not read until the question is sent."""
    if not site.folder_unchanged() or name not in site.files():
        return "<p role='alert'>That document is not in your documents folder.</p>"
    connect = "" if site.core_link is not None else "<p role='status'>Connect the Core to ask a question about this document. Nothing was read.</p>"
    return (
        f"<section class='attached' aria-label='Attached to your question'><input type='hidden' form='home-ask' name='file' value='{_e(name)}'>"
        f"<div class='thumb'><b>{_e(Path(name).suffix.lstrip('.').upper())}</b></div><div class='about'><strong>About {_e(name)}</strong>"
        f"<small>From your documents folder, read when you ask</small>{connect}</div><div class='acts'>"
        f"<a href='/documents?f={quote(name)}'>Open</a><button type='submit' form='home-ask' formaction='/attach/remove' aria-label='Remove {_e(name)}'>Remove</button>"
        "</div></section>"
    )


def picker(files: list[str]) -> str:
    """The folder's own documents, as an attachment to the question already in the box."""
    options = "".join(f"<option>{_e(name)}</option>" for name in files)
    if not options:
        return ""
    return (
        "<details class='compare'><summary>Ask about one file (no indexing)</summary>"
        f"<p><label>Document <select name='pick' form='home-ask'>{options}</select></label> "
        "<button type='submit' form='home-ask' formaction='/attach/document'>Put it on my question</button></p>"
        "<p><small>Then write your question in the box and ask.</small></p></details>"
    )


def upload_form(headers: Any, stream: Any) -> tuple[dict[str, str], str, bytes]:
    """(the question form's own fields, the chosen file's name, its bytes) of one multipart form.

    An empty, unchosen or oversize file is returned as it is, so that attach() says why and the typed question and the file already on it
    are kept. Only a body above MAX_BODY, or one that did not arrive in full, is refused here: its question cannot be read at all.
    """
    length = int(headers.get("Content-Length", "0") or 0)
    if length <= 0:
        raise ValueError("Choose a file first. Nothing was attached.")
    if length > MAX_BODY:
        raise ValueError("That upload is too large to be read, so it was not attached. Type the question again.")
    raw = stream.read(length)
    if len(raw) != length:
        raise ValueError("The file did not arrive in full, so it was not attached.")
    head = b"Content-Type: " + (headers.get("Content-Type", "") or "").encode("ascii", "replace") + b"\r\n\r\n"
    fields: dict[str, str] = {}
    name, data = "", b""
    for part in message_from_bytes(head + raw, policy=email_default).iter_parts():
        key, payload = part.get_param("name", header="content-disposition"), part.get_payload(decode=True)
        payload = payload if isinstance(payload, bytes) else b""
        if key == "attach":
            name, data = str(part.get_filename() or ""), payload
        elif isinstance(key, str):
            fields[key] = payload.decode("utf-8", "replace")
    return fields, name, data[: MAX_FILE + 1]


def save(site: Any, item: Attached, safe_name: Callable[[str], str | None]) -> str:
    """The owner's separate choice to keep the file: the original bytes, as a new file. Returns the notice; an existing file is never replaced."""
    if item.picture:
        kind, _ = open_picture(item.data)
        stem = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(item.name).stem).strip(" .") or "picture"
        suffix = Path(item.name).suffix.lower()
        name: str | None = stem + (suffix if suffix in PICTURES[kind] else PICTURES[kind][0])
    else:
        name = safe_name(item.name)
    if name is None:
        return "That file name cannot be used. Nothing was saved."
    try:
        site.add(name, item.data)
    except FileExistsError:
        return f"A document named {name} is already in your folder. Nothing was changed; rename the file to save it."
    except OSError:
        return "The documents folder is no longer the folder you chose, or cannot be written. Nothing was saved."
    item.saved = name
    return f"Saved {name} to your documents folder."


# ---- the answer -----------------------------------------------------------------------------------------------------------------------------------------


def passages(text: str, question: str, limit: int = SENT_BYTES) -> tuple[str, bool]:
    """(the text sent, whether all of it was). A long document gives the lines that share the question's words first, in document order."""
    if len(text.encode("utf-8")) <= limit:
        return text, True
    # every group is a slice of the original text, so no character is inserted inside a line or a group; two kept groups that were
    # adjacent in the source stay joined, and only a real gap between them is marked with a newline
    groups = [text[at : at + 3600] for at in range(0, len(text), 3600)]
    wanted = set(terms(question))
    ranked = sorted(range(len(groups)), key=lambda n: (-len(wanted & set(terms(groups[n]))), n))
    kept, used = [], 0
    for n in ranked:
        size = len(groups[n].encode("utf-8")) + 1
        if used + size <= limit:
            kept.append(n)
            used += size
    sent, previous = "", None
    for n in sorted(kept):
        sent += ("" if previous is None or n == previous + 1 else "\n") + groups[n]
        previous = n
    return sent, False


def _alert(text: str) -> str:
    return f"<p role='alert'>{_e(text)}</p>"


def _refusal(link: Any, item: Attached, question: str, text: str) -> str:
    """Why the question cannot be asked now, or an empty string. The file stays on the question."""
    if not 1 <= len(question) <= chat_web.COMPARE_QUESTION or not question.isprintable():
        return f"Write a question of at most {chat_web.COMPARE_QUESTION} characters about {item.name}. It is still attached."
    if not text.strip():
        return item.reading.note or "There is no text to ask about."
    if link is None:
        return f"Connect the Core to ask about {item.name}. It is still attached and nothing was sent."
    if item.from_folder and not chat_web._documents_allowed(link):
        return "Documents are not allowed, so no file was read."
    return ""


def answer(link: Any, item: Attached, question: str, corrected: str | None = None, follow: str = "") -> tuple[str, bool]:
    """(the conversation's new turn, whether it was answered). Only exact quotes that the Core verified in the text sent are shown."""
    question = question.strip()
    if item.picture and corrected is not None:
        cleaned = corrected.replace("\r\n", "\n").replace("\x00", "").strip()
        item.corrected = None if cleaned == item.reading.text.strip() else cleaned
    text = item.text.replace("\x00", " ")
    asked = f"<p class='bubble you'>{_e(question)}<br><small>With {_e(item.name)}</small></p>" if question else ""
    refused = _refusal(link, item, question, text)
    if refused:
        return asked + _alert(refused), False
    sent, whole = passages(text, question)
    digest = hashlib.sha256(sent.encode("utf-8")).hexdigest()
    body = {"text": sent, "original_sha256": digest, "question": question}
    if chat_web.TASK_ID.fullmatch(follow):
        body["follow_up_of"] = follow  # UC-L09: the question keeps the shown conversation, whichever model answers it
    reply = link.post(chat_web.FILE_ASK, body)
    if item.from_folder and not chat_web._documents_allowed(link):  # withdrawn while the model worked: nothing from the file is shown
        return asked + _alert("Documents are not allowed, so no file was read."), False
    if reply is None:
        return asked + _alert(f"The Core did not answer: it was refused or no local model is available. {item.name} is still attached."), False
    quotes = [str(q) for q in reply.get("quotes") or [] if str(q).strip() and str(q) in text]
    # PRD-4-06: the same Details as an ordinary answer (the model that wrote it, its counts, the file's source record); the reply holds no text
    details = chat_web._details(reply, {})
    if reply.get("status") != "verified_quotes" or reply.get("original_sha256") != digest or not quotes:
        return asked + _alert(f"No answer is shown: Atlas could not verify an exact quote from {item.name}. It is still attached.") + details, False
    return asked + _quotes(item, quotes, text, whole) + details, True


def _quotes(item: Attached, quotes: list[str], text: str, whole: bool) -> str:
    where = item.reading.where if item.corrected is None else Reading(text).where
    rows = "".join(f"<li><span class='quote' style='white-space: pre-wrap'>{_e(q)}</span> <small>{_e(where(text.index(q)))}</small></li>" for q in quotes)
    notes = [item.reading.note] if item.reading.note else []
    if not whole:
        notes.append("The file is long, so only the parts that best match your question were read by the model.")
    if item.picture:
        notes.append(
            "These are words read in the picture" + (", as you corrected them." if item.corrected is not None else ". Check them against the picture.")
        )
    kept = "" if item.from_folder or item.saved else " The file was not saved; attach it again to ask more."
    return (
        f"<section class='answer'><h2>From {_e(item.name)}</h2><ul class='citations'>{rows}</ul>"
        + "".join(f"<p role='status'>{_e(n)}</p>" for n in notes)
        + f"<p><small>Exact quotes from this file only. This question is not kept in Past questions.{kept}</small></p></section>"
    )
