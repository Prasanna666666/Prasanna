"""UC-007 Why Atlas believes it: for one citation of a finished answer, where in its source the cited passage is, which version of the source it is, and a short deterministic account of why the
answer rests on it (which cited passages and which of the answer's figures and dates support it, and what code checked). Computed by code from the stored source and the saved answer, never by a model.

Every source type answers the same three questions in the same shape:

* where: a page of a PDF, a paragraph of a Word document, a section of a text note, the text or the details of a message, or the named fields of a record (Finance, Calendar and the other record
  domains: the field NAMES from the policy's record schema, never a value);
* which version: the hash of the exact text the citation points into, and when that version was made (a file's modification time, a message's or a record's own date), when known;
* why: whether each cited passage still resolves exactly to that version (and its quote appears in it verbatim), and which of the answer's figures and numeric dates were found in it by code.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from kit.audit import supported_figure_labels

from .answer import NUMERIC_DATE
from .evidence import CitationError, SourceStore, StoredSource, check_citation
from .mail import body_runs
from .rules import load_rules

MAX_LISTED = 20  # figures or dates listed per passage
# UC-047: the summary of a message passage ends with this and the stored From header, so a reader can show the sender apart from the passage.
SENDER_MARKER = "Stored sender (From header of this message): "
MAX_SENDER = 200
MAX_SUMMARY = 2000  # the contract's limit for the summary
_FIELD = re.compile(r"[a-z][a-z_]{0,31}\Z")
RECORD_TITLE = "title"  # the record's title line (`record: ...`) is named `title`, like a field
RECORD_HEADERS = {"Subject": RECORD_TITLE, "Date": "date"}

PLACES = {
    "reviewed_scan": "the checked scan transcript of page {page}",
    "page": "page {page}",
    "paragraph": "paragraph {paragraph}",
    "section": "section {section}",
    "sheet_cell": "sheet {sheet}, cell {cell}",
}
FIXED_PLACES = {
    "message_text": "the text of the message",
    "message_details": "the details of the message (sender, date, subject)",
    "earlier_message": "an earlier message in the conversation",
    "attachment": "an attachment",
    "whole_source": "the source",
}
DATED_WORDS = {"file_modified": "as the file was on {dated}", "message_date": "the message dated {dated}", "record_date": "the record dated {dated}"}


def _record_domains() -> dict[str, list[str]]:
    return {name: list(spec["fields"]) for name, spec in load_rules().raw.get("records", {}).items()}


def _record_fields(ref: dict[str, Any], source: StoredSource, fields: Sequence[str]) -> list[str]:
    """The names of the record's lines the cited span touches, in the record's own order. Only names the policy's schema defines (and `title`, `date`) are ever returned, so no value can leak here."""
    start, end = ref["span"]["start"], ref["span"]["end"]
    body_start = source.parts.get("body", (0, len(source.text)))[0]
    out: list[str] = []
    at = 0
    for line in source.text.split("\n"):
        low, high = at, at + len(line)
        at = high + 1
        if high <= start or low >= end:
            continue
        name = line.split(":", 1)[0].strip()
        if low < body_start:  # the stored header lines of a record: its date and its title (the `From` line only names the domain)
            name = RECORD_HEADERS.get(name, "")
        name = RECORD_TITLE if name == "record" else name
        if (name in (RECORD_TITLE, "date") or name in fields) and _FIELD.match(name) and name not in out:
            out.append(name)
    return out


def _in_quoted_text(ref: dict[str, Any], source: StoredSource) -> bool:
    """UC-047: the cited span touches quoted or forwarded text of the stored body, which is not the stored sender's own."""
    if "body" not in source.parts:
        return False
    low, high = source.parts["body"]
    start, end = ref["span"]["start"], ref["span"]["end"]
    return any(quoted and low + first < end and low + last > start for first, last, quoted in body_runs(source.text[low:high]))


def _stored_sender(source: StoredSource) -> str:
    """The From header of a stored message, exactly as stored (cut when very long); empty for anything else. Never read from the body."""
    if source.source_type in _record_domains() or "headers" not in source.parts or "body" not in source.parts:
        return ""
    low, high = source.parts["headers"]
    line = source.text[low:high].split("\n", 1)[0]
    if not line.startswith("From:"):
        return ""
    return line[len("From:") :].strip()[:MAX_SENDER] or "not recorded"


def location(ref: dict[str, Any], source: StoredSource) -> dict[str, Any]:  # noqa: PLR0911 - one flat return per locator kind
    """Where the cited passage is, in the same shape for every source type."""
    domains = _record_domains()
    if source.source_type in domains:
        return {"kind": "record_fields", "fields": _record_fields(ref, source, domains[source.source_type])}
    locator = ref["locator"]
    kind = locator["kind"]
    if kind == "page":
        return {"kind": "reviewed_scan" if source.form == "reviewed_ocr" else "page", "page": locator["page"]}
    if kind == "block":
        return {"kind": "paragraph", "paragraph": locator["block"] + 1} if source.form == "docx" else {"kind": "section", "section": locator["block"] + 1}
    if kind == "message_part":
        part = locator["message_part"]
        if part == "body" and _in_quoted_text(ref, source):
            return {"kind": "earlier_message"}
        return {"kind": {"headers": "message_details", "thread": "earlier_message"}.get(part, "message_text")}
    if kind == "header_field":
        return {"kind": "message_details"}
    if kind == "attachment_part":
        return {"kind": "attachment", **({"page": locator["page"]} if "page" in locator else {})}
    if kind == "sheet_cell":
        return {"kind": "sheet_cell", "sheet": locator["sheet"] + 1, "cell": locator["cell"]}
    return {"kind": "whole_source"}


def version(source: StoredSource) -> dict[str, Any]:
    """Which version of the source: the hash of its stored text, and when that version was made, when known."""
    if source.source_type in _record_domains():
        kind = "record_date"
    elif source.parts:
        kind = "message_date"
    else:
        kind = "file_modified"
    if source.dated is None:
        return {"version_sha256": source.version_sha256, "dated_kind": "unknown"}
    return {"version_sha256": source.version_sha256, "dated_kind": kind, "dated": source.dated}


def _dates_in(answer: str, text: str) -> list[str]:
    return list(dict.fromkeys(d for d in NUMERIC_DATE.findall(answer) if d in text))[:MAX_LISTED]


def why(envelope: dict[str, Any], index: int, store: SourceStore) -> dict[str, Any]:
    """Why the answer rests on its citations: each cited passage, whether code still finds it exactly where and as it was cited, and which of the answer's figures and dates it states.
    Every cited source is read again here (under the same permission the caller has just checked), so a source that changed since the answer was made shows as not checked."""
    answer, citations = envelope["answer"], envelope["citations"]
    supports: list[dict[str, Any]] = []
    for position, citation in enumerate(citations):
        ref = citation["evidence"]
        try:
            text, checked = check_citation(citation, store), True
        except CitationError:
            text, checked = "", False
        supports.append({
            "citation": position, "source_type": ref["source_type"], "checked": checked,
            "figures": supported_figure_labels(answer, text)[:MAX_LISTED] if checked else [], "dates": _dates_in(answer, text) if checked else [],
        })  # fmt: skip
    verification = envelope["verification"]
    out = {
        "verification": verification["status"],
        "checked": supports[index]["checked"],
        "supports": supports,
        "cited_sources": len({c["evidence"]["source_id"] for c in citations}),
        "unproven_figures": list(verification["unproven_figures"]),
        "unproven_dates": list(verification["unproven_dates"]),
    }
    return out


def _listing(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def place_words(where: dict[str, Any]) -> str:
    """Describe where a record or field lives in words suitable for the owner."""
    kind = where["kind"]
    if kind == "record_fields":
        return f"the record's {_listing(where['fields'])}" if where["fields"] else "the record"
    if kind == "attachment" and "page" in where:
        return f"page {where['page']} of an attachment"
    return PLACES[kind].format(**where) if kind in PLACES else FIXED_PLACES[kind]


def summary(source_type: str, where: dict[str, Any], when: dict[str, Any], reasons: dict[str, Any], index: int) -> str:
    """The short account, in plain words and always built the same way from the same facts. No model writes any of it."""
    mine = reasons["supports"][index]
    dated = DATED_WORDS[when["dated_kind"]].format(dated=when["dated"]) if "dated" in when else "whose date Atlas does not know"
    parts = [f"This passage is from {place_words(where)} in your {source_type.replace('_', ' ')}, {dated}."]
    if mine["checked"]:
        parts.append("Atlas checked by code that this version is unchanged and the passage is exactly where the answer says.")
    else:
        parts.append("Atlas could not check this passage against the source again, so do not rely on it.")
    stated = [*mine["figures"], *mine["dates"]]
    parts.append(f"It states {_listing(stated)} from the answer." if stated else "It states none of the answer's figures or dates.")
    if MAX_LISTED in (len(mine["figures"]), len(mine["dates"])):
        parts.append(f"At most {MAX_LISTED} figures and {MAX_LISTED} dates are listed here; read the passage for any others.")
    others = len(reasons["supports"]) - 1
    if others:
        parts.append(f"The answer cites {others + 1} passages from {reasons['cited_sources']} source{'s' if reasons['cited_sources'] != 1 else ''}.")
    if reasons["unproven_figures"] or reasons["unproven_dates"]:
        parts.append("Some figures or dates in the answer were not found in any cited passage.")
    elif any(not passage["checked"] for passage in reasons["supports"]):
        parts.append("Atlas could not recheck every cited passage, so some support for this answer may no longer be valid.")
    elif reasons["verification"] == "verified":
        parts.append("Every figure and date in the answer was found in a cited passage.")
    return " ".join(parts)


def inspect(envelope: dict[str, Any], index: int, ref: dict[str, Any], store: SourceStore) -> dict[str, Any] | None:
    """Location, version and why for citation `index`, or None if its source cannot be read now."""
    source = store.get(ref["source_id"])
    if source is None or source.version_sha256 != ref["version_sha256"] or source.source_type != ref["source_type"]:
        return None
    where, when, reasons = location(ref, source), version(source), why(envelope, index, store)
    if not reasons["checked"]:
        return None
    text = summary(ref["source_type"], where, when, reasons, index)
    sender = _stored_sender(source)
    if sender:
        tail = f" {SENDER_MARKER}{sender}"
        text = text[: MAX_SUMMARY - len(tail)] + tail
    return {"location": where, "version": when, "why": {**reasons, "summary": text}}
