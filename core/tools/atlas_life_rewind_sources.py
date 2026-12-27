"""Existing signed-record source adapters for Today / Life Rewind.

No index, folder, network provider or model is opened here. The caller must
supply an enrolled local-owner Core link. Travel, Finance, Calendar, Purchases,
Paperwork, Projects, Commitments and Medication entries show recorded evidence
only (not the original external receipt or booking). Documents and
Photos use only the existing signed metadata snapshot, never original pixels.
Documents use one explicitly selected current answer citation, without
opening any other file or claiming a full collection timeline.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date
from typing import Any, Protocol

from atlas_decision_evidence import MAX_PASSAGE, SelectedCitation

from atlas_core.life_rewind import EvidenceRef, Interval, Observation, OriginalEvidence, Snapshot

TRAVEL = "/v1/records/travel"
MEDICATIONS = "/v1/health/medication-log"
# The owner's own record domains besides travel: each explicit date field that states something that happened or falls due, and its plain label.
RECORD_DATES = {
    "calendar": (("starts", "Starts"),),
    "inventory": (("return_by", "Return by"), ("warranty_until", "Warranty ends"), ("maintenance_last", "Maintenance done")),
    "admin": (("due_on", "Due"), ("renewal_on", "Renewal due")),
    "projects": (("due_on", "Due"),),
    "commitments": (("due_on", "Due"),),
    "notes": (),  # no date field of their own: the record's date is the only one, and is named as that
    "contacts": (),
}
RECORD_DATED = ("notes", "contacts")
PURCHASE_PREFIX = "purchase-"  # a purchase saved from the Home & Energy page: its record date is the day it was bought
PHOTOS = "/v1/photos/timeline"
MAX_PHOTO_PAGES = 4
MAX_PHOTO_PAGE_ROWS = 100
MAX_DOCUMENT_SOURCE_ID = 128
_PHOTO_ID = re.compile(r"p[0-9a-f]{24}")
_PHOTO_CURSOR = re.compile(r"(?:0|[1-9][0-9]{0,3}):[a-f0-9]{64}")
FINANCE = "/v1/finance/month-evidence"
FINANCE_SUMMARY = "/v1/finance/summary"
MAX_TRAVEL_PAGES = 4
MAX_FINANCE_PAGES = 12  # total across both ranges and all currencies
MAX_MONTHS = 12
FINANCE_LOCATOR_PARTS = 3
_CURRENCY = re.compile(r"[A-Z]{3}")
_MONTH = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
_TRAVEL_CURSOR = re.compile(r"(?:0|[1-9][0-9]{0,8}):[0-9a-f]{20}")
_FINANCE_CURSOR = re.compile(r"(?:0|[1-9][0-9]{0,8}):[0-9a-f]{64}")


class Link(Protocol):
    """What the rewind sources need from the Core link: fetch, post and citation."""

    def fetch(self, path: str) -> dict[str, Any] | None:
        """Fetch a read-only page from the Core, or return None when unavailable."""
        ...

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """Send a write to the Core and return its reply, or None when it failed."""
        ...

    def citation(self, task_id: str, index: int) -> dict[str, Any] | None:
        """Return one citation for a task and index, or None when not found."""
        ...


def _day(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _in_periods(day: date | None, a: Interval, b: Interval) -> bool:
    return day is None or a.contains(day) or b.contains(day)


def _record_pages(link: Link, path: str) -> tuple[list[dict[str, Any]], str]:
    rows: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(MAX_TRAVEL_PAGES):
        reply = link.fetch(path + (f"?cursor={cursor}" if cursor else ""))
        if reply is None or not isinstance(reply.get("records"), list):
            return [], "unavailable"
        if any(not isinstance(row, dict) for row in reply["records"]):
            return [], "unavailable"
        rows.extend(reply["records"])
        next_cursor = reply.get("next_cursor")
        if next_cursor is None:
            return rows, "complete"
        if not isinstance(next_cursor, str) or not _TRAVEL_CURSOR.fullmatch(next_cursor) or next_cursor == cursor:
            return [], "unavailable"
        cursor = next_cursor
    return rows, "partial"


def _travel_item(row: Mapping[str, Any]) -> Observation | None:
    identity, version = row.get("id"), row.get("version")
    fields, title = row.get("fields"), row.get("title")
    if not isinstance(identity, str) or type(version) is not int or not isinstance(fields, dict) or not isinstance(title, str):
        return None
    ref = EvidenceRef("travel", identity, str(version), "Saved trip record", "record_view")
    # 'date' may be a record timestamp, never use it as the actual trip start.
    return Observation(ref, identity, title + " (recorded trip start)", _day(fields.get("starts")), revision=version)


def _travel(link: Link, a: Interval, b: Interval) -> Snapshot:
    rows, state = _record_pages(link, TRAVEL)
    items = [_travel_item(row) for row in rows]
    if any(item is None for item in items):
        state = "partial"
    notice = (
        "Current saved trip versions only. Prior date or content revisions are not returned by the signed record reader; a version change is not a second trip."
    )
    if state == "partial":
        notice += f" At most {MAX_TRAVEL_PAGES} pages of saved records were checked."
    if state == "unavailable":
        notice = "The signed travel record selection could not be read; nothing retained."
    return Snapshot("travel", state, tuple(item for item in items if item is not None and _in_periods(item.day, a, b)), notice)


def _month_keys(a: Interval, b: Interval) -> list[str] | None:
    def months(period: Interval) -> list[str] | None:
        count = (period.end.year - period.start.year) * 12 + period.end.month - period.start.month + 1
        if count > MAX_MONTHS:
            return None
        start = period.start.year * 12 + period.start.month - 1
        return [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(start, start + count)]

    one, two = months(a), months(b)
    if one is None or two is None or len(set(one + two)) > MAX_MONTHS:
        return None
    # Alternate the two periods so a bounded request budget does not always favour the earlier one.
    keys = [key for i in range(max(len(one), len(two))) for key in one[i : i + 1] + two[i : i + 1]]
    return list(dict.fromkeys(keys))


def _currencies(link: Link) -> tuple[list[str], str]:
    summary = link.fetch(FINANCE_SUMMARY)
    if summary is None or summary.get("state") not in ("ready", "empty", "denied"):
        return [], "unavailable"
    if summary["state"] == "denied":
        return [], "not_allowed"
    if summary["state"] == "empty":
        return [], "complete"  # nothing on record, so nothing was missed
    rows = summary.get("cash_flow", [])
    if not isinstance(rows, list):
        return [], "unavailable"
    values: set[str] = set()
    for row in rows:
        if isinstance(row, dict) and isinstance(value := row.get("currency"), str):
            values.add(value)
    primary = summary.get("currency")
    if isinstance(primary, str) and summary.get("state") == "ready":
        values.add(primary)
    currencies = sorted(v for v in values if _CURRENCY.fullmatch(v))
    # Summary coverage and original records are not fully qualified; no currency means no window to read, so no coverage is claimed.
    return currencies, ("partial" if currencies else "unavailable")


def _finance_pages(link: Link, month: str, currency: str, budget: int) -> tuple[list[dict[str, Any]], str, int]:
    rows: list[dict[str, Any]] = []
    cursor = ""
    for number in range(budget):
        reply = link.post(FINANCE, {"month": month, "currency": currency, **({"cursor": cursor} if cursor else {})})
        used = number + 1
        if reply is None or reply.get("state") != "ready":
            state = "not_allowed" if reply and reply.get("state") == "denied" else "unavailable"
            return [], state, used
        if reply.get("month") != month or reply.get("currency") != currency:
            return [], "unavailable", used
        if not isinstance(reply.get("rows"), list) or any(not isinstance(row, dict) for row in reply["rows"]):
            return [], "unavailable", used
        rows.extend(reply["rows"])
        next_cursor = reply.get("next")
        if next_cursor is None:
            return rows, "complete", used
        if not isinstance(next_cursor, str) or not _FINANCE_CURSOR.fullmatch(next_cursor) or next_cursor == cursor:
            return [], "unavailable", used
        cursor = next_cursor
    return rows, "partial", budget


def _finance_item(row: Mapping[str, Any], month: str, currency: str) -> Observation | None:
    identity, payee = row.get("record_id"), row.get("payee")
    if not isinstance(identity, str) or not isinstance(payee, str) or not isinstance(row.get("date"), str):
        return None
    projection = hashlib.sha256(json.dumps(dict(row), ensure_ascii=True, sort_keys=True).encode()).hexdigest()
    ref = EvidenceRef("finance", identity, projection, f"{month} · {currency} · transaction record view", "record_view")
    title = payee or "Unnamed transaction"
    if row.get("label_trimmed"):
        title += " (record label shortened)"
    return Observation(ref, identity, title, _day(row["date"]))


def _finance(link: Link, a: Interval, b: Interval) -> Snapshot:
    months = _month_keys(a, b)
    if months is None:
        return Snapshot(
            "finance",
            "partial",
            notice=f"No finance data read: the selected periods span more than {MAX_MONTHS} calendar months. Narrow both periods to {MAX_MONTHS} months in total to compare.",
        )
    currencies, state = _currencies(link)
    if state != "partial":
        notice = (
            "The current permitted finance summary is empty; there were no transaction records to read."
            if state == "complete"
            else "The current permitted finance summary was unavailable or denied; no transactions read."
        )
        return Snapshot("finance", state, notice=notice)
    budget = MAX_FINANCE_PAGES
    observations: list[Observation] = []
    for month in months:
        for currency in currencies:
            if budget <= 0:
                return Snapshot(
                    "finance",
                    "partial",
                    tuple(observations),
                    f"Reached the {MAX_FINANCE_PAGES}-page budget before all selected month/currency windows were read. Only current record views, not earlier revisions.",
                )
            rows, window, used = _finance_pages(link, month, currency, budget)
            budget -= used
            if window in ("not_allowed", "unavailable"):
                return Snapshot(
                    "finance", window, notice="A current finance window was denied or unavailable; earlier reads in this comparison were withheld."
                )  # never mix earlier reads with a later denial/refusal
            items = (_finance_item(row, month, currency) for row in rows)
            observations.extend(item for item in items if item is not None and _in_periods(item.day, a, b))
    return Snapshot(
        "finance",
        "partial",
        tuple(observations),
        f"Read current signed transaction views within {MAX_FINANCE_PAGES} pages and currencies supplied by the summary; earlier versions and original file evidence are unavailable.",
    )


def _photo_pages(link: Link) -> list[dict[str, Any]] | None:
    """Existing bounded metadata only; abandon the selection if any page fails."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursors: set[str] = set()
    cursor = ""
    total: int | None = None
    for _ in range(MAX_PHOTO_PAGES):
        reply = link.fetch(PHOTOS + (f"?cursor={cursor}" if cursor else ""))
        if reply is None or reply.get("state") != "metadata_snapshot":
            return None
        count, items = reply.get("total_in_snapshot"), reply.get("latest")
        if type(count) is not int or count < 0 or not isinstance(items, list) or len(items) > MAX_PHOTO_PAGE_ROWS or (total is not None and count != total):
            return None
        total = count
        for row in items:
            identity = row.get("id") if isinstance(row, dict) else None
            if not isinstance(identity, str) or not _PHOTO_ID.fullmatch(identity) or identity in seen:
                return None
            seen.add(identity)
            rows.append(row)
        next_cursor = reply.get("next_cursor")
        if next_cursor is None:
            return rows if len(rows) == total else None
        if (
            not isinstance(next_cursor, str)
            or not _PHOTO_CURSOR.fullmatch(next_cursor)
            or next_cursor in cursors
            or len(rows) >= total
            or not items
            or int(next_cursor.split(":")[0]) != len(rows)
        ):
            return None
        cursors.add(next_cursor)
        cursor = next_cursor
    return rows  # partial, never imply complete collection coverage


def _photo_item(row: Mapping[str, Any]) -> Observation | None:
    identity = row.get("id")
    kind, source = row.get("kind"), row.get("date_source")
    if not isinstance(identity, str) or not _PHOTO_ID.fullmatch(identity) or kind not in ("photo", "video"):
        return None
    version = hashlib.sha256(json.dumps(dict(row), ensure_ascii=True, sort_keys=True).encode()).hexdigest()
    ref = EvidenceRef("photos", identity, version, "Saved photo metadata (not original pixels)", "record_view")
    # File modification and import dates are not capture dates.
    day = _day(row.get("taken_at")) if source == "exif" else None
    title = f"Saved {kind} capture" if day else f"Saved {kind} (capture date unknown)"
    return Observation(ref, identity, title, day)


def _photos(link: Link, a: Interval, b: Interval) -> Snapshot:
    rows = _photo_pages(link)
    if rows is None:
        return Snapshot("photos", "unavailable", notice="Current permitted saved photo metadata was unavailable or declined; no earlier versions were read.")
    items = (_photo_item(row) for row in rows)
    return Snapshot(
        "photos",
        "partial",
        tuple(item for item in items if item is not None and _in_periods(item.day, a, b)),
        f"At most {MAX_PHOTO_PAGES} saved metadata pages, not original image bytes or earlier capture-date revisions.",
    )


def _photo_original(link: Link, ref: EvidenceRef) -> OriginalEvidence | None:
    rows = _photo_pages(link)
    if rows is None:
        return None
    for row in rows:
        item = _photo_item(row)
        if item is not None and item.evidence == ref:
            text = "\n".join(f"{key}: {row[key]}" for key in ("kind", "taken_at", "date_source", "size", "favourite") if key in row)
            return OriginalEvidence(ref, item.title, "Current saved metadata only; original image/video bytes were not opened.\n" + text)
    return None


# Only explicit actual-event labels count. Modified time, invoice due dates,
# inferred date proximity and other dates in prose do not establish an event.
_DOCUMENT_LABELS = {
    "event date": "Event date",
    "milestone date": "Event date",
    "occurred on": "Event date",
    "issued on": "Issued on",
    "received on": "Received on",
    "completed on": "Completed on",
}
_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _document_checked(link: Link, selected: SelectedCitation, kind: str = "documents") -> dict[str, Any] | None:
    if not selected.valid():
        return None
    detail = link.citation(selected.task_id, selected.index)
    if not isinstance(detail, dict) or type(detail.get("citation_index")) is not int or detail["citation_index"] != selected.index:
        return None
    evidence, version, why, location = (detail.get(key) for key in ("evidence", "version", "why", "location"))
    if not all(isinstance(item, dict) for item in (evidence, version, why, location)):
        return None
    if (
        evidence.get("source_type") != kind
        or evidence.get("version_sha256") != selected.version
        or version.get("version_sha256") != selected.version
        or why.get("checked") is not True
    ):
        return None
    source_id, text = evidence.get("source_id"), detail.get("text")
    if not isinstance(source_id, str) or not 0 < len(source_id) <= MAX_DOCUMENT_SOURCE_ID or not isinstance(text, str) or not 0 < len(text) <= MAX_PASSAGE:
        return None
    return detail


def _document_items(detail: Mapping[str, Any], selected: SelectedCitation) -> tuple[Observation, ...]:
    dates: dict[str, set[date | None]] = {}
    for line in detail["text"].splitlines():
        label, separator, raw = line.partition(":")
        event = _DOCUMENT_LABELS.get(label.strip().casefold())
        if separator and event:
            value = raw.strip()
            dates.setdefault(event, set()).add(_day(value) if _ISO_DAY.fullmatch(value) else None)
    if not dates:
        dates["Event date unknown"] = {None}
    evidence = detail["evidence"]
    locator = (
        json.dumps(detail["location"], sort_keys=True, ensure_ascii=True) + " · span " + json.dumps(evidence.get("span", {}), sort_keys=True, ensure_ascii=True)
    )
    return tuple(
        Observation(EvidenceRef("documents", evidence["source_id"], selected.version, locator + " · " + label), label, "Document · " + label, day)
        for label, days in dates.items()
        for day in sorted(days, key=lambda value: value or date.max)
    )


def _documents(link: Link, selected: SelectedCitation | None, a: Interval, b: Interval) -> Snapshot:
    if selected is None:
        return Snapshot("documents", "unavailable", notice="No checked document citation selected; open a source from an existing answer to include it.")
    detail = _document_checked(link, selected)
    if detail is None:
        return Snapshot("documents", "unavailable", notice="The selected checked passage changed, was denied, or was unavailable; prior text is not retained.")
    # Keep every conflicting candidate of a selected document together, even if
    # one falls outside these periods: dropping it would turn conflict into fact.
    return Snapshot(
        "documents",
        "partial",
        _document_items(detail, selected),
        "One exact current checked passage; earlier document versions are not available in this selection.",
    )


def _mail_items(detail: Mapping[str, Any], selected: SelectedCitation) -> tuple[Observation, ...]:
    """The one cited message, on the date it was sent; no other date is read out of its words."""
    version, evidence = detail["version"], detail["evidence"]
    day = _day(str(version.get("dated", ""))[:10]) if version.get("dated_kind") == "message_date" else None
    locator = json.dumps(detail["location"], sort_keys=True, ensure_ascii=True) + " · message"
    ref = EvidenceRef("mail", evidence["source_id"], selected.version, locator)
    return (Observation(ref, "Message sent", "Mail · Message sent", day),)


def _mail(link: Link, selected: SelectedCitation | None, a: Interval, b: Interval) -> Snapshot:
    detail = None if selected is None else _document_checked(link, selected, "mail")
    if detail is None:
        return Snapshot("mail", "unavailable", notice="No checked Mail citation is selected, or it changed or is not permitted; no message was read.")
    return Snapshot("mail", "partial", _mail_items(detail, selected), "One exact current cited message; the mailbox is not searched.")


def _document_original(link: Link, ref: EvidenceRef, selected: SelectedCitation | None) -> OriginalEvidence | None:
    if selected is None:
        return None
    detail = _document_checked(link, selected, ref.domain)
    if detail is None:
        return None
    for item in (_mail_items if ref.domain == "mail" else _document_items)(detail, selected):
        if item.evidence == ref:
            return OriginalEvidence(ref, item.title, detail["text"])
    return None


def _record_items(domain: str, row: Mapping[str, Any]) -> list[Observation] | None:
    """One observation for each explicit date the record states. None when the row is not a valid record; no date is inferred from another."""
    identity, version = row.get("id"), row.get("version")
    fields, title = row.get("fields"), row.get("title")
    if not isinstance(identity, str) or type(version) is not int or not isinstance(fields, dict) or not isinstance(title, str):
        return None
    dates = [(label, _day(fields[name])) for name, label in RECORD_DATES[domain] if fields.get(name)]
    if domain == "inventory" and identity.startswith(PURCHASE_PREFIX):
        dates.insert(0, ("Bought", _day(row.get("date"))))
    if domain in RECORD_DATED:
        dates.append(("Record date", _day(row.get("date"))))
    if not dates:
        dates = [("Date unknown", None)]
    items = []
    for label, day in dates:
        ref = EvidenceRef(domain, identity, str(version), f"Saved record · {label}", "record_view")
        items.append(Observation(ref, f"{identity}:{label}", f"{title} · {label}", day, revision=version))
    return items


def _records(link: Link, domain: str, a: Interval, b: Interval) -> Snapshot:
    rows, state = _record_pages(link, f"/v1/records/{domain}")
    if state == "unavailable":
        return Snapshot(domain, state, notice="The saved records could not be read or are not allowed; nothing retained.")
    found = [_record_items(domain, row) for row in rows]
    if any(items is None for items in found):
        state = "partial"
    notice = "Current saved record versions only; an earlier date or wording is not returned."
    if state == "partial":
        notice += f" At most {MAX_TRAVEL_PAGES} pages of saved records were checked."
    return Snapshot(domain, state, tuple(item for items in found if items for item in items if _in_periods(item.day, a, b)), notice)


def _medication_rows(link: Link) -> tuple[list[dict[str, Any]], str]:
    reply = link.fetch(MEDICATIONS)
    entries = reply.get("entries") if isinstance(reply, dict) else None
    if not isinstance(entries, list) or any(not isinstance(row, dict) for row in entries):
        return [], "unavailable"
    return entries, "partial" if reply.get("has_earlier") else "complete"


def _medication_item(row: Mapping[str, Any]) -> Observation | None:
    identity, name, when = row.get("id"), row.get("name"), row.get("recorded_at")
    if not isinstance(identity, str) or not isinstance(name, str) or not isinstance(when, str):
        return None
    version = hashlib.sha256(json.dumps(dict(row), ensure_ascii=True, sort_keys=True).encode()).hexdigest()
    ref = EvidenceRef("health", identity, version, "Medication entry record view", "record_view")
    return Observation(ref, identity, name + " (medication entry)", _day(when))


def _medications(link: Link, a: Interval, b: Interval) -> Snapshot:
    rows, state = _medication_rows(link)
    if state == "unavailable":
        return Snapshot("health", state, notice="The medication entries could not be read or are not allowed; nothing retained.")
    items = [_medication_item(row) for row in rows]
    if any(item is None for item in items):
        state = "partial"
    notice = "The owner's own medication entries only; health readings are not shown as life changes."
    if state == "partial":
        notice += " Older entries were not read."
    return Snapshot("health", state, tuple(item for item in items if item is not None and _in_periods(item.day, a, b)), notice)


def load(link: Link | None, domains: tuple[str, ...], first: Interval, second: Interval, *, document: SelectedCitation | None = None) -> tuple[Snapshot, ...]:
    """Explicit selection only; no source is contacted merely because the page opens."""
    adapters = {"travel": _travel, "finance": _finance, "photos": _photos, "health": _medications}
    adapters["documents"] = lambda link, a, b: _documents(link, document, a, b)
    adapters["mail"] = lambda link, a, b: _mail(link, document, a, b)
    adapters |= {domain: lambda link, a, b, domain=domain: _records(link, domain, a, b) for domain in RECORD_DATES}
    return tuple(adapters[domain](link, first, second) if domain in adapters and link is not None else Snapshot(domain, "unavailable") for domain in domains)


def _travel_original(link: Link, ref: EvidenceRef) -> OriginalEvidence | None:
    rows, _ = _record_pages(link, TRAVEL)
    for row in rows:
        item = _travel_item(row)
        if item is not None and item.evidence == ref:
            fields = row["fields"]
            # Exact recorded trip fields, not fabricated provider or booking evidence.
            text = "\n".join(f"{key}: {fields[key]}" for key in ("starts", "ends", "booking") if key in fields)
            status = f"Current signed saved revision: {item.revision}. Earlier date/content unavailable; an edit is not itself a life change.\n"
            return OriginalEvidence(ref, item.title, status + (text or "No additional trip fields recorded."))
    return None


def _finance_original(link: Link, ref: EvidenceRef) -> OriginalEvidence | None:
    parts = ref.locator.split(" · ")
    if len(parts) != FINANCE_LOCATOR_PARTS or not _MONTH.fullmatch(parts[0]) or not _CURRENCY.fullmatch(parts[1]):
        return None
    month, currency = parts[:2]
    rows, _, _ = _finance_pages(link, month, currency, MAX_FINANCE_PAGES)
    for row in rows:
        item = _finance_item(row, month, currency)
        if item is not None and item.evidence == ref:
            text = "\n".join(f"{key}: {row[key]}" for key in ("date", "amount", "kind", "category", "payee") if key in row)
            return OriginalEvidence(ref, item.title, f"Currency: {currency}\n{text}")
    return None


def _record_original(link: Link, ref: EvidenceRef) -> OriginalEvidence | None:
    rows, _ = _record_pages(link, f"/v1/records/{ref.domain}")
    for row in rows:
        for item in _record_items(ref.domain, row) or []:
            if item.evidence == ref:
                text = "\n".join(f"{key}: {value}" for key, value in row["fields"].items())
                return OriginalEvidence(ref, item.title, f"Current signed saved revision: {item.revision}.\n" + (text or "No fields recorded."))
    return None


def _medication_original(link: Link, ref: EvidenceRef) -> OriginalEvidence | None:
    rows, _ = _medication_rows(link)
    for row in rows:
        item = _medication_item(row)
        if item is not None and item.evidence == ref:
            text = "\n".join(f"{key}: {row[key]}" for key in ("name", "recorded_at", "note") if key in row)
            return OriginalEvidence(ref, item.title, text)
    return None


def read(link: Link | None, ref: EvidenceRef, *, document: SelectedCitation | None = None) -> OriginalEvidence | None:
    """Re-read the exact signed record projection; no path lookup or cached content."""
    if link is None:
        return None
    if ref.domain in ("documents", "mail") and ref.kind == "original":
        return _document_original(link, ref, document)
    if ref.kind != "record_view":
        return None
    readers = {"finance": _finance_original, "travel": _travel_original, "photos": _photo_original, "health": _medication_original}
    readers |= dict.fromkeys(RECORD_DATES, _record_original)
    reader = readers.get(ref.domain)
    return reader(link, ref) if reader is not None else None
