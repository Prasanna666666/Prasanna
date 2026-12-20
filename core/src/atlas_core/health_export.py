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
from typing import IO, Literal, TypedDict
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


class ExportOmissions(TypedDict):
    outside_period: int
    unsupported: int
    unreadable: int


Omission = Literal["outside_period", "unsupported", "unreadable"]


class _HealthParser(DefusedXMLParser):
    def defused_start_doctype_decl(self, name: str, sysid: str | None, pubid: str | None, has_internal_subset: bool) -> None:
        # Apple's declaration describes the file structure. Never resolve an external subset.
        if name != "HealthData" or sysid is not None or pubid is not None:
            raise CoreError("invalid_request")


class _PermittedReader:
    def __init__(self, handle: IO[bytes], permitted: Callable[[], bool]) -> None:
        self.handle, self.permitted, self.used = handle, permitted, 0

    def read(self, length: int = -1) -> bytes:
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


def _parse(handle: IO[bytes], first: date, last: date, now: datetime, permitted: Callable[[], bool]) -> tuple[list[Record], ExportOmissions]:
    stack: list[Element] = []
    records: list[Record] = []
    omitted: ExportOmissions = {"outside_period": 0, "unsupported": 0, "unreadable": 0}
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
            result = _record(element.attrib, first, last, now) if element.tag == "Record" else "unsupported"
            if isinstance(result, Record):
                if len(records) >= MAX_RECORDS:
                    raise CoreError("conflict")  # shorten the selected date range, never silently truncate the import
                records.append(result)
            else:
                omitted[result] += 1
        if stack:
            stack[-1].remove(element)
        element.clear()
    return records, omitted


def _source_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _parse_zip(handle: IO[bytes], first: date, last: date, now: datetime, permitted: Callable[[], bool]) -> tuple[list[Record], ExportOmissions]:
    with zipfile.ZipFile(handle) as archive:
        members = archive.infolist()
        candidates = [entry for entry in members if PurePosixPath(entry.filename).name == "export.xml"]
        if len(members) > MAX_MEMBER_COUNT or len(candidates) != 1 or candidates[0].file_size > MAX_BYTES:
            raise CoreError("invalid_request")
        with archive.open(candidates[0]) as content:
            return _parse(content, first, last, now, permitted)


def load_export(path: Path, first: date, last: date, now: datetime, permitted: Callable[[], bool]) -> tuple[list[Record], ExportOmissions]:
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
            parse = _parse if path.suffix.casefold() == ".xml" else _parse_zip
            result = parse(handle, first, last, now, permitted)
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
