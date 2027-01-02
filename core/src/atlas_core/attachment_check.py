"""The safety check every mail attachment passes before anything opens it (G-O18).

It looks only at the bytes, at the list of parts a zip names and at a PDF's packed object lists: nothing is run, rendered or followed. A file that carries a
program, a macro, an embedded program or a script, that is not what its name says, or that unpacks to far more than it is, is refused and never reaches a parser. A plain data file inside a PDF (an e-invoice) or a chart's own table is not a reason to refuse: Atlas never opens it.
Passing the check is not a promise that a file is harmless: the parser still runs in its own process, without network, within limits."""

from __future__ import annotations

import io
import re
import zipfile
import zlib

from .document_formats import MAX_TEXT_CHARS, MAX_ZIP_MEMBERS

DISGUISED = "not_what_its_name_says"
ACTIVE = "contains_a_program_or_macro"
EMBEDDED = "contains_another_file"
LOCKED = "encrypted"
BOMB = "unpacks_to_too_much"
MAX_RATIO = 200  # an Office file's XML packs well, but not like this

_PROGRAMS = (b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa", b"#!", b"\xd0\xcf\x11\xe0")
_TEXT = frozenset({".txt", ".md", ".csv", ".tsv", ".qif", ".ofx", ".ics", ".xml"})
_ZIPPED = {
    ".docx": "word/",
    ".xlsx": "xl/",
    ".pptx": "ppt/",
    ".odt": "content.xml",
    ".ods": "content.xml",
    ".odp": "content.xml",
    ".zip": "",
}
_MACRO = re.compile(
    r"(?:^|/)(?:vbaproject\.bin|vbadata\.xml|basic/.*|scripts/.*|activex/.*|macrosheets/.*)$|\.(?:exe|dll|js|vbs|ps1|bat|cmd|scr|jar|app|command|sh)$"
)
_EMBED = re.compile(r"(?:^|/)(?:embeddings/.*(?<!\.xlsx)(?<!\.docx)(?<!\.pptx)|oleobject[^/]*)$")
_PDF_ACTIVE = re.compile(rb"/(?:JavaScript|JS|Launch|RichMedia|XFA|SubmitForm|ImportData)(?![A-Za-z0-9])")
_PDF_STREAM = re.compile(rb"stream\r?\n(.*?)endstream", re.DOTALL)
_PDF_LIST = re.compile(rb"/ObjStm(?![A-Za-z0-9])")
_PDF_LIST_ROOM = 4_000_000  # bytes unpacked from a file's object lists while looking for scripts
_PDF_DICT = 400  # bytes before a stream that hold its description
_PDF_LOCKED = re.compile(rb"/Encrypt(?![A-Za-z0-9])")
_PDF_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})")
_PDF_HEAD = 1024


def refusal(suffix: str, data: bytes) -> str | None:
    """Why this attachment must not be opened, or None when the check found nothing against it. A kind it does not know is refused."""
    if data.startswith(_PROGRAMS):
        return DISGUISED
    if suffix in _TEXT:
        return DISGUISED if b"\x00" in data or data.startswith((b"PK\x03\x04", b"%PDF-")) else None
    if suffix == ".pdf":
        return _pdf(data)
    if suffix in _ZIPPED:
        return _zipped(suffix, data)
    return DISGUISED


def _pdf(data: bytes) -> str | None:
    if b"%PDF-" not in data[:_PDF_HEAD]:
        return DISGUISED
    said = _pdf_objects(data)
    if said is None:
        return BOMB
    plain = _PDF_ESCAPE.sub(lambda found: bytes([int(found.group(1), 16)]), said)  # /J#61vaScript is /JavaScript
    if _PDF_ACTIVE.search(plain):
        return ACTIVE
    return LOCKED if _PDF_LOCKED.search(plain) else None


def _pdf_objects(data: bytes) -> bytes | None:
    """What the file says about itself: everything outside its streams, and its packed lists of objects. None when those unpack to too much."""
    parts, end, room = [], 0, _PDF_LIST_ROOM
    for stream in _PDF_STREAM.finditer(data):
        parts.append(data[end : stream.start()])
        end = stream.end()
        described = _PDF_ESCAPE.sub(lambda found: bytes([int(found.group(1), 16)]), data[max(0, stream.start() - _PDF_DICT) : stream.start()])
        if _PDF_LIST.search(described[described.rfind(b" obj") + 1 :]):
            try:
                listed = zlib.decompressobj().decompress(stream.group(1), room + 1)
            except zlib.error:
                listed = stream.group(1)
            room -= len(listed)
            if room < 0:
                return None
            parts.append(listed)
    return b"\n".join([*parts, data[end:]])


def _zipped(suffix: str, data: bytes) -> str | None:
    if not data.startswith(b"PK\x03\x04"):
        return DISGUISED
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError, OSError):
        return DISGUISED
    return _parts(suffix, members)


def _parts(suffix: str, members: list[zipfile.ZipInfo]) -> str | None:
    names = [member.filename.casefold() for member in members]
    findings = (
        (BOMB, len(members) > MAX_ZIP_MEMBERS),
        (DISGUISED, any(name.startswith("/") or ".." in name.split("/") or "\\" in name for name in names)),
        (DISGUISED, not any(name.startswith(_ZIPPED[suffix]) for name in names)),
        (LOCKED, any(member.flag_bits & 1 for member in members)),
        (ACTIVE, any(_MACRO.search(name) for name in names)),
        (EMBEDDED, any(_EMBED.search(name) for name in names)),
        (BOMB, sum(m.file_size for m in members) > MAX_TEXT_CHARS * 4 or any(m.file_size > MAX_RATIO * max(m.compress_size, 1_000) for m in members)),
    )
    return next((reason for reason, found in findings if found), None)
