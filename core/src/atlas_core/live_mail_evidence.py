"""Live, owner-granted Gmail evidence shared by chat, pages and dashboards.

No mailbox index or attachment database is created. What was read for a question is kept in
bounded, expiring memory only, so a citation resolves to the exact text that was read without
asking the provider again; it is dropped when a grant changes or the sign-in ends. Attachment
text is exposed only under both the Mail and Mail Attachments grants and through the existing
quarantined attachment extractor.
"""

from __future__ import annotations

import hashlib
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

from .attachment_review import AttachmentRefused, bind_review_authority
from .documents import iso_utc, matched, question_terms
from .evidence import StoredSource
from .mail import Parsed, body_runs, source_id_for, to_epoch, useful_mail_facts
from .mail_attachment_facts import attachment_facts, extracted_attachment_entry
from .rules import load_rules

_PAGE_QUERY = "newer_than:30d"
_PAGE_MESSAGES = 8
_SOURCE_LIMIT = 256
_MESSAGE_LIMIT = 64
_SOURCE_SECONDS = 3600.0  # how long a citation of a live answer stays readable
_MESSAGE_SECONDS = 300.0  # how long a message already read, and a dashboard's mail facts, are reused
_PARTS_READ = 4  # the provider adapter reviews at most this many attachments of one message
_QUERY_BYTES = 160  # the provider adapter's limit for one search
_OPERATOR_WORDS = frozenset({"or", "and", "not", "around"})


def provider_query(query: str) -> str:
    """The question's content words joined by OR, in the order asked, within the provider's limit; "" when none are left.
    Gmail reads it as written; the adapter quotes it whole for Outlook's $search, where OR is an operator too."""
    asked = unicodedata.normalize("NFKC", query).lower()
    words = []
    for term in question_terms(query):
        word = "".join(char for char in term if not unicodedata.category(char).startswith("C") and char not in '"\\')
        if word and word not in _OPERATOR_WORDS:
            words.append(word)
    words.sort(key=lambda word: (asked.find(word) < 0, asked.find(word), word))  # as asked; added singular or plural forms last
    joined = ""
    for word in words:
        longer = f"{joined} OR {word}" if joined else word
        if len(longer.encode("utf-8", errors="surrogatepass")) <= _QUERY_BYTES:
            joined = longer
    return joined


@dataclass(frozen=True)
class _Kept:
    """Something read from a provider, with the authority it was read under."""

    owner: str
    provider: str
    link: int  # which sign-in it was read through
    grants: tuple[str | None, ...]
    expires: float
    value: Any


@dataclass
class _Read:
    """What the searches of one question actually reached, for its coverage."""

    searched: set[tuple[str, str]] = field(default_factory=set)
    failed: set[tuple[str, str]] = field(default_factory=set)
    limited: bool = False


@dataclass(frozen=True)
class _AttachmentSearch:
    owner: str
    provider: str
    ticket: str
    position: int
    message_id: str
    digest: str
    ticket_current: Callable[[], bool]


class LiveMailEvidence:
    """One provider-backed evidence path for chat retrieval and owner-facing page summaries."""

    def __init__(self, port: Any, clients: Any, access: Any, providers: tuple[str, ...], *, clock: Callable[[], float] = monotonic) -> None:
        self._port, self._clients, self._access, self._clock = port, clients, access, clock
        self._providers = tuple(p for p in providers if p in {"gmail", "outlook"})
        self._lock = threading.RLock()
        self._sources: dict[str, _Kept] = {}
        self._messages: dict[tuple[str, str, str], _Kept] = {}  # (operation, provider, message id)
        self._pages: dict[str, tuple[Any, float, dict[str, Any]]] = {}
        self._reads: dict[str, _Read] = {}

    def _owner(self) -> str | None:
        owner = self._clients.active_owner()
        return owner if isinstance(owner, str) and self._clients.is_owner(owner) else None

    def _owner_current(self, owner: str) -> Callable[[], bool]:
        return lambda: self._clients.is_owner(owner)

    def _mail_authority(self, owner: str) -> Callable[[], bool] | None:
        grant = self._access.grant_id(load_rules().mail_index_source)
        if grant is None:
            return None

        def current() -> bool:
            return self._owner_current(owner)() and self._access.retain_granted({load_rules().mail_index_source: grant}) == {load_rules().mail_index_source}

        return current

    def _attachment_authority(self, owner: str) -> Callable[[], bool]:
        return bind_review_authority(
            load_rules().mail_index_source,
            load_rules().attachment_type,
            self._access.grant_id,
            self._access.retain_granted,
            self._owner_current(owner),
        )

    def _request(
        self, owner: str, provider: str, operation: str, body: dict[str, Any], current: Callable[[], bool]
    ) -> tuple[dict[str, Any] | None, Callable[[], bool] | None]:
        if not current():
            return None, None
        try:
            result, valid = self._port.request(owner, provider, operation, body, current)
        except (OSError, ValueError, RecursionError):
            return None, None
        if valid is None or not current() or not valid():
            return None, None
        return result, valid

    def _grant_ids(self, source_type: str) -> tuple[str | None, ...]:
        rules = load_rules()
        mail = self._access.grant_id(rules.mail_index_source)
        return (mail, self._access.grant_id(rules.attachment_type)) if source_type == rules.attachment_type else (mail,)

    def _link(self, owner: str, provider: str) -> int | None:
        return self._port.link_stamp(owner, provider, self._owner_current(owner))

    def _keep(self, store: dict[Any, _Kept], key: Any, kept: _Kept, limit: int) -> None:
        with self._lock:
            store.pop(key, None)
            if len(store) >= limit:
                store.pop(next(iter(store)))
            store[key] = kept

    def _purge(self) -> None:
        """Drop everything expired, or read under a grant or sign-in that is no longer the current one."""
        rules, now = load_rules(), self._clock()
        with self._lock:
            stores: tuple[dict[Any, _Kept], ...] = (self._sources, self._messages)
            for store in stores:
                for key, kept in list(store.items()):
                    source_type = rules.attachment_type if len(kept.grants) > 1 else rules.mail_index_source
                    if now >= kept.expires or kept.grants != self._grant_ids(source_type) or kept.link != self._link(kept.owner, kept.provider):
                        del store[key]

    def _fresh_request(self, owner: str, provider: str, operation: str, ticket: str, position: int) -> tuple[str, str, str] | None:
        """The cache key of one message read; None when the ticket no longer names that position."""
        ids = self._port.message_ids(owner, provider, ticket)
        return (operation, provider, ids[position - 1]) if 0 < position <= len(ids) else None

    def _search(self, owner: str, provider: str, query: str, current: Callable[[], bool]) -> tuple[str, int, Callable[[], bool], bool] | None:
        result, valid = self._request(owner, provider, "search", {"query": query}, current)
        if result is None or valid is None:
            return None
        ticket, count = result.get("ticket"), result.get("count")
        if not isinstance(ticket, str) or type(count) is not int or count < 0:
            return None
        return ticket, min(count, _PAGE_MESSAGES), valid, bool(result.get("partial")) or count > _PAGE_MESSAGES

    def _preview(
        self, owner: str, provider: str, ticket: str, position: int, current: Callable[[], bool], ticket_current: Callable[[], bool]
    ) -> tuple[dict[str, Any], Callable[[], bool]] | None:
        if not current():
            return None
        key = self._fresh_request(owner, provider, "preview", ticket, position)
        with self._lock:
            kept = None if key is None else self._messages.get(key)
        if kept is not None and kept.owner == owner:
            return (kept.value, ticket_current) if ticket_current() else None
        link, grants = self._link(owner, provider), self._grant_ids(load_rules().mail_index_source)
        try:
            result, valid = self._port.evidence_preview(owner, provider, ticket, position, current)
        except (OSError, ValueError, RecursionError):
            return None
        if not current() or not valid():
            return None
        if not isinstance(result.get("message_id"), str) or not isinstance(result.get("original_sha256"), str) or not isinstance(result.get("text"), str):
            return None
        if key is not None and link is not None and key[2] == result["message_id"]:
            self._keep(self._messages, key, _Kept(owner, provider, link, grants, self._clock() + _MESSAGE_SECONDS, result), _MESSAGE_LIMIT)
        return result, valid

    def _attachments(
        self, owner: str, provider: str, ticket: str, position: int, digest: str, current: Callable[[], bool], ticket_current: Callable[[], bool]
    ) -> tuple[dict[str, Any], Callable[[], bool]] | None:
        if not current():
            return None
        key = self._fresh_request(owner, provider, "attachments", ticket, position)
        with self._lock:
            kept = None if key is None else self._messages.get(key)
        if kept is not None and kept.owner == owner and kept.value.get("original_sha256") == digest:
            result, valid = kept.value, ticket_current
            if not valid():
                return None
        else:
            link, grants = self._link(owner, provider), self._grant_ids(load_rules().attachment_type)
            body = {"ticket": ticket, "position": position, "original_sha256": digest, "all_parts": True}
            found, fence = self._request(owner, provider, "attachments", body, current)
            if found is None or fence is None or not isinstance(found.get("choices"), list):
                return None
            result, valid = found, fence
            if key is not None and link is not None:
                self._keep(self._messages, key, _Kept(owner, provider, link, grants, self._clock() + _MESSAGE_SECONDS, result), _MESSAGE_LIMIT)
        # The provider adapter deliberately bounds extraction. Never present the
        # reviewed subset as complete when additional MIME parts were omitted.
        omitted = result.get("omitted", 0)
        if type(omitted) is not int or omitted < 0 or omitted:
            return None
        return result, valid

    def _remember(self, owner: str, provider: str, link: int | None, source: StoredSource) -> None:
        if link is not None:
            kept = _Kept(owner, provider, link, self._grant_ids(source.source_type), self._clock() + _SOURCE_SECONDS, source)
            self._keep(self._sources, source.source_id, kept, _SOURCE_LIMIT)

    @staticmethod
    def _source_id(provider: str, message_id: str, digest: str, source_type: str, part: str | None) -> str:
        if source_type == load_rules().mail_index_source:
            return source_id_for(f"{provider}:{message_id}")
        identity = f"{provider}:{message_id}:{digest}:{part or ''}"
        return "att-" + hashlib.sha256(identity.encode()).hexdigest()[:32]

    @staticmethod
    def _message_source(provider: str, item: dict[str, Any]) -> tuple[StoredSource, Parsed]:
        message_id = item["message_id"]
        sender = item.get("sender") or "Not recorded"
        date = item.get("date") or "Not recorded"
        subject = item.get("subject") or "Not recorded"
        body = item["text"]
        try:
            sort_ts = to_epoch(date) if date != "Not recorded" else None
        except (ValueError, OverflowError, OSError):
            sort_ts, date = None, "Not recorded"
        parsed = Parsed(message_id, sender, date, subject, body, sort_ts)
        source_id = source_id_for(f"{provider}:{message_id}")
        source = StoredSource(
            source_id,
            load_rules().mail_index_source,
            parsed.text(),
            parts=parsed.parts(),
            sensitivity=load_rules().sensitivity_of(load_rules().mail_index_source),
            dated=iso_utc(sort_ts),
            title=subject,
        )
        return source, parsed

    @staticmethod
    def _passage(source: StoredSource, part: str | None, start: int, end: int) -> dict[str, Any]:
        return {
            "evidence": {
                "source_id": source.source_id,
                "source_type": source.source_type,
                "version_sha256": source.version_sha256,
                "locator": {"kind": "span_only"} if part is None else {"kind": "message_part", "message_part": part},
                "span": {"start": start, "end": end},
            },
            "text": source.text[start:end],
        }

    def _mail_passages(
        self, owner: str, provider: str, item: dict[str, Any], words: list[str], still_current: Callable[[], bool]
    ) -> list[tuple[float, dict[str, Any]]]:
        if not item["text"] or not still_current():
            return []
        source, parsed = self._message_source(provider, item)
        self._remember(owner, provider, self._link(owner, provider), source)
        body_start, body_end = parsed.parts()["body"]
        runs = body_runs(parsed.body)
        spans = [("headers", start, end, False) for start, end in parsed.header_spans()]
        spans.extend(("body", body_start + start, body_start + end, quoted) for start, end, quoted in runs)
        found: list[tuple[float, dict[str, Any]]] = []
        header_scores: list[float] = []
        body_added = False
        for part, start, end, quoted in spans:
            score = float(matched(words, source.text[start:end]))
            if score <= 0:
                continue
            passage = self._passage(source, part, start, end)
            if quoted:
                passage["attribution"] = "quoted"
            found.append((score, passage))
            if part == "headers":
                header_scores.append(score)
            else:
                body_added = True
        if header_scores and not body_added and body_end > body_start:
            passage = self._passage(source, "body", body_start, body_end)
            if runs and all(quoted for _, _, quoted in runs):
                passage["attribution"] = "quoted"
            found.append((max(header_scores), passage))
        return found

    def _attachment_passages(
        self, selected: _AttachmentSearch, words: list[str], current: Callable[[], bool], rules: Any
    ) -> list[tuple[float, dict[str, Any]]] | None:
        result = self._attachments(selected.owner, selected.provider, selected.ticket, selected.position, selected.digest, current, selected.ticket_current)
        if not current():
            return None
        read = self._reads.setdefault(rules.attachment_type, _Read())
        if result is None:
            read.failed.add((selected.provider, selected.message_id))
            return [] if current() and selected.ticket_current() else None
        attachments, valid = result
        if not valid() or not selected.ticket_current():
            return None
        found: list[tuple[float, dict[str, Any]]] = []
        read.searched.add((selected.provider, selected.message_id))
        unread = any(not isinstance(c, dict) or c.get("status") != "previewed" or c.get("partial") for c in attachments["choices"])
        read.limited = read.limited or unread or bool(attachments.get("blocked")) or len(attachments["choices"]) > _PARTS_READ
        for choice in attachments["choices"][:_PARTS_READ]:
            if not isinstance(choice, dict) or choice.get("status") != "previewed" or choice.get("partial") or not isinstance(choice.get("text"), str):
                continue
            text, part, name = choice["text"], choice.get("part"), choice.get("name")
            if not isinstance(part, str) or not isinstance(name, str) or not text or not valid() or not selected.ticket_current():
                continue
            source_id = self._source_id(selected.provider, selected.message_id, selected.digest, rules.attachment_type, part)
            source = StoredSource(
                source_id,
                rules.attachment_type,
                text,
                sensitivity=rules.sensitivity_of(rules.attachment_type),
                title=name,
            )
            self._remember(selected.owner, selected.provider, self._link(selected.owner, selected.provider), source)
            score = float(matched(words, text))
            if score > 0:
                found.append((score, self._passage(source, None, 0, len(text))))
        return found

    def _search_authority(self, source_type: str) -> tuple[str, Callable[[], bool]] | None:
        """The owner and the check that their permission still holds for this source; None when there is no such permission."""
        owner = self._owner()
        if owner is None:
            return None
        current = self._mail_authority(owner)
        if current is None:
            return None
        if source_type == load_rules().attachment_type:
            try:
                current = self._attachment_authority(owner)
            except AttachmentRefused:
                return None
        return owner, current

    def search(self, source_type: str, query: str) -> list[dict[str, Any]]:  # noqa: PLR0911, PLR0912 - fail-closed permission and provider boundaries
        """Search live provider mail or its separately authorised attachments for one chat query."""
        rules = load_rules()
        mail_type, attachment_type = rules.mail_index_source, rules.attachment_type
        if source_type not in {mail_type, attachment_type}:
            return []
        authority = self._search_authority(source_type)
        if authority is None:
            return []
        owner, current = authority
        words, asked = question_terms(query), provider_query(query)
        if not words or not asked:
            return []
        self._purge()
        read = self._reads.setdefault(source_type, _Read())
        passages: list[tuple[float, dict[str, Any]]] = []
        linked = [provider for provider in self._providers if self._link(owner, provider) is not None]
        if not linked:
            read.failed.add(("", "not_connected"))
        for provider in linked:
            selected = self._search(owner, provider, asked, current)
            if selected is None:
                if not current():
                    return []
                read.failed.add((provider, "search"))
                continue
            ticket, count, ticket_current, partial = selected
            read.limited = read.limited or partial
            for position in range(1, count + 1):
                if not current() or not ticket_current():
                    return []
                preview = self._preview(owner, provider, ticket, position, current, ticket_current)
                if preview is None:
                    if not current() or not ticket_current():
                        return []
                    read.failed.add((provider, f"{asked}:{position}"))
                    continue
                item, still_current = preview
                digest, message_id = item["original_sha256"], item["message_id"]
                if source_type == mail_type:
                    read.searched.add((provider, message_id))
                    passages.extend(self._mail_passages(owner, provider, item, words, still_current))
                    continue
                selected_attachment = _AttachmentSearch(owner, provider, ticket, position, message_id, digest, ticket_current)
                found = self._attachment_passages(selected_attachment, words, current, rules)
                if found is None:
                    return []
                passages.extend(found)
        passages.sort(key=lambda item: item[0], reverse=True)
        return [passage for _, passage in passages[:_PAGE_MESSAGES]] if current() else []

    def begin_reading(self) -> None:
        """A new question starts reading: its coverage says only what its own searches reached."""
        self._reads = {}

    def coverage(self, source_type: str) -> dict[str, Any]:
        """Content-free report of the latest question's mail reads, in the form the indexes use: searched, limited or failed."""
        read = self._reads.get(source_type)
        searched, failed = (0, 0) if read is None else (len(read.searched), len(read.failed))
        limited = read is None or read.limited
        return {
            "searched": searched,
            "total": searched + failed,
            "pending": 0,
            "failed": failed,
            "failed_reasons": {"unreadable": failed} if failed else {},
            "scan_complete": True,
            "paused": None,
            "coverage_limited": limited,
            "complete": not limited and not failed,
        }

    def get(self, source_id: str) -> StoredSource | None:
        """The text a citation was made from, only under the same grants, owner and sign-in it was read under. No network."""
        owner = self._owner()
        if owner is None:
            return None
        self._purge()
        with self._lock:
            kept = self._sources.get(source_id)
        if kept is None or kept.owner != owner:
            return None
        current = self._mail_authority(owner)
        if current is None:
            return None
        if kept.value.source_type == load_rules().attachment_type:
            try:
                current = self._attachment_authority(owner)
            except AttachmentRefused:
                return None
        return kept.value if current() else None

    def _page_key(self, owner: str, source_type: str) -> tuple[Any, ...]:
        return owner, self._grant_ids(source_type), tuple(self._link(owner, provider) for provider in self._providers)

    def _page(self, name: str, key: tuple[Any, ...]) -> dict[str, Any] | None:
        with self._lock:
            kept = self._pages.get(name)
            if kept is not None and kept[0] == key and self._clock() < kept[1]:
                return dict(kept[2])
            self._pages.pop(name, None)
            return None

    def _useful_of(self, owner: str, provider: str, selected: Any, cap: int, current: Callable[[], bool]) -> tuple[list[dict[str, Any]], bool] | None:
        """One provider's actionable facts and whether every message was read; None when permission ended on the way."""
        ticket, count, ticket_current, _partial = selected
        items: list[dict[str, Any]] = []
        whole = True
        for position in range(1, min(count, cap) + 1):
            if not current() or not ticket_current():
                return None
            preview = self._preview(owner, provider, ticket, position, current, ticket_current)
            if preview is None:
                if not current() or not ticket_current():
                    return None
                whole = False
                continue
            item, preview_current = preview
            if not preview_current() or not ticket_current():
                return None
            if not item["text"]:
                continue
            fact = useful_mail_facts(item["message_id"], item.get("sender"), item.get("date"), item.get("subject"), item["text"], provider=provider)
            if fact is not None:
                self._remember(owner, provider, self._link(owner, provider), self._message_source(provider, item)[0])
                items.append(fact)
        return items, whole

    def list_useful_mail(self, limit: int = 30) -> dict[str, Any]:  # noqa: PLR0911 - fail closed on grant changes
        """Live actionable mail facts using the same deterministic projection as the legacy MailIndex."""
        owner = self._owner()
        if owner is None:
            return {"state": "not_connected", "items": []}
        self._purge()
        cap = max(0, min(limit, 100))
        current = self._mail_authority(owner)
        if current is None or not current():
            return {"state": "not_connected", "items": []}
        key = self._page_key(owner, load_rules().mail_index_source)
        if (kept := self._page(f"mail:{cap}", key)) is not None:
            return kept
        items: list[dict[str, Any]] = []
        connected, whole = False, True
        for provider in self._providers:
            current = self._mail_authority(owner)
            if current is None:
                return {"state": "not_connected", "items": []}
            selected = self._search(owner, provider, _PAGE_QUERY, current)
            if selected is None:
                if not current():
                    return {"state": "not_connected", "items": []}
                whole = whole and self._link(owner, provider) is None
                continue
            connected = True
            found = self._useful_of(owner, provider, selected, cap, current)
            if found is None:
                return {"state": "not_connected", "items": []}
            items.extend(found[0])
            whole = whole and found[1]
        final_current = self._mail_authority(owner)
        if final_current is None or not final_current():
            return {"state": "not_connected", "items": []}
        result = {"state": "available" if connected else "not_connected", "items": items[:cap]}
        if connected and whole:  # a failed read is tried again, never remembered
            with self._lock:
                self._pages[f"mail:{cap}"] = (key, self._clock() + _MESSAGE_SECONDS, result)
        return dict(result)

    @staticmethod
    def _attachment_entries(choices: list[Any]) -> list[dict[str, Any]]:
        """Project only previewed, already-extracted parts into content-free fact inputs."""
        entries = []
        for choice in choices[:_PARTS_READ]:
            if (
                isinstance(choice, dict)
                and choice.get("status") == "previewed"
                and not choice.get("partial")
                and isinstance(choice.get("name"), str)
                and isinstance(choice.get("text"), str)
            ):
                name = choice["name"]
                suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
                entries.append(extracted_attachment_entry(name, suffix or "file", choice["text"]))
        return entries

    def _provider_attachment_facts(self, owner: str, provider: str, current: Callable[[], bool]) -> tuple[list[dict[str, Any]], bool, bool] | None:  # noqa: PLR0911 - fail closed on every authority boundary
        """One bounded result set as (facts, connected, every read worked); None means authority changed and the whole page must be withheld."""
        selected = self._search(owner, provider, _PAGE_QUERY, current)
        if selected is None:
            return ([], False, False) if current() else None
        ticket, count, ticket_current, _partial = selected
        facts: list[dict[str, Any]] = []
        whole = True
        for position in range(1, count + 1):
            if not current() or not ticket_current():
                return None
            preview = self._preview(owner, provider, ticket, position, current, ticket_current)
            if preview is None:
                if not current() or not ticket_current():
                    return None
                whole = False
                continue
            item, preview_current = preview
            if not preview_current() or not ticket_current():
                return None
            attachment_result = self._attachments(owner, provider, ticket, position, item["original_sha256"], current, ticket_current)
            if attachment_result is None:
                if not current() or not ticket_current():
                    return None
                whole = False
                continue
            attachments, attachment_current = attachment_result
            if not attachment_current() or not ticket_current():
                return None
            entries = self._attachment_entries(attachments["choices"])
            facts.extend(attachment_facts(entries, sender=item.get("sender") or "", sent=item.get("date") or ""))
        return (facts, True, whole) if current() else None

    def list_mail_attachments(self) -> dict[str, Any]:  # noqa: PLR0911 - fail closed on every authority boundary
        """Live, content-free attachment facts, read only under both current grants."""
        owner = self._owner()
        if owner is None:
            return {"state": "not_connected", "items": []}
        try:
            current = self._attachment_authority(owner)
        except AttachmentRefused:
            return {"state": "not_connected", "items": []}
        self._purge()
        if not current():
            return {"state": "not_connected", "items": []}
        key = self._page_key(owner, load_rules().attachment_type)
        if (kept := self._page("attachments", key)) is not None:
            return kept
        facts: list[dict[str, Any]] = []
        connected, whole = False, True
        for provider in self._providers:
            if not current():
                return {"state": "not_connected", "items": []}
            found = self._provider_attachment_facts(owner, provider, current)
            if found is None:
                return {"state": "not_connected", "items": []}
            provider_facts, provider_connected, provider_whole = found
            connected = connected or provider_connected
            whole = whole and (provider_whole or self._link(owner, provider) is None)
            facts.extend(provider_facts)
        if not current():
            return {"state": "not_connected", "items": []}
        result = {"state": "available" if connected else "not_connected", "items": facts[:200]}
        if connected and whole:
            with self._lock:
                self._pages["attachments"] = (key, self._clock() + _MESSAGE_SECONDS, result)
        return dict(result)
