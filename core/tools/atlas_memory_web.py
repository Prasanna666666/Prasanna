"""The Memory page (UC-006, UC-007): what Atlas remembers, why it believes it, and the owner's correction.

It uses only the Core's signed, owner-only memory routes. A correction keeps the earlier value in the fact's history.
Search words and facts travel in POST bodies, never in the address bar.
"""

from __future__ import annotations

import html
import re
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

SEARCH, REMEMBER, CORRECT, SOURCE = "/v1/memory/search", "/v1/memory/remember", "/v1/memory/correct", "/v1/memory/source"
WHY = {
    "owner_statement": "You told Atlas this.",
    "owner_correction": "You corrected an earlier value.",
    "source": "Atlas took this from one of your sources.",
}


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _why(provenance: dict[str, Any]) -> str:
    reason = WHY.get(str(provenance.get("kind")), "The origin of this fact is not recorded.")
    where = [f"Source: {_e(provenance['source_id'])}." if provenance.get("source_id") else ""]
    where.append(f"Location: {_e(provenance['location'])}." if provenance.get("location") else "")
    return " ".join([reason, *[part for part in where if part]])


def _history(entries: list[dict[str, Any]]) -> str:
    if not entries:
        return ""
    rows = "".join(
        f"<li>Version {_e(old.get('version'))}: {_e(old.get('text'))} <span class='muted'>(replaced {_e(old.get('replaced_at'))}). "
        f"{_why(old.get('provenance') or {})}</span></li>"
        for old in entries
    )
    return f"<details><summary>Earlier values</summary><ol>{rows}</ol></details>"


def _record(item: dict[str, Any]) -> str:
    provenance = item.get("provenance") or {}
    hidden = f"<input type='hidden' name='memory_id' value='{_e(item.get('memory_id'))}'><input type='hidden' name='version' value='{_e(item.get('version'))}'>"
    source = ""
    if provenance.get("evidence"):
        source = f"<form method='post' action='/memory/source'>{hidden}<button class='btn ghost' type='submit'>Show the source</button></form>"
    topic = f"<p class='muted'>Topic: {_e(item['topic'])}</p>" if item.get("topic") else ""
    return (
        f"<section class='card'><p><strong>{_e(item.get('text'))}</strong></p>{topic}"
        f"<p class='muted'>Why Atlas believes this: {_why(provenance)} Confidence: {_e(item.get('confidence'))}. "
        f"Version {_e(item.get('version'))}, saved {_e(item.get('created_at'))}, last changed {_e(item.get('updated_at'))}.</p>"
        f"{source}{_history(item.get('history') or [])}"
        f"<form method='post' action='/memory/correct'>{hidden}"
        f"<p><label>Correct this<br><input name='text' size='60' maxlength='2000' required value='{_e(item.get('text'))}'></label></p>"
        "<p><button class='btn' type='submit'>Save correction</button></p></form></section>"
    )


def _preview(preview: dict[str, Any]) -> str:
    where = preview.get("location") or {}
    spot = ", ".join(f"{_e(key)} {_e(value)}" for key, value in where.items() if value not in (None, ""))
    cut = " (shortened)" if preview.get("truncated") else ""
    return (
        f"<section class='card' role='status'><h2>The source</h2><p class='muted'>{spot}{cut}</p>"
        f"<p style='white-space: pre-wrap'>{_e(preview.get('text'))}</p></section>"
    )


def page(post: Any, *, query: str = "", notice: str = "", preview: dict[str, Any] | None = None) -> bytes:
    """The page: a search box, the matching facts, and a form to remember a new one."""
    found = post(SEARCH, {"query": query, "settings_page": True}) if post is not None else None
    if found is None:
        facts = "<p role='alert'>Memory is unavailable: the Core is not connected.</p>"
    else:
        facts = "".join(_record(item) for item in found.get("items", [])) or "<p class='muted'>No saved facts match.</p>"
        if found.get("truncated"):
            facts += "<p class='muted'>More facts match. Search for a word to narrow the list.</p>"
    alert = f"<p class='card' role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    body = (
        "<div class='content-head'><h1>Memory</h1><p class='lead'>What Atlas remembers, why, and how to correct it.</p></div>"
        f"{alert}{_preview(preview) if preview else ''}"
        "<form method='post' action='/memory/search' class='card'><p><label>Find a saved fact "
        f"<input name='query' size='40' value='{_e(query)}'></label> <button class='btn ghost' type='submit'>Search</button></p></form>"
        f"{facts}"
        "<form method='post' action='/memory/remember' class='card'><h2>Remember a fact</h2>"
        "<p><label>Topic (a few words your questions will use)<br><input name='topic' size='40' maxlength='120' required></label></p>"
        "<p><label>Fact<br><input name='text' size='60' maxlength='2000' required></label></p>"
        "<p><button class='btn' type='submit'>Remember</button></p></form>"
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas memory</title><style>" + _CSS + "</style></head><body>" + open_shell("settings") + body + close_shell() + "</body></html>"
    ).encode()


def handle(path: str, form: dict[str, str], post: Any) -> bytes:
    """One form of the page. A refusal changes nothing and says so."""
    if post is None:
        return page(post)
    text = " ".join(form.get("text", "").split())
    if path == "/memory/search":
        return page(post, query=form.get("query", "")[:200])
    if path == "/memory/remember":
        body = {"text": text[:2000]}
        topic = " ".join(form.get("topic", "").split())
        if topic:
            body["topic"] = topic[:120]
        saved = post(REMEMBER, body) if text else None
        return page(post, notice="Saved." if saved else "Nothing was saved.")
    version = form.get("version", "")
    if not version.isdigit():
        return page(post, notice="That request was not valid, so nothing changed.")
    if path == "/memory/correct":
        changed = post(CORRECT, {"memory_id": form.get("memory_id", ""), "expected_version": int(version), "text": text[:2000]}) if text else None
        return page(post, notice="Correction saved." if changed else "Nothing changed: the value was the same or the fact has changed since you opened it.")
    preview = post(SOURCE, {"memory_id": form.get("memory_id", ""), "version": int(version)})
    return page(post, preview=preview, notice="" if preview else "The source could not be shown: it changed or is no longer allowed.")


def _words(text: object) -> set[str]:
    return set(re.findall(r"\w+(?:[:.,/-]\w+)*", str(text).casefold()))


def _fact(item: dict[str, Any], answer: str) -> str:
    """One saved fact beside an answer. A correction shows both values, and says so when the answer still states the old one."""
    history = item.get("history") or []
    if not history:
        return f"<li>{_e(item.get('text'))} <span class='muted'>(saved fact, {_e(item.get('updated_at'))})</span></li>"
    old = history[-1].get("text")
    row = f"<li>Your correction: <strong>{_e(item.get('text'))}</strong> <span class='muted'>({_e(item.get('updated_at'))})</span><br>Earlier value: {_e(old)}"
    if (_words(old) - _words(item.get("text"))) & _words(answer):
        row += (
            "<br><strong>Unresolved conflict:</strong> the answer above states the earlier value. Your source still says it; Atlas has not changed your source."
        )
    return row + "</li>"


def _with_history(post: Any, item: dict[str, Any]) -> dict[str, Any]:
    """The Core's preview never carries old values, so a corrected fact's history comes from the owner's own memory search."""
    if (item.get("provenance") or {}).get("kind") != "owner_correction" or not item.get("topic"):
        return item
    found = post(SEARCH, {"query": item["topic"], "settings_page": True})
    return next((full for full in (found or {}).get("items", []) if full.get("memory_id") == item.get("memory_id")), item)


def saved_facts(link: Any, task_id: str, answer: str = "") -> str:
    """The owner's saved facts that bear on one question, shown beside its answer so a correction is never silently ignored."""
    post = getattr(link, "post", None)
    found = post(SEARCH, {"query": "", "current_only": True, "context_preview": True, "task_id": task_id}) if post is not None else None
    items = (found or {}).get("items") or []
    if not items:
        return ""
    rows = "".join(_fact(_with_history(post, item), answer) for item in items[:5])
    return f"<aside class='card'><p><strong>Your saved facts about this</strong></p><ul>{rows}</ul><p><a href='/memory'>Review or correct</a></p></aside>"
