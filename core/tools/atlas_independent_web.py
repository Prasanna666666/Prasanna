"""Contextual owner workspaces, reached only after the website's normal session checks."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import atlas_briefing_web as briefing
import atlas_decision_evidence as evidence
import atlas_decision_web as decision
import atlas_emergency_web as emergency
import atlas_life_rewind_sources as rewind_sources
import atlas_life_rewind_web as rewind
import atlas_memory_web as memory
import atlas_news_web as news
import atlas_travel_research_web as travel_research
import atlas_trip_packet_web as trip_packet

from atlas_core.photo_folder import DOMAIN as PHOTO_DOMAIN
from atlas_core.photo_folder import find_entry
from atlas_core.photo_index import file_record
from atlas_core.photo_timeline import timeline as photo_timeline

MAX_ORIGINAL_BYTES = 64 * 1024 * 1024
REVEAL = "/v1/evidence/reveal-file"
RECORD_DOCUMENT = "/v1/record-document"
INLINE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}


def _rewind_page(handler: Any, path: str, query: dict[str, list[str]]) -> bytes:
    values = {key: items[0][:256] for key, items in query.items() if items}
    link = handler.site.core_link
    document = evidence.SelectedCitation.from_fields(values.get("task", ""), values.get("n", ""), values.get("version", ""))

    def load(domains, first, second):
        return rewind_sources.load(link, domains, first, second, document=document)

    if path == rewind.SOURCE_ROUTE:
        return rewind.source_page_for_selection(values, load, lambda ref: rewind_sources.read(link, ref, document=document))
    return rewind.page(values, load)


def _bytes_of(path: Path) -> bytes | None:
    """A regular file read without following a link at its name, or None when it is missing or larger than the bound."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(MAX_ORIGINAL_BYTES + 1)
    except OSError:
        return None
    return data if len(data) <= MAX_ORIGINAL_BYTES else None


def _photo_file(folder: Path, ref: Any) -> tuple[Path, str] | None:
    """The file in the website's photo folder whose saved-metadata row is exactly the record the owner chose (same place, date, kind and content), with its content digest."""
    entry = find_entry(folder, lambda record_id: "p" + hashlib.sha256(record_id.encode()).hexdigest()[:24] == ref.source_id)
    if entry is None:
        return None
    record = file_record(entry, PHOTO_DOMAIN)
    rows = [] if record is None else photo_timeline([record], PHOTO_DOMAIN, datetime.now(UTC), {})["latest"]
    row = rows[0] if rows else None
    if row and hashlib.sha256(json.dumps(row, ensure_ascii=True, sort_keys=True).encode()).hexdigest() == ref.version:
        return entry.path, record.fields.get("content_sha256", "")
    return None


def _attached_original(site: Any, ref: Any) -> tuple[str, bytes] | None:
    """The document the owner attached to a transaction or trip, only while its bytes are the version that was attached."""
    if site.core_link is None:
        return None
    found = site.core_link.post(RECORD_DOCUMENT, {"action": "open", "domain": ref.domain, "record_id": ref.source_id})
    if not found or found.get("state") != "open":
        return None
    path = Path(str(found.get("path")))
    data = _bytes_of(path)
    return None if data is None or hashlib.sha256(data).hexdigest() != found.get("version_sha256") else (path.name, data)


def _attach(site: Any, form: dict[str, Any]) -> bytes:
    body: dict[str, Any] = {name: str(form.get(name, ""))[:128] for name in ("action", "domain", "record_id")}
    if body["action"] == "attach":
        citation = evidence.SelectedCitation.from_fields(str(form.get("task", "")), str(form.get("n", "")), str(form.get("version", "")))
        if citation is None:
            return rewind.attach_result(None)
        body |= {"task_id": citation.task_id, "citation_index": citation.index, "expected_version": citation.version}
    found = None if site.core_link is None else site.core_link.post(RECORD_DOCUMENT, body)
    return rewind.attach_result(str(found.get("state")) if found else None)


def _stored_original(site: Any, ref: Any, document: Any) -> tuple[str, bytes] | None:
    """(file name, bytes) of the original behind one permitted item: a document only while its bytes are the cited version."""
    if ref.domain == "photos":
        found = _photo_file(site.photos, ref)
        if found is None:
            return None
        path, digest = found
        data = _bytes_of(path)
        return None if data is None or hashlib.sha256(data).hexdigest() != digest else (path.name, data)
    if ref.domain in rewind.ATTACHED_DOMAINS:
        return _attached_original(site, ref)
    if ref.domain != "documents" or document is None or site.core_link is None:
        return None
    found = site.core_link.post(REVEAL, {"task_id": document.task_id, "citation_index": document.index, "expected_version": document.version})
    if not found or not isinstance(found.get("path"), str):
        return None
    path = Path(found["path"])
    data = _bytes_of(path)
    return None if data is None or hashlib.sha256(data).hexdigest() != ref.version else (path.name, data)


def _rewind_file(handler: Any, query: dict[str, list[str]]) -> None:
    values = {key: items[0][:256] for key, items in query.items() if items}
    link = handler.site.core_link
    document = evidence.SelectedCitation.from_fields(values.get("task", ""), values.get("n", ""), values.get("version", ""))
    original = rewind.original_for_selection(
        values,
        lambda domains, first, second: rewind_sources.load(link, domains, first, second, document=document),
        lambda ref: rewind_sources.read(link, ref, document=document),
    )
    stored = None if original is None else _stored_original(handler.site, original.ref, document)
    if stored is None:
        return handler._send(200, rewind.file_unavailable())
    name, data = stored
    kind = INLINE_TYPES.get(Path(name).suffix.lower())
    safe = "".join(c if c.isascii() and (c.isalnum() or c in "._- ") else "_" for c in name)[:120] or "original"
    disposition = f'{"inline" if kind else "attachment"}; filename="{safe}"'
    handler._send(200, data, kind or "application/octet-stream", {"Content-Disposition": disposition})


def get(handler: Any, path: str, query: dict[str, list[str]]) -> bool:
    """Route a GET request for the independent pages, returning True when it was handled."""
    if path == decision.PATH:
        selection = evidence.SelectedCitation.from_fields(query.get("task", [""])[0], query.get("n", [""])[0], query.get("version", [""])[0])
        supplied = any(key in query for key in ("task", "n", "version"))
        catalogue = evidence.selected(handler.site.core_link, selection) if supplied else evidence.Catalogue(())
        draft, note = None, ""
        if "prepare" in query and not supplied:  # UC-063: the comparison Today's lead offers, from the record as it is now
            draft, note = briefing.prepared_decision(handler.site.core_link, query["prepare"][0][:32], datetime.now().astimezone().date())
        handler._send(200, decision.page(draft or None, evidence=catalogue.evidence, notice=catalogue.notice, picked_keys=catalogue.picked_keys, prepared=note))
    elif path == emergency.ROUTE:
        reply = emergency.page()
        handler._send(reply.status, reply.body, reply.kind, reply.headers)
    elif path == trip_packet.ROUTE:
        reply = trip_packet.page(handler.site.core_link, query.get("trip", [""])[0])
        handler._send(reply.status, reply.body, reply.kind, reply.headers)
    elif path == news.ROUTE:
        handler._send(200, news.page(handler.site.core_link, datetime.now().astimezone().date(), query.get("topic", [""])[0][:80]))
    elif path == rewind.FILE_ROUTE:
        _rewind_file(handler, query)
    elif path in (rewind.ROUTE, rewind.SOURCE_ROUTE):
        handler._send(200, _rewind_page(handler, path, query))
    else:
        return False
    return True


def _today_post(handler: Any, path: str, read_form) -> bool:
    """UC-063: dismiss, snooze, mute or restore on Today, or have the local model prepare one item's next step."""
    try:
        form = read_form(handler, 1024)
    except ValueError:
        handler._send(400, b"The form is not valid.", "text/plain")
        return True
    today = datetime.now().astimezone().date()
    where = briefing.TODAY_PATH
    if path == briefing.STEP_PATH:
        task_id = briefing.start_step(handler.site.core_link, form.get("ref", ""), today)
        where += "?" + urlencode({"step": task_id}) if task_id else ""
    elif not briefing.choose(handler.site.core_link, form, today):
        handler._send(200, briefing.choice_failed())
        return True
    handler._send(303, b"", "text/plain", {"Location": where})
    return True


def post(handler: Any, path: str, read_form) -> bool:  # noqa: PLR0911, PLR0912, PLR0915 - one explicit bounded workspace route per branch
    """Route a POST request for the independent pages, returning True when it was handled."""
    if path in (briefing.CHOICE_PATH, briefing.STEP_PATH):
        return _today_post(handler, path, read_form)
    if path == rewind.ATTACH_ROUTE:
        try:
            form = read_form(handler, 4 * 1024)
        except ValueError:
            handler._send(400, b"The attach form is not valid.", "text/plain")
            return True
        handler._send(200, _attach(handler.site, form))
        return True
    if path in travel_research.POSTS:
        try:
            form = read_form(handler, 16 * 1024)
        except ValueError:
            handler._send(400, b"The research form is not valid.", "text/plain")
            return True
        selected = travel_research.research if path == travel_research.RESEARCH else travel_research.compare_quotes
        handler._send(200, selected(handler.site.core_link, form))
        return True
    if path in trip_packet.POSTS:
        try:
            form = read_form(handler, trip_packet.MAX_FORM)
        except ValueError:
            handler._send(400, b"The packet form is too large or not valid.", "text/plain")
            return True
        reply = trip_packet.handle(path, form, handler.site.core_link, handler.site.trip_packet, datetime.now().astimezone())
        handler._send(reply.status, reply.body, reply.kind, reply.headers)
        return True
    if path not in emergency.POSTS and path not in (decision.PATH, decision.REMEMBER_PATH, news.PREVIEW):
        return False
    limit = emergency.MAX_FORM if path in emergency.POSTS else news.MAX_FORM if path == news.PREVIEW else 32 * 1024
    try:
        form = read_form(handler, limit)
    except ValueError:
        handler._send(400, b"The workspace form is too large or not valid.", "text/plain")
        return True
    if path == decision.PATH:
        form = evidence.remove_from_fields(form)
        catalogue = evidence.from_fields(handler.site.core_link, form)
        # UC-056: any unavailable selected source withholds every figure until the owner reviews or removes it.
        handler._send(200, decision.page(form, catalogue.evidence, catalogue.notice, picked_keys=catalogue.picked_keys, figures=not catalogue.unavailable))
    elif path == decision.REMEMBER_PATH:
        # Keep the exact owner-reviewed comparison fields separate from the owner-note fields.
        draft = {key.removeprefix("review_"): value for key, value in form.items() if key.startswith("review_")}
        draft.update(text=form.get("text", ""), expires=form.get("expires", ""))
        catalogue = evidence.from_fields(handler.site.core_link, draft)
        try:
            choice = decision.request_from_form(draft, catalogue.evidence)
        except ValueError:
            choice = None
        if catalogue.unavailable or choice is None:
            notice = "Nothing was saved. Review the changed or unavailable comparison sources before saving your decision."
            handler._send(200, decision.page(draft, catalogue.evidence, notice, picked_keys=catalogue.picked_keys, figures=not catalogue.unavailable))
        else:
            body = {"text": draft["text"], "expires": draft["expires"], "topic": choice.title, "category": "life_context", "confidence": "confirmed"}
            handler._send(200, memory.handle("/memory/remember", body, handler._core_poster(), handler._fetch()))
    elif path == news.PREVIEW:
        handler._send(200, news.preview(handler.site.core_link, datetime.now().astimezone().date(), form))
    else:
        reply = emergency.handle(path, form, handler.site.emergency)
        handler._send(reply.status, reply.body, reply.kind, reply.headers)
    return True
