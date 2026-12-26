"""Contextual owner workspaces, reached only after the website's normal session checks."""

from __future__ import annotations

from datetime import datetime
from typing import Any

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


def _rewind_page(handler: Any, path: str, query: dict[str, list[str]]) -> bytes:
    values = {key: items[0][:256] for key, items in query.items() if items}
    link = handler.site.core_link
    document = evidence.SelectedCitation.from_fields(values.get("task", ""), values.get("n", ""), values.get("version", ""))

    def load(domains, first, second):
        return rewind_sources.load(link, domains, first, second, document=document)

    if path == rewind.SOURCE_ROUTE:
        return rewind.source_page_for_selection(values, load, lambda ref: rewind_sources.read(link, ref, document=document))
    return rewind.page(values, load)


def get(handler: Any, path: str, query: dict[str, list[str]]) -> bool:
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
    elif path in (rewind.ROUTE, rewind.SOURCE_ROUTE):
        handler._send(200, _rewind_page(handler, path, query))
    else:
        return False
    return True


def post(handler: Any, path: str, read_form) -> bool:  # noqa: PLR0911, PLR0912 - one explicit bounded workspace route per branch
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
