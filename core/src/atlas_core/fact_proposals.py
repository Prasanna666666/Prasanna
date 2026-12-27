"""PRD-P05: Atlas proposes one fact from the owner's feedback on an answer. Nothing is saved until the owner accepts it.

* **Only the owner's words.** The local model may only point at words in the feedback; the exact-quote check returns text that is really there, so a proposal can never
  hold an invented figure, date or name. Without a model, or when it points at nothing, the owner's own words are offered as written.
* **Held in memory only.** A proposal waits in this process for 30 minutes. It is not written to a file, not logged and not used for any answer.
* **The owner's decision is the save.** Accepting saves exactly the text the owner sent back, once. It may correct a saved fact that the answer used, at the version
  the answer used, instead of adding a second fact. Declining forgets the proposal.
* **A stale answer is refused.** When a fact the answer used has been corrected since (its current version is not the one the answer used), the feedback on that
  answer is refused as a conflict: nothing is proposed, and the owner is told to ask again so the answer is re-reviewed.
* **Nothing is clipped.** Quoted words longer than MAX_TEXT are not cut short; the owner's own words are offered instead, and the proposal says so.
* **No silent rewrite.** The owner's words are kept exactly, including the spacing inside them. Spaces at the start or end of the owner's feedback or of the
  text they accept are refused as invalid, never trimmed. The model's quoted span is trimmed at its ends only, and must still be exact words of the feedback.
* **The reason and the answer are kept.** An accepted fact or correction records the answer it came from and why its words were offered (PRD-P05).
* **Never from a temporary chat** (UC-059), and only for the owner's own question.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from .errors import CoreError

QUESTION = "Which words state a lasting preference, decision or fact about the owner that Atlas should remember? Quote only those words."
WAIT = timedelta(minutes=30)
MAX_WAITING = 20
MAX_TEXT = 2000


class ProposalMemory(Protocol):
    """Store of fact proposals and their memory entries, read and written by memory ID."""

    def get(self, memory_id: str) -> dict[str, Any]:
        """Return the memory entry with the given ID."""
        ...

    def remember(  # noqa: PLR0913 - the owner-check port joins the existing keyword-only write arguments
        self,
        text: str,
        *,
        expires_at: str | None = None,
        topic: str | None = None,
        category: str | None = None,
        from_feedback: bool = False,
        from_answer: str | None = None,
        reason: str | None = None,
        owner_active: Callable[[], bool],
    ) -> dict[str, Any]:
        """Store a memory entry with its kind, text, revision and owner check."""
        ...

    def correct(
        self,
        memory_id: str,
        expected_version: int,
        text: str,
        *,
        from_feedback: bool = False,
        from_answer: str | None = None,
        reason: str | None = None,
        owner_active: Callable[[], bool],
    ) -> dict[str, Any]:
        """Correct a remembered fact by writing a new version of the entry."""
        ...


@dataclass(frozen=True)
class _Waiting:
    client: str
    until: datetime
    facts: dict[str, int]  # the saved facts that answer used, at the version offered for correction
    answer: str  # the finished answer the feedback was about (its provenance)
    reason: str  # why the offered text is what it is


class FactProposals:
    """Service that proposes facts from owner feedback and settles them against memory."""

    def __init__(
        self,
        memory: ProposalMemory,
        *,
        quotes: Callable[[str, str, str, Callable[[], bool]], dict[str, Any]],
        used_facts: Callable[[str, str], list[tuple[str, int]]],
        clock: Callable[[], datetime],
    ) -> None:
        self._memory, self._quotes, self._used_facts, self._clock = memory, quotes, used_facts, clock
        self._waiting: dict[str, _Waiting] = {}
        self._lock = threading.Lock()

    def _pointed_at(self, feedback: str, owner_active: Callable[[], bool]) -> tuple[str, str]:
        """The words of the feedback the local model points at, exactly as the owner wrote them (whitespace included); with the reason it is empty."""
        try:
            reply = self._quotes(feedback, hashlib.sha256(feedback.encode()).hexdigest(), QUESTION, owner_active)
        except CoreError as refused:
            if refused.code != "model_unavailable":
                raise
            return "", "model_unavailable"
        quotes = [quote.strip() for quote in reply["quotes"]]
        quotes = [quote for quote in quotes if quote and quote in feedback]
        if not quotes:
            return "", "no_quote_in_feedback"
        pointed = "; ".join(dict.fromkeys(quotes))
        if len(pointed) > MAX_TEXT:  # too long to offer whole: the owner's own words are offered instead, not a cut-off part
            return "", "quote_over_limit"
        return pointed, "model_pointed_at_words"

    def propose(self, client: str, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Turn the owner feedback into a fact proposal, checking the owner is active."""
        feedback = body["feedback"]
        if not feedback.strip() or feedback != feedback.strip():  # the owner's words are kept exactly: spaces at the ends are refused, not trimmed
            raise CoreError("invalid_request")
        used = self._used_facts(body["task_id"], client)  # also refuses a temporary chat and another client's question
        facts = []
        for memory_id, answered in used:
            try:
                current = self._memory.get(memory_id)
            except CoreError:
                continue  # deleted or expired since the answer
            if current["version"] != answered:
                raise CoreError("conflict", body["task_id"])  # the answer is stale: a fact it used was corrected since; ask again to re-review it
            facts.append(current)
        pointed, reason = self._pointed_at(feedback, owner_active)
        now = self._clock()
        proposal_id = "fact-" + secrets.token_hex(16)
        with self._lock:
            live = [(key, item) for key, item in self._waiting.items() if item.until > now]
            kept = live[-(MAX_WAITING - 1) :]
            dropped = len(live) - len(kept)  # the cap: the oldest waiting proposal makes room, and the owner is told
            self._waiting = dict(kept)
            self._waiting[proposal_id] = _Waiting(
                client, now + WAIT, {fact["memory_id"]: fact["version"] for fact in facts}, body["task_id"], reason
            )  # the version the answer used
        return {
            "proposal_id": proposal_id,
            "text": pointed or feedback,
            "chosen_by": "local_model" if pointed else "your_words",
            "reason": reason,
            "from_answer": body["task_id"],
            "may_correct": [{"memory_id": fact["memory_id"], "version": fact["version"], "text": fact["text"]} for fact in facts],
            "expires_at": (now + WAIT).isoformat(),
            "earlier_dropped": dropped,
            "waiting_limit": MAX_WAITING,
        }

    def settle(self, client: str, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Taken once. A refused save puts the proposal back, so the owner can fix the text and try again."""
        proposal_id = body["proposal_id"]
        with self._lock:
            held = self._waiting.get(proposal_id)
            if held is None or held.client != client or held.until <= self._clock():
                raise CoreError("not_found")
            del self._waiting[proposal_id]
        if body["decision"] == "decline":
            return {"status": "declined"}
        try:
            saved = self._save(held, body, owner_active)
            return {"status": "saved", "memory": saved, "from_answer": held.answer, "reason": held.reason}
        except CoreError:
            with self._lock:
                self._waiting[proposal_id] = held
            raise

    def _save(self, held: _Waiting, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        if "text" not in body or body["text"] != body["text"].strip():  # exact text, or an explicit refusal: never trimmed here
            raise CoreError("invalid_request")
        corrects = body.get("corrects")
        if corrects is None:
            return self._memory.remember(
                body["text"],
                topic=body.get("topic"),
                category=body.get("category"),
                expires_at=body.get("expires_at"),
                from_feedback=True,
                from_answer=held.answer,
                reason=held.reason,
                owner_active=owner_active,
            )
        if corrects not in held.facts:
            raise CoreError("not_found")
        return self._memory.correct(
            corrects,
            held.facts[corrects],
            body["text"],
            from_feedback=True,
            from_answer=held.answer,
            reason=held.reason,
            owner_active=owner_active,
        )


class ProposalPort(Protocol):
    """What the API needs for facts proposed from feedback (implemented by `FactProposals`)."""

    def propose(self, client: str, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Propose a fact for a client from the request body, after checking the owner is active."""
        ...

    def settle(self, client: str, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Settle a proposed fact for a client from the request body, after checking the owner is active."""
        ...
