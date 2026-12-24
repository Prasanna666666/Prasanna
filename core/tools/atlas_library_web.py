"""Document search through the Core's library route (API 1.1, POST /v1/library/search, scope "documents").

The Core answers only for documents the launcher gave it (`--documents-source documents=FOLDER`). The page shows what the Core
says, including coverage: a search that has not read every document is labelled as partial, never as complete. Nothing is
rendered unless the Core answered; `None` means the caller should fall back to the local search of the same folder.

The Documents page (`/documents`) is the record browser over the same chosen folder: collections, one selected record with its original
text beside facts found in that text by fixed patterns, and "Ask about this". Files are read only while the documents source is allowed;
a collection is a saved list of names and never moves or changes a file.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import atlas_cache_box as cache_box
import atlas_chat_web as chat_web
from atlas_shell import close_shell, open_shell
from atlas_style import CSS

LIBRARY_PATH = "/v1/library/search"
SCOPE = ["documents"]
STATES = {
    "results": "Matching passages from your documents.",
    "no_results": "No matches in your documents.",
    "partial": "Some documents are not searched yet, so there may be more matches.",
    "partial_no_results": "No matches yet, but some documents are not searched yet.",
    "denied": "The Core did not allow this search.",
}


def search(post: Callable[[str, dict[str, Any]], dict[str, Any] | None], query: str) -> dict[str, Any] | None:
    """The Core's answer for the query, or None if the Core did not answer or returned something not understood."""
    reply = post(LIBRARY_PATH, {"query": query, "scope": SCOPE})
    if not isinstance(reply, dict) or reply.get("state") not in STATES or reply.get("state") == "denied":
        return None  # a denied search (no owner grant yet) is not an answer: the caller searches the folder itself
    return reply


def render(query: str, reply: dict[str, Any]) -> str:
    """HTML for a Core answer: its state, its passages with their source, and its coverage."""
    state = reply["state"]
    items = "".join(
        f"<li><strong>{html.escape(str(r.get('title', '')))}</strong> ({html.escape(str(r.get('locator_kind', '')))})<br>"
        f"{html.escape(str(r.get('excerpt', '')))}</li>"
        for r in reply.get("results", [])
    )
    coverage = "".join(
        f"<li>{html.escape(str(c.get('source_type', '')))}: {int(c.get('searched', 0))} of {int(c.get('total', 0))} read"
        f"{'' if c.get('complete') else ' (not complete)'}</li>"
        for c in reply.get("coverage", [])
    )
    return (
        f"<h2>Results for “{html.escape(query)}”</h2><p role='status'>{html.escape(STATES[state])}</p>"
        + (f"<ul>{items}</ul>" if items else "")
        + (f"<h3>Coverage</h3><ul>{coverage}</ul>" if coverage else "")
    )


ROUTE = "/documents"
COLLECTION_PATH = "/documents/collection"
COLLECTIONS_FILE = (".atlas-cache", "collections.json")  # collection name -> document names
MAX_NAME = 40
MAX_SELECTION_BYTES = 256 * 1024  # a multi-select form names many files
MAX_FACTS = 12
FACTS = (
    ("Date", re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4})\b")),
    ("Amount", re.compile(r"(?:EUR|USD|GBP|INR|€|£|\$|₹) ?\d[\d.,]*\d|(?:EUR|USD|GBP|INR|€|£|\$|₹) ?\d")),
    ("Email address", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
)


def _e(value: object) -> str:
    return html.escape(str(value))


def _collections_path(folder: Path) -> Path:
    path = Path(folder).joinpath(*COLLECTIONS_FILE)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Atlas's own data folder is a link, so collections were not read or written.")
    return path


def collections(folder: Path) -> dict[str, list[str]]:
    data = cache_box.load_json(_collections_path(folder), "collections")  # SEC-06: sealed; empty when no key is active
    return data if isinstance(data, dict) else {}


def collection_post(site: Any, form: dict[str, str]) -> str:
    """Add the selected document to a collection or take it out. Returns where to go next."""
    name, file, action = form.get("collection", "").strip(), form.get("file", ""), form.get("action", "")
    back = {"f": file}
    try:
        if not site.folder_unchanged() or file not in site.files():
            raise ValueError("That document is not in your documents folder.")
        if not 0 < len(name) <= MAX_NAME or not name.isprintable() or action not in ("add", "remove"):
            raise ValueError(f"Give a collection name of 1 to {MAX_NAME} characters.")
        with site.lock:
            saved = collections(site.docs)
            members = set(saved.get(name, []))
            members = members | {file} if action == "add" else members - {file}
            if members:
                saved[name] = sorted(members)
                back["c"] = name if action == "add" else ""
            else:
                saved.pop(name, None)
            cache_box.save_json(_collections_path(site.docs), "collections", saved)
    except cache_box.CacheLocked:
        back["notice"] = "Collections cannot be saved: the website's Keychain key is not available."
    except ValueError as error:
        back["notice"] = str(error)[:200]
    except OSError:
        back["notice"] = "The collection could not be saved."
    return ROUTE + "?" + urlencode(back)


def key_facts(text: str) -> list[tuple[str, str, int]]:
    """(kind, the exact text found, line number). Found by fixed patterns, never written by a model and never converted."""
    found: list[tuple[str, str, int]] = []
    lines = text.splitlines()
    for kind, pattern in FACTS:
        hits = [(kind, match.group(0), number) for number, line in enumerate(lines, 1) for match in pattern.finditer(line)]
        found.extend(hits[:MAX_FACTS])
    return found


def _record(site: Any, name: str, saved: dict[str, list[str]]) -> str:
    try:
        text, digest = chat_web.document_text(site.docs, name)
        info = (Path(site.docs) / name).stat()
    except (ValueError, OSError) as error:
        reason = str(error) if isinstance(error, ValueError) else "The file could not be read."
        return f"<section class='card'><h2>{_e(name)}</h2><p role='alert'>{_e(reason)}</p></section>"
    facts = "".join(f"<li><strong>{_e(k)}:</strong> {_e(v)} <small>(line {n})</small></li>" for k, v, n in key_facts(text))
    modified = datetime.fromtimestamp(info.st_mtime, UTC).date().isoformat()
    inside = [c for c, members in saved.items() if name in members]
    return (
        f"<h2>{_e(name)}</h2><p><a class='btn' href='/home?{_e(urlencode({'file': name}))}'>Ask about this</a></p>"
        "<div style='display:flex;flex-wrap:wrap;gap:12px'>"
        "<section class='card' style='flex:2 1 320px;min-width:0'><h3>Original text</h3>"
        f"<pre style='white-space:pre-wrap;overflow-wrap:anywhere;max-height:60vh;overflow:auto'>{_e(text)}</pre></section>"
        "<section class='card' style='flex:1 1 220px'><h3>Key facts</h3>"
        f"<p>Type: {_e(Path(name).suffix.lower())}<br>Size: {info.st_size} bytes<br>Modified: {modified}<br>Version: {digest[:12]}</p>"
        f"<ul>{facts or '<li>No date, amount or email address was found in the text.</li>'}</ul>"
        f"<p>In collections: {_e(', '.join(inside) or 'none')}</p>"
        f"<form method='post' action='{COLLECTION_PATH}'><input type='hidden' name='file' value='{_e(name)}'>"
        f"<label>Collection <input name='collection' maxlength='{MAX_NAME}' required></label> "
        "<button name='action' value='add'>Add</button> <button name='action' value='remove'>Remove</button></form></section></div>"
    )


def browser_page(site: Any, query: dict[str, list[str]]) -> bytes:
    chosen, collection = query.get("f", [""])[0], query.get("c", [""])[0]
    notice = query.get("notice", [""])[0][:200]
    body = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    if not chat_web._documents_allowed(site.core_link):
        body += "<p role='alert'>Documents are not allowed, so no file was read.</p><p><a href='/consent'>What Atlas may read</a></p>"
    elif not site.folder_unchanged():
        body += "<p role='alert'>The documents folder is no longer the folder you chose. Nothing was read.</p>"
    else:
        try:
            saved = collections(site.docs)
        except ValueError as error:
            saved, body = {}, body + f"<p role='alert'>{_e(error)}</p>"
        names = site.files()
        shown = [n for n in names if not collection or n in saved.get(collection, [])]
        chips = "".join(f"<a href='{ROUTE}?c={quote(c)}'>{_e(c)} ({len(set(m) & set(names))})</a> " for c, m in sorted(saved.items()))
        current = " aria-current='true'"
        rows = "".join(
            f"<li><a href='{ROUTE}?{_e(urlencode({'c': collection, 'f': n}))}'{current if n == chosen else ''}><small>{_e(Path(n).suffix.lstrip('.').upper())}</small>{_e(n)}</a></li>"
            for n in shown
        )
        body += (
            f"<nav class='pill-row' aria-label='Collections'><a href='{ROUTE}'>All documents ({len(names)})</a> {chips}</nav>"
            f"<ul class='shelf' aria-label='Documents'>{rows or '<li>No documents here.</li>'}</ul>"
        )
        if chosen in names:
            body += _record(site, chosen, saved)
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas documents</title><style>{CSS}</style></head><body>{open_shell('search')}<h1>Documents</h1>{body}{close_shell()}</body></html>"
    ).encode()


def ask_card(site: Any, name: str) -> str:
    """Home with one document attached: the question goes to the existing one-file Ask."""
    if not site.folder_unchanged() or name not in site.files():
        return "<p role='alert'>That document is not in your documents folder.</p>"
    head = f"<section class='card'><h2>About {_e(name)}</h2><p><a href='{ROUTE}?f={quote(name)}'>Back to the document</a></p>"
    if site.core_link is None:
        return head + "<p role='status'>Connect the Core to ask a question about this document. Nothing was read.</p></section>"
    return (
        head + f"<form method='post' action='/file/ask'><input type='hidden' name='file' value='{_e(name)}'>"
        "<label>Question <input name='question' required maxlength='500'></label> <button type='submit'>Ask about this document</button></form></section>"
    )
