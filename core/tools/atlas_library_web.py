"""Document search through the Core's library route (API 1.1, POST /v1/library/search, scope "documents").

The Core answers only for documents the launcher gave it (`--documents-source documents=FOLDER`). The page shows what the Core
says, including coverage: a search that has not read every document is labelled as partial, never as complete. Nothing is
rendered unless the Core answered; `None` means the caller should fall back to the local search of the same folder.

The Documents page (`/documents`) is the record browser over the same chosen folder: collections, one selected record with its original
text (or picture and the words read in it) beside facts found in that text by fixed patterns, a comparison of two, and "Ask about this". Files are read only while the documents source is allowed;
a collection is a saved list of names and never moves or changes a file.
"""

from __future__ import annotations

import hashlib
import html
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import atlas_attach_web as attach_web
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
PICTURE_PATH = "/documents/picture"
PICTURES_SHOWN, PREVIEWED = 60, 4
SHOWN = 100_000  # characters of one document put on the page
COMPARED_LINES, CONTEXT = 3_000, 2
COLLECTIONS_FILE = (".atlas-cache", "collections.json")  # collection name -> document names
MAX_NAME = 40
MAX_SELECTION_BYTES = 256 * 1024  # a multi-select form names many files
MAX_FACTS = 12
FACTS_KINDS = ("Date", "Amount", "Email address")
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


OPEN_PATH = "/documents/open"
OPEN_AS = {
    ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
MAX_OPEN_BYTES = 100 * 1024 * 1024


def original(site: Any, name: str) -> tuple[bytes, str, dict[str, str]] | None:
    """The owner's document itself, by its file name, wherever it is inside the documents folder. Never a hidden file, a link or anything outside."""
    kind = OPEN_AS.get(Path(name).suffix.lower())
    if kind is None or not chat_web._documents_allowed(site.core_link) or not site.folder_unchanged():
        return None
    for folder, inner, files in os.walk(site.docs):  # links to folders are not followed
        inner[:] = sorted(d for d in inner if not d.startswith("."))
        if name in files and not name.startswith("."):
            path = Path(folder) / name
            if path.is_symlink() or path.stat().st_size > MAX_OPEN_BYTES:
                return None
            shown = "attachment" if path.suffix.lower() == ".docx" else "inline"  # a browser cannot show a Word file
            return path.read_bytes(), kind, {"Content-Disposition": f"{shown}; filename*=UTF-8''{quote(name)}"}
    return None


def pictures(site: Any) -> list[str]:
    """The pictures directly in the documents folder, such as a photographed letter; the newest PICTURES_SHOWN of them."""
    found = []
    for path in Path(site.docs).iterdir():
        if path.suffix.lower() in attach_web.PICTURE_SUFFIXES and not path.name.startswith(".") and path.is_file() and not path.is_symlink():
            found.append((path.stat().st_mtime, path.name))
    return [name for _, name in sorted(found, reverse=True)[:PICTURES_SHOWN]]


def picture(site: Any, name: str) -> bytes:
    """A preview of one picture in the documents folder, made from its pixels; empty when it may not or cannot be shown."""
    if not chat_web._documents_allowed(site.core_link) or Path(name).suffix.lower() not in attach_web.PICTURE_SUFFIXES:
        return b""
    try:
        return attach_web.jpeg(attach_web.open_picture(attach_web.folder_bytes(site, (name,)))[1])
    except (ValueError, OSError):
        return b""


def collection_post(site: Any, form: dict[str, list[str]]) -> str:
    """Add the selected documents to a collection or take them out. Returns where to go next. No file is moved or changed."""
    name, action = (form.get(key, [""])[0].strip() for key in ("collection", "action"))
    chosen = set(form.get("file", []))
    back = {"f": form.get("open", form.get("file", [""]))[0]}
    try:
        if not site.folder_unchanged() or not chosen <= {*site.files(), *pictures(site)}:
            raise ValueError("That document is not in your documents folder.")
        if not chosen:
            raise ValueError("Select at least one document first.")
        if not 0 < len(name) <= MAX_NAME or not name.isprintable() or action not in ("add", "remove"):
            raise ValueError(f"Give a collection name of 1 to {MAX_NAME} characters.")
        with site.lock:
            saved = collections(site.docs)
            members = set(saved.get(name, []))
            members = members | chosen if action == "add" else members - chosen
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
    return _fact_hits(text)[0]


def _fact_hits(text: str) -> tuple[list[tuple[str, str, int]], set[str]]:
    """The facts found (at most MAX_FACTS of each kind) and the kinds that had more than that: those are only partly checked."""
    found: list[tuple[str, str, int]] = []
    capped: set[str] = set()
    lines = text.splitlines()
    for kind, pattern in FACTS:
        hits = [(kind, match.group(0), number) for number, line in enumerate(lines, 1) for match in pattern.finditer(line)]
        capped |= {kind} if len(hits) > MAX_FACTS else set()
        found.extend(hits[:MAX_FACTS])
    return found, capped


def _read(site: Any, name: str) -> tuple[attach_web.Attached | None, str]:
    """(the file as read now, or why it was not read). The original is only opened for reading."""
    try:
        return attach_web.from_folder(site, name), ""
    except (ValueError, OSError) as error:
        return None, str(error) if isinstance(error, ValueError) else "The file could not be read."


def _shown_text(item: attach_web.Attached) -> str:
    """The extracted or recognised text beside its original, with what was not read and how sure the recogniser was of each line."""
    reading = item.reading
    note = f"<p role='status'>{_e(reading.note)}</p>" if reading.note else ""
    if not item.text:
        scan = "<p><a href='/attachments/review'>Review text recognised in scanned documents</a></p>" if Path(item.name).suffix.lower() == ".pdf" else ""
        return note + scan
    if reading.words:
        rows = "".join(
            f"<li>{_e(text)} <small>{'hard to read, check it' if score < attach_web.LOW_CONFIDENCE else 'read clearly'} ({score:.2f})</small></li>"
            for text, score in reading.words
        )
        return f"{note}<ol class='read-lines'>{rows}</ol>"
    cut = "<p><small>Only the first part is shown. Open the original to see the rest.</small></p>" if len(item.text) > SHOWN else ""
    return f"{note}<pre>{_e(item.text[:SHOWN])}</pre>{cut}"


def _record(site: Any, name: str, saved: dict[str, list[str]]) -> str:
    item, reason = _read(site, name)
    if item is None:
        return f"<section class='card'><h2>{_e(name)}</h2><p role='alert'>{_e(reason)}</p></section>"
    facts = "".join(f"<li><strong>{_e(k)}:</strong> {_e(v)} <small>(line {n})</small></li>" for k, v, n in key_facts(item.text))
    modified = datetime.fromtimestamp((Path(site.docs) / name).stat().st_mtime, UTC).date().isoformat()
    inside = [c for c, members in saved.items() if name in members]
    seen = f"<section class='card'><h3>Original picture</h3><img src='{PICTURE_PATH}?f={quote(name)}' alt='{_e(name)}'></section>" if item.picture else ""
    return (
        f"<h2>{_e(name)}</h2><p><a class='btn' href='/home?{_e(urlencode({'file': name}))}'>Ask about this</a></p><div class='doc-record'>{seen}"
        f"<section class='card'><h3>{'Words read in the picture' if item.picture else 'Original text'}</h3>{_shown_text(item)}</section>"
        "<section class='card'><h3>Key facts</h3>"
        f"<p>Location: {_e(name)}<br>Type: {_e(Path(name).suffix.lower())}<br>Size: {len(item.data)} bytes<br>Modified: {modified}<br>"
        f"Version: {hashlib.sha256(item.data).hexdigest()[:12]}</p>"
        f"<ul class='facts'>{facts or '<li>No date, amount or email address was found in the text.</li>'}</ul>"
        f"<p>In collections: {_e(', '.join(inside) or 'none')}</p>"
        f"<form method='post' action='{COLLECTION_PATH}'><input type='hidden' name='file' value='{_e(name)}'>"
        f"<label>Collection <input name='collection' maxlength='{MAX_NAME}' required></label> "
        "<button name='action' value='add'>Add</button> <button name='action' value='remove'>Remove</button></form></section></div>"
    )


def _only(mine: list[tuple[str, str, int]], other: list[tuple[str, str, int]], other_name: str, other_capped: set[str], other_partly_read: bool = False) -> str:
    """The facts of one file that the other does not have. A kind the other file was only partly checked for is never claimed unmatched,
    and nothing is claimed unmatched while the other file was only partly read: the fact may be in the part that was not read."""
    if other_partly_read:
        return (
            f"<ul class='facts'><li><small>{_e(other_name)} was only partly read, so a fact that is not in the part read may be in the part "
            "that was not. No difference is claimed.</small></li></ul>"
        )
    known = {(kind, value) for kind, value, _ in other}
    rows = "".join(f"<li><strong>{_e(k)}:</strong> {_e(v)} <small>(line {n})</small></li>" for k, v, n in mine if (k, v) not in known and k not in other_capped)
    skipped = "".join(
        f"<li><small>{_e(kind)}: not checked against {_e(other_name)}, which has more than {MAX_FACTS} of these, so no difference is claimed.</small></li>"
        for kind in FACTS_KINDS
        if kind in other_capped
    )
    return f"<ul class='facts'>{rows or '<li>None.</li>'}{skipped}</ul>"


def _differences(left: list[str], right: list[str]) -> str:
    """The two texts line by line, side by side; runs of equal lines are folded to their first and last."""
    rows: list[str] = []

    def row(kind: str, a: int | None, b: int | None) -> None:
        one = "<td></td><td></td>" if a is None else f"<td class='n'>{a + 1}</td><td>{_e(left[a])}</td>"
        two = "<td></td><td></td>" if b is None else f"<td class='n'>{b + 1}</td><td>{_e(right[b])}</td>"
        rows.append(f"<tr{' class=changed' if kind != 'equal' else ''}>{one}{two}</tr>")

    for kind, a1, a2, b1, b2 in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if kind == "equal" and a2 - a1 > 2 * CONTEXT + 1:
            for n in range(CONTEXT):
                row(kind, a1 + n, b1 + n)
            rows.append(f"<tr><td colspan='4'><small>{a2 - a1 - 2 * CONTEXT} lines are the same</small></td></tr>")
            for n in range(CONTEXT, 0, -1):
                row(kind, a2 - n, b2 - n)
            continue
        for n in range(max(a2 - a1, b2 - b1)):
            row(kind, a1 + n if a1 + n < a2 else None, b1 + n if b1 + n < b2 else None)
    return "".join(rows)


def compare_two(site: Any, names: list[str]) -> str:
    """Two selected files side by side, compared by code: changed lines, and dates and amounts found in only one. No model is used."""
    if len(names) != 2:  # noqa: PLR2004 - a comparison is of two
        return "<p role='alert'>Select exactly two documents to compare.</p>"
    items = []
    for name in names:
        item, reason = _read(site, name)
        if item is None or not item.text:
            why = reason or (item.reading.note if item is not None else "")
            return f"<p role='alert'>{_e(name)} was not compared. {_e(why or 'It has no text.')}</p>"
        items.append(item)
    left, right = (item.text.splitlines() for item in items)
    cut = max(len(left), len(right)) > COMPARED_LINES
    left, right = left[:COMPARED_LINES], right[:COMPARED_LINES]
    hits = [_fact_hits(item.text) for item in items]  # the facts are found in the whole text of each file, never in the lines cut off for the diff
    facts, capped = [h[0] for h in hits], [h[1] for h in hits]
    notes = "".join(f"<p role='status'>{_e(item.name)}: {_e(item.reading.note)}</p>" for item in items if item.reading.note)
    notes += f"<p role='status'>Only the first {COMPARED_LINES} lines of each were compared line by line.</p>" if cut else ""
    for item, kinds in zip(items, capped, strict=True):
        notes += "".join(
            f"<p role='status'>{_e(item.name)}: only the first {MAX_FACTS} {_e(kind)} values were checked.</p>" for kind in FACTS_KINDS if kind in kinds
        )
    same = "<p role='status'>The text that was read is the same in both.</p>" if left == right and not cut else ""
    one, two = (_e(item.name) for item in items)
    partly = [bool(item.reading.note) for item in items]
    return (
        f"<section class='compared'><h2>{one} and {two}</h2>{notes}{same}<div class='doc-record'>"
        f"<section class='card'><h3>Only in {one}</h3>{_only(facts[0], facts[1], items[1].name, capped[1], partly[1])}</section>"
        f"<section class='card'><h3>Only in {two}</h3>{_only(facts[1], facts[0], items[0].name, capped[0], partly[0])}</section></div>"
        f"<div class='diff' tabindex='0' role='region' aria-label='Line by line comparison'><table><colgroup><col class='n'><col><col class='n'><col></colgroup><thead><tr><th colspan='2'>{one}</th><th colspan='2'>{two}</th></tr></thead>"
        f"<tbody>{_differences(left, right)}</tbody></table></div></section>"
    )


DOCUMENTS_CSS = """
ul.shelf>li{position:relative}
ul.shelf .mark-doc{position:absolute;top:12px;right:14px;z-index:1;padding:6px}
ul.shelf img{width:100%;height:84px;object-fit:cover;object-position:left top;border-radius:8px}
.select-bar{display:flex;flex-wrap:wrap;align-items:end;gap:10px;margin:0 0 18px}
.doc-record{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:12px;align-items:start}
.doc-record img{aspect-ratio:auto;object-fit:contain;border-radius:var(--radius-s)}
.doc-record pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:60vh;overflow:auto}
.doc-record .card{overflow-wrap:anywhere}
.read-lines{padding-left:1.6em}
.diff{overflow:auto;max-height:70vh}
.diff table{width:100%;table-layout:fixed;min-width:560px}
.diff td{vertical-align:top;overflow-wrap:anywhere;padding:4px 10px}
.diff .n{width:52px;color:var(--muted);font-variant-numeric:tabular-nums}
.diff tr.changed td:not(:empty){background:var(--mark);color:var(--mark-ink)}
"""


def _shelf_item(name: str, collection: str, current: bool, picked: bool, is_picture: bool) -> str:
    mark = " aria-current='true'" if current else ""
    small = f"<img src='{PICTURE_PATH}?f={quote(name)}' alt='' loading='lazy'>" if is_picture else ""
    return (
        f"<li><label class='mark-doc'><input type='checkbox' name='file' value='{_e(name)}'{' checked' if picked else ''}><span class='visually-hidden'>Select {_e(name)}</span></label>"
        f"<a href='{ROUTE}?{_e(urlencode({'c': collection, 'f': name}))}'{mark}>"
        f"<small>{_e(Path(name).suffix.lstrip('.').upper())}</small>{small}{_e(name)}</a></li>"
    )


def _select_bar(collection: str) -> str:
    """What can be done with the ticked documents."""
    return (
        f"<div class='select-bar quiet-tools' role='group' aria-label='Selected documents'><input type='hidden' name='c' value='{_e(collection)}'>"
        "<button name='view' value='preview'>Preview selected</button><button name='view' value='compare'>Compare two</button>"
        f"<label>Collection <input name='collection' maxlength='{MAX_NAME}'></label>"
        f"<button name='action' value='add' formmethod='post' formaction='{COLLECTION_PATH}'>Add selected</button>"
        f"<button name='action' value='remove' formmethod='post' formaction='{COLLECTION_PATH}'>Take selected out</button></div>"
    )


def upload_form() -> str:
    """DOC-02: add one document to the chosen folder. It lives here, not on Settings (Settings holds no file or text field)."""
    return (
        "<form method='post' action='/documents/upload' enctype='multipart/form-data'>"
        "<label>Add a document <input type='file' name='file' accept='.txt,.md,.pdf,.docx' required></label> "
        "<button class='btn' type='submit'>Add to documents</button></form>"
    )


def browser_page(site: Any, query: dict[str, list[str]]) -> bytes:
    chosen, collection = query.get("f", [""])[0], query.get("c", [""])[0]
    notice = query.get("notice", [""])[0][:200]
    body = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    if not chat_web._documents_allowed(site.core_link):
        body += "<p role='alert'>Documents are not allowed, so no file was read.</p><p><a href='/consent'>Your data</a></p>"
    elif not site.folder_unchanged():
        body += "<p role='alert'>The documents folder is no longer the folder you chose. Nothing was read.</p>"
    else:
        try:
            saved = collections(site.docs)
        except ValueError as error:
            saved, body = {}, body + f"<p role='alert'>{_e(error)}</p>"
        photos = pictures(site)
        names = [*site.files(), *photos]
        shown = [n for n in names if not collection or n in saved.get(collection, [])]
        picked = [n for n in dict.fromkeys(query.get("file", [])) if n in names]
        view = query.get("view", [""])[0]
        chips = "".join(f"<a href='{ROUTE}?c={quote(c)}'>{_e(c)} ({len(set(m) & set(names))})</a> " for c, m in sorted(saved.items()))
        rows = "".join(_shelf_item(n, collection, n == chosen, n in picked, n in photos) for n in shown)
        body += f"<nav class='pill-row' aria-label='Collections'><a href='{ROUTE}'>All documents ({len(names)})</a> {chips}</nav>"
        body += upload_form()
        if view == "compare":
            body += compare_two(site, picked)
        elif view == "preview":
            body += "".join(_record(site, n, saved) for n in picked[:PREVIEWED]) or "<p role='alert'>Select at least one document first.</p>"
            body += f"<p role='status'>Only the first {PREVIEWED} selected are shown.</p>" if len(picked) > PREVIEWED else ""
        elif chosen in names:
            body += _record(site, chosen, saved)
        body += (
            f"<form method='get' action='{ROUTE}'>{_select_bar(collection) if shown else ''}"
            f"<ul class='shelf' aria-label='Documents'>{rows or '<li>No documents here.</li>'}</ul></form>"
        )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas documents</title><style>{CSS}{DOCUMENTS_CSS}</style></head><body>{open_shell('search')}<h1>Documents</h1>{body}{close_shell()}</body></html>"
    ).encode()
