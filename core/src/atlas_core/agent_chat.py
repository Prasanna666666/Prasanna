"""The chat agent: the model reads the owner's question, decides which lookups to run on the Core's fetch, reads the results, and
answers with citations. Only the model's JSON decisions are acted on; every citation must name an item a lookup actually returned,
otherwise the answer is refused and the raw results are shown instead. With no model, the same results are shown with no written answer."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

MAX_STEPS = 4  # lookups plus the answer; a budget the owner can see (PRD-4-14)
MAX_TEXT = 600  # characters of each passage handed back to the model

Fetch = Callable[[str, Mapping[str, Any] | None], dict[str, Any]]
Ask = Callable[[str], str]  # the model port: prompt in, model text out; the gate binds it to a permitted context


def _instructions() -> str:
    return (
        "You answer the owner's question using only the lookup results you are given. "
        'Reply with one JSON object: {"action":"fetch","query":"...","filters":{}} to look something up, '
        'or {"action":"answer","text":"...","cite":["source_id", ...]} when you can answer. '
        "Cite only source_id values that appeared in the results. If the results do not answer it, say so."
    )


def _digest(reply: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for hit in reply.get("results", []):
        items.append(
            {
                "source_id": hit.get("source_id"),
                "source_type": hit.get("source_type"),
                "title": hit.get("title"),
                "when": hit.get("when"),
                "text": (hit.get("text") or "")[:MAX_TEXT],
            }
        )
    return items


def _parse(text: str) -> dict[str, Any] | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def answer(question: str, *, fetch: Fetch, ask: Ask | None) -> dict[str, Any]:
    """Run the chat for one question. Returns {"state", "text", "citations", "lookups", "results"}; state is one of
    answered, refused_uncited, no_model, budget_exhausted, model_error."""
    if ask is None:
        reply = fetch(question, None)
        return {"state": "no_model", "text": None, "citations": [], "lookups": [{"query": question, "filters": None}], "results": _digest(reply)}

    seen: dict[str, dict[str, Any]] = {}
    lookups: list[dict[str, Any]] = []
    transcript = [_instructions(), f"Question: {question}"]
    for _ in range(MAX_STEPS):
        try:
            decision = _parse(ask("\n".join(transcript)))
        except (RuntimeError, OSError):  # the model port failing is reported, never shown as an answer
            return {"state": "model_error", "text": None, "citations": [], "lookups": lookups, "results": list(seen.values())}
        if decision is None:
            transcript.append("Your last reply was not a JSON object. Reply with one JSON object.")
            continue
        if decision.get("action") == "fetch" and isinstance(decision.get("query"), str):
            filters = decision.get("filters") if isinstance(decision.get("filters"), dict) else None
            reply = fetch(decision["query"], filters)
            lookups.append({"query": decision["query"], "filters": filters})
            digest = _digest(reply)
            for item in digest:
                seen[str(item["source_id"])] = item
            transcript.append("Lookup results: " + json.dumps(digest, ensure_ascii=False))
            continue
        if decision.get("action") == "answer" and isinstance(decision.get("text"), str):
            cited = decision.get("cite") if isinstance(decision.get("cite"), list) else []
            if not cited or any(str(c) not in seen for c in cited):
                return {"state": "refused_uncited", "text": None, "citations": [], "lookups": lookups, "results": list(seen.values())}
            return {"state": "answered", "text": decision["text"], "citations": [str(c) for c in cited], "lookups": lookups, "results": list(seen.values())}
        transcript.append("Unknown action. Reply with a fetch or an answer.")
    return {"state": "budget_exhausted", "text": None, "citations": [], "lookups": lookups, "results": list(seen.values())}
