"""Live, owner-granted Gmail evidence shared by chat, pages and dashboards.

No mailbox index or attachment database is created. Search tickets and source references
are memory-only; citation resolution re-reads the exact provider message and checks its
original digest. Attachment text is exposed only under both the Mail and Mail Attachments
grants and through the existing quarantined attachment extractor.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .attachment_review import AttachmentRefused, bind_review_authority
from .documents import iso_utc, matched, question_terms
from .evidence import StoredSource
from .mail import Parsed, body_runs, source_id_for, to_epoch, useful_mail_facts
from .mail_attachment_facts import attachment_facts, extracted_attachment_entry
from .rules import load_rules

_PAGE_QUERY = "newer_than:30d"
_PAGE_MESSAGES = 8
_CACHE_LIMIT = 256


@dataclass(frozen=True)
class _Reference:
    provider: str
    query: str
    original_sha256: str
    source_type: str
    message_id: str
    part: str | None = None
    title: str | None = None


@dataclass(frozen=True)
class _AttachmentSearch:
    owner: str
    provider: str
    ticket: Any
    position: int
    digest: str
    message_id: str
    query: str
    current: Callable[[], bool]
    ticket_current: Callable[[], bool]
    words: list[str]


class LiveMailEvidence:
    """One provider-backed evidence path for chat retrieval and owner-facing page summaries."""

    def __init__(self, port: Any, clients: Any, access: Any, providers: tuple[str, ...]) -> None:
        self._port, self._clients, self._access = port, clients, access
        self._providers = tuple(p for p in providers if p in {"gmail", "outlook"})
        self._lock = threading.RLock()
        self._references: dict[str, _Reference] = {}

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

    def _search(self, owner: str, provider: str, query: str, current: Callable[[], bool]) -> tuple[str, int, Callable[[], bool]] | None:
        result, valid = self._request(owner, provider, "search", {"query": query}, current)
        if result is None or valid is None:
            return None
        ticket, count = result.get("ticket"), result.get("count")
        if not isinstance(ticket, str) or type(count) is not int or count < 0:
            return None
        return ticket, min(count, _PAGE_MESSAGES), valid

    def _preview(self, owner: str, provider: str, ticket: str, position: int, current: Callable[[], bool]) -> tuple[dict[str, Any], Callable[[], bool]] | None:
        if not current():
            return None
        try:
            result, valid = self._port.evidence_preview(owner, provider, ticket, position, current)
        except (OSError, ValueError, RecursionError):
            return None
        if not current() or not valid():
            return None
        if not isinstance(result.get("message_id"), str) or not isinstance(result.get("original_sha256"), str) or not isinstance(result.get("text"), str):
            return None
        return result, valid

    def _attachments(
        self, owner: str, provider: str, ticket: str, position: int, digest: str, current: Callable[[], bool]
    ) -> tuple[dict[str, Any], Callable[[], bool]] | None:
        result, valid = self._request(
            owner,
            provider,
            "attachments",
            {"ticket": ticket, "position": position, "original_sha256": digest, "all_parts": True},
            current,
        )
        return (result, valid) if result is not None and valid is not None and isinstance(result.get("choices"), list) else None

    def _remember(self, source_id: str, reference: _Reference) -> None:
        with self._lock:
            if source_id not in self._references and len(self._references) >= _CACHE_LIMIT:
                self._references.pop(next(iter(self._references)))
            self._references[source_id] = reference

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
    def _passage(source: StoredSource, part: str, start: int, end: int) -> dict[str, Any]:
        return {
            "evidence": {
                "source_id": source.source_id,
                "source_type": source.source_type,
                "version_sha256": source.version_sha256,
                "locator": {"kind": "message_part", "message_part": part},
                "span": {"start": start, "end": end},
            },
            "text": source.text[start:end],
        }

    def _mail_passages(
        self,
        provider: str,
        query: str,
        item: dict[str, Any],
        still_current: Callable[[], bool],
        words: list[str],
    ) -> list[tuple[float, dict[str, Any]]]:
        if not item["text"] or not still_current():
            return []
        source, parsed = self._message_source(provider, item)
        self._remember(
            source.source_id,
            _Reference(provider, query, item["original_sha256"], load_rules().mail_index_source, item["message_id"], title=parsed.subject),
        )
        body_start, body_end = parsed.parts()["body"]
        runs = body_runs(parsed.body)
        spans = [("headers", start, end, False) for start, end in parsed.header_spans()]
        spans.extend(("body", body_start + start, body_start + end, quoted) for start, end, quoted in runs)
        found: list[tuple[float, dict[str, Any]]] = []
        header_scores: list[float] = []
        body_added = False
        for part, start, end, quoted in spans:
            score = matched(words, source.text[start:end])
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

    def _attachment_passages(self, search: _AttachmentSearch) -> list[tuple[float, dict[str, Any]]] | None:
        attachment_type = load_rules().attachment_type
        result = self._attachments(search.owner, search.provider, search.ticket, search.position, search.digest, search.current)
        if not search.current() or (result is None and not search.ticket_current()):
            return None
        if result is None:
            return []
        attachments, attachment_current = result
        if not attachment_current():
            return None
        found: list[tuple[float, dict[str, Any]]] = []
        for choice in attachments["choices"][:4]:
            if not isinstance(choice, dict) or choice.get("status") != "previewed" or choice.get("partial"):
                continue
            text = choice.get("text")
            part, name = choice.get("part"), choice.get("name")
            if not isinstance(text, str) or not isinstance(part, str) or not isinstance(name, str):
                continue
            if not text or not attachment_current():
                continue
            source_id = self._source_id(search.provider, search.message_id, search.digest, attachment_type, part)
            source = StoredSource(
                source_id,
                attachment_type,
                text,
                parts={"attachment": (0, len(text))},
                sensitivity=load_rules().sensitivity_of(attachment_type),
                title=name,
            )
            self._remember(
                source_id,
                _Reference(search.provider, search.query, search.digest, attachment_type, search.message_id, part, name),
            )
            score = matched(search.words, text)
            if score > 0:
                found.append((score, self._passage(source, "attachment", 0, len(text))))
        return found

    def _search_provider(
        self,
        owner: str,
        provider: str,
        source_type: str,
        query: str,
        current: Callable[[], bool],
        words: list[str],
    ) -> list[tuple[float, dict[str, Any]]] | None:
        selected = self._search(owner, provider, query, current)
        if selected is None:
            return [] if current() else None
        ticket, count, ticket_current = selected
        found: list[tuple[float, dict[str, Any]]] = []
        for position in range(1, count + 1):
            if not current() or not ticket_current():
                return None
            preview = self._preview(owner, provider, ticket, position, current)
            if preview is None:
                if not current() or not ticket_current():
                    return None
                continue
            item, still_current = preview
            if source_type == load_rules().mail_index_source:
                found.extend(self._mail_passages(provider, query, item, still_current, words))
                continue
            attachment = self._attachment_passages(
                _AttachmentSearch(
                    owner,
                    provider,
                    ticket,
                    position,
                    item["original_sha256"],
                    item["message_id"],
                    query,
                    current,
                    ticket_current,
                    words,
                )
            )
            if attachment is None:
                return None
            found.extend(attachment)
        return found

    def _search_setup(self, source_type: str, query: str) -> tuple[str, Callable[[], bool], list[str]] | None:
        rules = load_rules()
        if source_type not in {rules.mail_index_source, rules.attachment_type}:
            return None
        owner = self._owner()
        if owner is None:
            return None
        current = self._mail_authority(owner)
        if current is None:
            return None
        if source_type == rules.attachment_type:
            try:
                current = self._attachment_authority(owner)
            except AttachmentRefused:
                return None
        words = question_terms(query)
        return (owner, current, words) if words else None

    def search(self, source_type: str, query: str) -> list[dict[str, Any]]:
        """Search live provider mail or its separately authorised attachments for one chat query."""
        prepared = self._search_setup(source_type, query)
        if prepared is None:
            return []
        owner, current, words = prepared
        passages: list[tuple[float, dict[str, Any]]] = []
        for provider in self._providers:
            found = self._search_provider(owner, provider, source_type, query, current, words)
            if found is None:
                return []
            passages.extend(found)
        passages.sort(key=lambda item: item[0], reverse=True)
        return [passage for _, passage in passages[:_PAGE_MESSAGES]] if current() else []

    def get(self, source_id: str) -> StoredSource | None:  # noqa: C901, PLR0911, PLR0912 - every early return withholds stale citations
        """Resolve one citation against a freshly fetched, byte-identical provider original."""
        with self._lock:
            reference = self._references.get(source_id)
        if reference is None:
            return None
        owner = self._owner()
        if owner is None:
            return None
        current = self._mail_authority(owner)
        if current is None:
            return None
        if reference.source_type == load_rules().attachment_type:
            try:
                current = self._attachment_authority(owner)
            except AttachmentRefused:
                return None
        selected = self._search(owner, reference.provider, reference.query, current)
        if selected is None:
            return None
        ticket, count, ticket_current = selected
        for position in range(1, count + 1):
            if not current() or not ticket_current():
                return None
            preview = self._preview(owner, reference.provider, ticket, position, current)
            if preview is None:
                continue
            item, still_current = preview
            if item["message_id"] != reference.message_id or item["original_sha256"] != reference.original_sha256:
                continue
            if reference.source_type == load_rules().mail_index_source:
                if not item["text"] or not still_current():
                    return None
                source, _ = self._message_source(reference.provider, item)
                return source if source.source_id == source_id else None
            attachment_result = self._attachments(owner, reference.provider, ticket, position, reference.original_sha256, current)
            if attachment_result is None:
                return None
            attachments, attachment_current = attachment_result
            if not attachment_current():
                return None
            for choice in attachments["choices"][:4]:
                if (
                    isinstance(choice, dict)
                    and choice.get("part") == reference.part
                    and choice.get("status") == "previewed"
                    and not choice.get("partial")
                    and isinstance(choice.get("text"), str)
                ):
                    text = choice["text"]
                    if attachment_current():
                        return StoredSource(
                            source_id,
                            reference.source_type,
                            text,
                            parts={"attachment": (0, len(text))},
                            sensitivity=load_rules().sensitivity_of(reference.source_type),
                            title=reference.title,
                        )
            return None
        return None

    def list_useful_mail(self, limit: int = 30) -> dict[str, Any]:  # noqa: PLR0911, PLR0912 - fail closed on grant changes
        """Live actionable mail facts using the same deterministic projection as the legacy MailIndex."""
        owner = self._owner()
        if owner is None:
            return {"state": "not_connected", "items": []}
        items: list[dict[str, Any]] = []
        connected = False
        cap = max(0, min(limit, 100))
        for provider in self._providers:
            current = self._mail_authority(owner)
            if current is None:
                return {"state": "not_connected", "items": []}
            selected = self._search(owner, provider, _PAGE_QUERY, current)
            if selected is None:
                if not current():
                    return {"state": "not_connected", "items": []}
                continue
            connected = True
            ticket, count, ticket_current = selected
            for position in range(1, min(count, cap) + 1):
                if not current() or not ticket_current():
                    return {"state": "not_connected", "items": []}
                preview = self._preview(owner, provider, ticket, position, current)
                if preview is None:
                    if not current() or not ticket_current():
                        return {"state": "not_connected", "items": []}
                    continue
                item, preview_current = preview
                if not preview_current() or not ticket_current():
                    return {"state": "not_connected", "items": []}
                if not item["text"]:
                    continue
                fact = useful_mail_facts(item["message_id"], item.get("sender"), item.get("date"), item.get("subject"), item["text"], provider=provider)
                if fact is not None:
                    self._remember(
                        fact["source_id"],
                        _Reference(
                            provider, _PAGE_QUERY, item["original_sha256"], load_rules().mail_index_source, item["message_id"], title=item.get("subject")
                        ),
                    )
                    items.append(fact)
        final_current = self._mail_authority(owner)
        if final_current is None or not final_current():
            return {"state": "not_connected", "items": []}
        return {"state": "available" if connected else "not_connected", "items": items[:cap]}

    @staticmethod
    def _attachment_entries(choices: list[Any]) -> list[dict[str, Any]]:
        """Project only previewed, already-extracted parts into content-free fact inputs."""
        entries = []
        for choice in choices[:4]:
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

    def _provider_attachment_facts(self, owner: str, provider: str, current: Callable[[], bool]) -> tuple[list[dict[str, Any]], bool] | None:  # noqa: PLR0911 - fail closed on every authority boundary
        """Read one bounded provider result set; None means authority changed and the whole page must be withheld."""
        selected = self._search(owner, provider, _PAGE_QUERY, current)
        if selected is None:
            return ([], False) if current() else None
        ticket, count, ticket_current = selected
        facts: list[dict[str, Any]] = []
        for position in range(1, count + 1):
            if not current() or not ticket_current():
                return None
            preview = self._preview(owner, provider, ticket, position, current)
            if preview is None:
                if not current() or not ticket_current():
                    return None
                continue
            item, preview_current = preview
            if not preview_current() or not ticket_current():
                return None
            attachment_result = self._attachments(owner, provider, ticket, position, item["original_sha256"], current)
            if attachment_result is None:
                if not current() or not ticket_current():
                    return None
                continue
            attachments, attachment_current = attachment_result
            if not attachment_current() or not ticket_current():
                return None
            entries = self._attachment_entries(attachments["choices"])
            facts.extend(attachment_facts(entries, sender=item.get("sender") or "", sent=item.get("date") or ""))
        return (facts, True) if current() else None

    def list_mail_attachments(self) -> dict[str, Any]:
        """Live, content-free attachment facts, read only under both current grants."""
        owner = self._owner()
        if owner is None:
            return {"state": "not_connected", "items": []}
        try:
            current = self._attachment_authority(owner)
        except AttachmentRefused:
            return {"state": "not_connected", "items": []}
        facts: list[dict[str, Any]] = []
        connected = False
        for provider in self._providers:
            if not current():
                return {"state": "not_connected", "items": []}
            found = self._provider_attachment_facts(owner, provider, current)
            if found is None:
                return {"state": "not_connected", "items": []}
            provider_facts, provider_connected = found
            connected = connected or provider_connected
            facts.extend(provider_facts)
        return {"state": "available" if connected else "not_connected", "items": facts[:200]} if current() else {"state": "not_connected", "items": []}
