"""Ephemeral proof for explicitly reviewed originals and one explicitly authorized private domain."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .attachment_answer import MAX_QUESTION, _check_reviewed_text, _pair_part, _passages, _PrivateAttachment
from .errors import CoreError
from .evidence import CitationError, SourceStore, StoredSource, check_citation
from .gate import ContextBuilder, GatedRetrieval, ModelGateway, ModelUnavailable, Retriever, SourceLabels, generate_authorized_context
from .policy import PURPOSE, PermitToken, PolicyEngine, PolicyViolation
from .rules import Rules, load_rules

_MAX_CANDIDATES = 8
_MAX_REVIEWED_MAIL_BYTES = 12_000
_MAX_PER_SOURCE = 2


class _JoinedSources:
    def __init__(
        self,
        picked: _PrivateAttachment,
        domain: str,
        store: SourceStore,
        policy: PolicyEngine,
        token: PermitToken,
        clock: Callable[[], datetime],
        *,
        document: _PrivateAttachment | None = None,
    ) -> None:
        self.domain, self.store = domain, store
        self.originals = (picked,) if document is None else (picked, document)
        self.policy, self.token, self.clock = policy, token, clock
        self.ids: set[str] = set()
        self.candidates_left_out = False  # set when the search found more passages than it may read

    def permitted(self) -> bool:
        """Return whether every original source is still permitted by its authority at the current time."""
        now = self.clock()
        return (
            all(item.authority() for item in self.originals)
            and self.token.allows(self.domain, now)
            and self.policy.revalidate(self.token, now)[0] == {self.domain}
        )

    def get(self, source_id: str) -> StoredSource | None:
        """Return the stored source with this identifier from the originals, or None when none matches."""
        for item in self.originals:
            if source_id == item.source.source_id:
                return item.get(source_id)
        if source_id not in self.ids or not self.permitted():
            return None
        source = self.store.get(source_id)
        return source if source is not None and source.source_type == self.domain and self.permitted() else None

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
        """Return the grants for a source type, granting the reviewed domain only while it is permitted."""
        if source_type == self.domain and self.permitted():
            grant, ceiling = self.token.grants[self.domain]
            # Mirror only the still-current real grant, never a new or broader grant.
            return [{"grant_id": grant, "purpose": PURPOSE, "expires_at": self.token.expires_at.isoformat(), "revoked": False, "max_sensitivity": ceiling}]
        return [grant for item in self.originals for grant in item.grants_for(source_type)]

    def bounded(self, retriever: Retriever) -> Retriever:
        """Wrap a retriever so that it is limited to this reviewed domain."""
        return _ExplicitDomainRetriever(self, retriever)


@dataclass(frozen=True)
class _ExplicitDomainRetriever:
    joined: _JoinedSources
    underlying: Retriever

    def result_limit(self, source_type: str) -> int | None:
        """PRD-Q09: the most this bounded search returns, so the gate reports a search that hit it. None when the underlying search has no limit."""
        limit = getattr(self.underlying, "result_limit", None)
        if callable(limit):
            limit = limit(source_type)
        return None if limit is None else min(limit, _MAX_CANDIDATES)

    def search(self, source_type: str, query: str) -> Iterable[dict[str, Any]]:
        """Search the reviewed domain for a query, refusing other source types or when the domain is not permitted."""
        if source_type != self.joined.domain or not self.joined.permitted():
            raise PolicyViolation("passage_not_permitted")
        records = (p for p in self.underlying.search(source_type, query) if not p.get("derived"))  # the owner's own records, never a worked-out total
        for index, p in enumerate(records):
            if index == _MAX_CANDIDATES:  # one more passage exists than may be read: counted, not silently dropped
                self.joined.candidates_left_out = True
                break
            if not self.joined.permitted() or p["evidence"]["source_type"] != source_type:
                raise PolicyViolation("passage_not_permitted")
            source_id = p["evidence"]["source_id"]
            if any(source_id == item.source.source_id for item in self.joined.originals):
                raise PolicyViolation("passage_not_permitted")
            self.joined.ids.add(source_id)
            yield p


@dataclass(frozen=True)
class ReviewedDocument:
    """A reviewed document: its text and the digest of that text."""

    text: str
    digest: str


@dataclass(frozen=True)
class ReviewedDomainRequest:
    """A request against the reviewed domain: its text, its digest and the question asked."""

    text: str
    digest: str
    question: str
    domain: str
    grant_id: str
    document: ReviewedDocument | None = None


@dataclass(frozen=True)
class ReviewedDomainAsk:
    """Answers a question from the reviewed domain, using the source store, the policy engine and the retriever."""

    store: SourceStore
    policy: PolicyEngine
    retriever: Retriever
    model: ModelGateway
    clock: Callable[[], datetime]

    def answer(
        self,
        request: ReviewedDomainRequest,
        owner_current: Callable[[], bool],
        *,
        provider_message: bool = False,
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Only the mail port can supply a verified MIME snapshot; local files must match the excerpt digest."""
        if provider_message:
            if not request.text.strip() or len(request.text.encode("utf-8")) > _MAX_REVIEWED_MAIL_BYTES:
                raise CoreError("invalid_request")
        else:
            _check_reviewed_text(request.text, request.digest)
        if request.document is not None:
            if not provider_message:
                raise CoreError("invalid_request")
            _check_reviewed_text(request.document.text, request.document.digest)
        query = request.question.strip()
        rules = load_rules()
        if not rules.is_restricted(request.domain) or not 1 <= len(query) <= MAX_QUESTION or not query.isprintable():
            raise CoreError("invalid_request")
        _, token = self.policy.decide((request.domain,), self.clock())
        if token is None or token.grants[request.domain][0] != request.grant_id or not owner_current():
            raise CoreError("source_denied")
        kind = rules.mail_index_source if provider_message else rules.document_index_source
        picked = _pair_part(request.text, "reviewed-" + uuid.uuid4().hex, kind, owner_current, rules)
        document = (
            None
            if request.document is None
            else _pair_part(
                request.document.text,
                "reviewed-" + uuid.uuid4().hex,
                rules.document_index_source,
                owner_current,
                rules,
            )
        )
        joined = _JoinedSources(picked, request.domain, self.store, self.policy, token, self.clock, document=document)
        labels, policy = SourceLabels(joined, rules), PolicyEngine(joined, rules)
        try:
            return self._generate(request, query, joined, labels, policy, rules)
        except PolicyViolation:
            raise CoreError("source_denied") from None
        except ModelUnavailable:
            raise CoreError("model_unavailable") from None

    @staticmethod
    def _unread_count(report: dict[str, Any], joined: _JoinedSources, domain: Any, passages: list[Any], context: Any) -> int:
        """PRD-Q09: sections and records the model was never given, counted with the quotes not shown."""
        found = [len(item.source.blocks) for item in joined.originals] + [len(domain.passages)]
        unread = sum(max(0, count - _MAX_PER_SOURCE) for count in found) + len(passages) - len(context.passages)
        return unread + int(joined.candidates_left_out)

    @staticmethod
    def _still_allowed(joined: _JoinedSources, combined: Any, context: Any, labels: SourceLabels, moment: datetime) -> bool:
        return (
            joined.permitted()
            and all(
                combined.allows_item(p["evidence"]["source_type"], label, moment)
                for p, label in zip(context.passages, labels.exact_batch(context.passages), strict=True)
            )
            and joined.permitted()
        )

    @staticmethod
    def _gathered_passages(joined: _JoinedSources, domain: Any, query: str) -> list[Any]:
        return [p for item in joined.originals for p in _passages(item.source, query)[:_MAX_PER_SOURCE]] + domain.passages[:_MAX_PER_SOURCE]

    def _generate(
        self, request: ReviewedDomainRequest, query: str, joined: _JoinedSources, labels: SourceLabels, policy: PolicyEngine, rules: Rules
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        kinds = (*[item.source.source_type for item in joined.originals], request.domain)
        now = self.clock()
        _, combined = policy.decide(kinds, now)
        if combined is None or combined.permitted != frozenset(kinds):
            raise PolicyViolation("passage_not_permitted")
        domain = GatedRetrieval(labels).fetch(combined, joined.bounded(self.retriever), query, now, policy, self.clock, only=request.domain)
        passages = self._gathered_passages(joined, domain, query)
        context = ContextBuilder(labels, rules).build(combined, query, passages, self.clock())
        # PRD-Q09: a search that returned its full limit may have left records unread; the reply says so whether or not a quote was verified.
        cut = {"search_limit_reached": True} if domain.capped_types or joined.candidates_left_out else {}
        if {p["evidence"]["source_type"] for p in context.passages} != set(kinds):
            return _report(request, (), rules.document_index_source) | cut, joined.permitted
        draft = generate_authorized_context(self.model, labels, policy, combined, context, self.clock)
        report = _report(request, _checked(draft.citations, context.passages, joined), rules.document_index_source)
        if report["status"] == "verified_quotes":
            # PRD-Q09: sections and records the model was never given are counted with the quotes not shown, never dropped silently.
            unread = self._unread_count(report, joined, domain, passages, context)
            if unread:
                report["left_out"] = report.get("left_out", 0) + unread

        def current() -> bool:
            return self._still_allowed(joined, combined, context, labels, self.clock())

        if not current():
            raise PolicyViolation("passage_not_permitted")
        return report | cut, current


def _checked(
    citations: Sequence[dict[str, Any]],
    passages: Sequence[dict[str, Any]],
    sources: SourceStore,
) -> list[dict[str, Any]]:
    """Ignore generated prose. Every returned quote must match a supplied span in one current original."""
    validated = []
    try:
        for cite in citations:
            ref, quote = cite["evidence"], cite["quote"]
            if not isinstance(quote, str) or not quote.strip() or not any(p["evidence"] == ref for p in passages):
                return []
            check_citation(cite, sources)
            validated.append({"evidence": ref, "quote": quote})
    except (CitationError, KeyError, TypeError):
        return []
    return validated


def _sort_citations(
    request: ReviewedDomainRequest, citations: Sequence[dict[str, Any]], document_kind: str
) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """Split cited quotes into file quotes (picked), reviewed-document quotes and domain citations, each without repeats."""
    picked: list[str] = []
    document: list[str] = []
    domain: list[dict[str, Any]] = []
    for cite in citations:
        quote, kind = cite["quote"], cite["evidence"]["source_type"]
        if kind == request.domain:
            item = {"evidence": cite["evidence"], "quote": quote}
            if item not in domain:
                domain.append(item)
        elif request.document is not None and kind == document_kind:
            if quote not in document:
                document.append(quote)
        elif quote not in picked:
            picked.append(quote)
    return picked, document, domain


def _report(request: ReviewedDomainRequest, citations: Sequence[dict[str, Any]], document_kind: str) -> dict[str, Any]:
    picked, document, domain = _sort_citations(request, citations, document_kind)
    all_verified = bool(picked and domain and (request.document is None or document))
    left_out = (
        sum(max(0, len(items) - _MAX_PER_SOURCE) for items in (picked, domain, document)) if all_verified else 0
    )  # quotes beyond the shown limit: counted, never silent
    result: dict[str, Any] = {
        "status": "verified_quotes" if all_verified else "not_verified",
        "original_sha256": request.digest,
        "domain": request.domain,
        "file_quotes": picked[:_MAX_PER_SOURCE] if all_verified else [],
        "domain_citations": domain[:_MAX_PER_SOURCE] if all_verified else [],
    }
    if request.document is not None:
        result.update(document_sha256=request.document.digest, document_quotes=document[:_MAX_PER_SOURCE] if all_verified else [])
    if left_out:
        result["left_out"] = left_out
    return result
