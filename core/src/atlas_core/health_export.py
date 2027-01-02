"""Read supported scalar measurements from an owner-selected Apple Health export. No estimates or unit conversions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import zipfile
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import IO, Any, Literal, Protocol, TypedDict
from xml.etree.ElementTree import Element, ParseError  # nosec B405 - XML types only; parsing uses defusedxml

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import DefusedXMLParser, iterparse

from .errors import CoreError
from .health_calc import HEALTH_DOMAIN
from .records import Record

MAX_BYTES = 96_000_000
MAX_MEMBER_COUNT = 2048
MAX_RECORDS = 20_000
MAX_DAYS = 366
MAX_DEPTH = 32
EXPORTED_MEASURES = {
    "HKQuantityTypeIdentifierBodyMass": ("Body weight", {"kg": "kg", "lb": "lb"}),
    "HKQuantityTypeIdentifierHeartRate": ("Heart rate", {"count/min": "count/min"}),
    "HKQuantityTypeIdentifierRestingHeartRate": ("Resting heart rate", {"count/min": "count/min"}),
    "HKQuantityTypeIdentifierBloodGlucose": ("Blood glucose", {"mg/dL": "mg/dL", "mmol/L": "mmol/L"}),
}
VALUE = re.compile(r"-?[0-9]{1,9}(?:\.[0-9]{1,6})?\Z")
SHOWN_ATTRIBUTES = ("value", "unit", "startDate", "endDate", "sourceName")  # what an opened original shows of its own row, nothing else
SHOWN_TEXT = re.compile(r"[^\x00-\x1f]{0,200}\Z")


class ExportOmissions(TypedDict):
    """Counts of health export rows left out, by reason: outside the period or unsupported."""

    outside_period: int
    unsupported: int
    unreadable: int


Omission = Literal["outside_period", "unsupported", "unreadable"]


class _HealthParser(DefusedXMLParser):
    def defused_start_doctype_decl(self, name: str, sysid: str | None, pubid: str | None, _has_internal_subset: bool) -> None:
        # Apple's declaration describes the file structure. Never resolve an external subset.
        """Refuse a document type declaration that is not the expected health data declaration."""
        if name != "HealthData" or sysid is not None or pubid is not None:
            raise CoreError("invalid_request")


class _PermittedReader:
    def __init__(self, handle: IO[bytes], permitted: Callable[[], bool]) -> None:
        self.handle, self.permitted, self.used = handle, permitted, 0

    def read(self, length: int = -1) -> bytes:
        """Read up to a length of bytes from the health export, respecting permission and size limits."""
        if not self.permitted():
            raise CoreError("source_denied")
        limit = MAX_BYTES - self.used + 1
        chunk = self.handle.read(min(length, limit) if length >= 0 else limit)
        self.used += len(chunk)
        if self.used > MAX_BYTES:
            raise CoreError("invalid_request")
        return chunk


def _record(attributes: dict[str, str], first: date, last: date, now: datetime) -> Record | Omission:
    kind = EXPORTED_MEASURES.get(attributes.get("type", ""))
    if kind is None:
        return "unsupported"
    measure, supported = kind
    raw_value, raw_time = attributes.get("value", ""), attributes.get("startDate", "")
    try:
        local = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
        if local.utcoffset() is None or local > now:
            return "unreadable"
        if not first <= local.date() <= last:
            return "outside_period"
        stamp = local.astimezone(UTC).isoformat()
    except (ValueError, OverflowError):
        return "unreadable"
    unit = supported.get(attributes.get("unit", ""))
    if unit is None or not VALUE.fullmatch(raw_value):
        return "unreadable"
    fields = {"measure": measure, "unit": unit, "value": raw_value, "source": "Apple Health export"}
    digest = hashlib.sha256(json.dumps([stamp, fields], sort_keys=True).encode()).hexdigest()
    return Record("apple-" + digest, HEALTH_DOMAIN, stamp, measure, fields)


def _row_digest(attributes: dict[str, str]) -> str:
    """Identifies one Record element by its exact attributes, so an opened original is checked against what was imported."""
    return hashlib.sha256(json.dumps(sorted(attributes.items()), ensure_ascii=False).encode()).hexdigest()


class _ByteReader(Protocol):
    """The part of a readable file that the digest needs: any reader that yields bytes, including the permitted reader."""

    def read(self, length: int = -1) -> bytes:
        """Read up to a length of bytes from the health export stream."""
        ...


def _file_digest(reader: _ByteReader) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: reader.read(1 << 20), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _parse(
    handle: IO[bytes],
    first: date,
    last: date,
    now: datetime,
    permitted: Callable[[], bool],
    origins: dict[str, dict[str, Any]] | None = None,
    member: str | None = None,
) -> tuple[list[Record], ExportOmissions]:
    stack: list[Element] = []
    records: list[Record] = []
    omitted: ExportOmissions = {"outside_period": 0, "unsupported": 0, "unreadable": 0}
    row = 0  # the index of each top-level Record element, counting every one, so the locator is stable for the same file
    parser = iterparse(
        _PermittedReader(handle, permitted), events=("start", "end"), parser=_HealthParser(forbid_dtd=True, forbid_entities=True, forbid_external=True)
    )
    for event, element in parser:
        if event == "start":
            if (not stack and element.tag != "HealthData") or len(stack) >= MAX_DEPTH:
                raise CoreError("invalid_request")
            stack.append(element)
            continue
        stack.pop()
        if len(stack) == 1 and element.tag not in {"Me", "ExportDate"}:
            position = row if element.tag == "Record" else None
            row += element.tag == "Record"
            result = _record(element.attrib, first, last, now) if element.tag == "Record" else "unsupported"
            if isinstance(result, Record):
                if len(records) >= MAX_RECORDS:
                    raise CoreError("conflict")  # shorten the selected date range, never silently truncate the import
                records.append(result)
                if origins is not None and position is not None:
                    if result.record_id in origins:  # the same reading again in another row: the first row stays the locator, and the count says so
                        origins[result.record_id]["duplicates"] += 1
                    else:
                        origins[result.record_id] = {
                            "kind": "apple_health_export",
                            "member": member,
                            "row": position,
                            "digest": _row_digest(element.attrib),
                            "duplicates": 0,
                        }
            else:
                omitted[result] += 1
        if stack:
            stack[-1].remove(element)
        element.clear()
    return records, omitted


def _source_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _content_identity(info: os.stat_result) -> tuple[int, int, int, int]:
    """What a write changes. Replacing the path by rename leaves the checked inode's content and mtime alone, so the checked copy still stands."""
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _export_member(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    members = archive.infolist()
    candidates = [entry for entry in members if PurePosixPath(entry.filename).name == "export.xml"]
    if len(members) > MAX_MEMBER_COUNT or len(candidates) != 1 or candidates[0].file_size > MAX_BYTES:
        raise CoreError("invalid_request")
    return candidates[0]


def _parse_zip(
    handle: IO[bytes], first: date, last: date, now: datetime, permitted: Callable[[], bool], origins: dict[str, dict[str, Any]] | None = None
) -> tuple[list[Record], ExportOmissions]:
    with zipfile.ZipFile(handle) as archive:
        entry = _export_member(archive)
        with archive.open(entry) as content:
            return _parse(content, first, last, now, permitted, origins, entry.filename)


def _row_at(handle: IO[bytes], index: int, permitted: Callable[[], bool]) -> dict[str, str] | None:
    """The attributes of the top-level Record element with this index, or None when the file has no such element."""
    stack: list[Element] = []
    row = 0
    parser = iterparse(
        _PermittedReader(handle, permitted), events=("start", "end"), parser=_HealthParser(forbid_dtd=True, forbid_entities=True, forbid_external=True)
    )
    for event, element in parser:
        if event == "start":
            if (not stack and element.tag != "HealthData") or len(stack) >= MAX_DEPTH:
                raise CoreError("invalid_request")
            stack.append(element)
            continue
        stack.pop()
        if len(stack) == 1 and element.tag == "Record":
            if row == index:
                return dict(element.attrib)
            row += 1
        if stack:
            stack[-1].remove(element)
        element.clear()
    return None


def load_export(
    path: Path,
    first: date,
    last: date,
    now: datetime,
    permitted: Callable[[], bool],
    origins: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[Record], ExportOmissions]:
    """The owner's selected export, read once. `origins`, when given, receives each imported record's locator: the file it came from (its path and
    SHA-256, and the zip member), the record's index among the file's Record elements and a digest of that element's attributes."""
    if not path.is_absolute() or path.suffix.casefold() not in {".zip", ".xml"} or not first <= last or (last - first).days > MAX_DAYS:
        raise CoreError("invalid_request")
    if not permitted():
        raise CoreError("source_denied")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                raise CoreError("invalid_request")
            digest = _file_digest(_PermittedReader(handle, permitted))
            handle.seek(0)
            collected: dict[str, dict[str, Any]] = {}
            parse = _parse if path.suffix.casefold() == ".xml" else _parse_zip
            result = parse(handle, first, last, now, permitted, collected)
            if origins is not None:
                origins.update({ident: {**locator, "path": str(path), "sha256": digest} for ident, locator in collected.items()})
            if not permitted():
                raise CoreError("source_denied")
            try:
                current = path.lstat()
            except OSError:
                raise CoreError("conflict") from None
            before = _source_identity(info)
            if before != _source_identity(os.fstat(handle.fileno())) or before != _source_identity(current):
                raise CoreError("conflict")
            return result
    except (OSError, ValueError, zipfile.BadZipFile, ParseError, DefusedXmlException, RuntimeError):
        raise CoreError("invalid_request") from None


def _unavailable(reason: str) -> dict[str, Any]:
    return {"state": "unavailable", "reason": reason}


def _imported_row(handle: IO[bytes], origin: dict[str, Any], permitted: Callable[[], bool]) -> dict[str, str] | None:
    """The Record element the import came from, when this file is still the file it came from; None when the file has changed, before or
    during the read (any write or replacement of the checked inode after this check counts as a change)."""
    info = os.fstat(handle.fileno())
    if info.st_size > MAX_BYTES or _file_digest(_PermittedReader(handle, permitted)) != origin["sha256"]:
        return None
    handle.seek(0)
    found = _row_in_member(handle, origin, permitted)
    return found if _content_identity(os.fstat(handle.fileno())) == _content_identity(info) else None


def _row_in_member(handle: IO[bytes], origin: dict[str, Any], permitted: Callable[[], bool]) -> dict[str, str] | None:
    if origin.get("member") is None:
        return _row_at(handle, origin["row"], permitted)
    with zipfile.ZipFile(handle) as archive:
        entry = _export_member(archive)
        if entry.filename != origin["member"]:
            return None
        with archive.open(entry) as content:
            return _row_at(content, origin["row"], permitted)


def health_original(store: Any, record_id: str, permitted: Callable[[], bool]) -> dict[str, Any]:  # noqa: PLR0911  (one return per state the owner can see)
    """UC-018: the original of one imported reading, read from its own file only while that file is still the one imported. A changed, missing or
    unlocated source is named as such and nothing from it is shown. A withdrawn grant raises source_denied before anything is read."""
    if not permitted():
        raise CoreError("source_denied")
    live, stored, label = store.owner_record_origin(record_id)
    if not live:
        return _unavailable("not_found")
    if stored is None:
        if label == "Owner entry":
            return _unavailable("no_source_file")  # typed in by the owner: there is no file
        return _unavailable("not_recorded")  # imported before the locator was kept; nothing is guessed from the record
    origin = json.loads(stored)
    refusal = _origin_refusal(origin)
    if refusal is not None:
        return _unavailable(refusal)
    attributes, refusal = _read_imported_row(origin, permitted)
    if refusal is not None:
        return _unavailable(refusal)
    if attributes is None or _row_digest(attributes) != origin["digest"]:
        return {"state": "changed"}  # never shown as if unchanged
    if not permitted():
        raise CoreError("source_denied")
    return _ready_response(origin, attributes)


def _origin_refusal(origin: dict[str, Any]) -> str | None:
    """The reason an origin locator cannot be opened at all, or None when it names an imported file."""
    if origin.get("kind") == "owner_csv":
        return "csv_not_kept"  # the pasted CSV text is not kept, so its row cannot be opened
    if origin.get("kind") != "apple_health_export":
        return "no_source_file"  # entered by the owner, so there is no file
    return None


def _read_imported_row(origin: dict[str, Any], permitted: Callable[[], bool]) -> tuple[dict[str, Any] | None, str | None]:
    """Read the row from the imported file: (attributes, None), (None, refusal) or (None, None) when the file changed."""
    try:
        fd = os.open(origin["path"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None, "file_missing"
    try:
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None, "file_missing"
            return _imported_row(handle, origin, permitted), None
    except CoreError as error:
        if error.code == "source_denied":
            raise
        return None, None
    except (OSError, ValueError, zipfile.BadZipFile, ParseError, DefusedXmlException, KeyError):
        return None, None


def _ready_response(origin: dict[str, Any], attributes: dict[str, Any]) -> dict[str, Any]:
    name = Path(origin["path"]).name
    shown = {key: attributes[key] for key in SHOWN_ATTRIBUTES if key in attributes and SHOWN_TEXT.fullmatch(attributes[key])}
    file = name if re.fullmatch(r"[^\x00-\x1f/\\]{1,255}", name) else "Apple Health export"
    response = {"state": "ready", "file": file, "row": origin["row"] + 1, "attributes": shown}
    response |= {"file_sha256": origin["sha256"], "row_sha256": origin["digest"], "other_files": len(origin.get("other_files", ()))}
    if "duplicates" in origin:  # absent for a locator kept before repeats were counted: the number is then unknown, never zero
        response["duplicates"] = int(origin["duplicates"])
    return response
