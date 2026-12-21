"""The portal and Spaces of the local website (PRD-4-00): one home page for the owner's digital life, contextual Spaces, connected
knowledge and discovery.

* **Portal** (`/home`): links to every part of the site (search, photos, mail, tasks), the owner's Spaces with how many documents each
  holds, what was added most recently, and discovery suggestions.
* **Spaces**: an owner-made context (a name and the words that define it, e.g. "Home: boiler, lease, insurance"). A Space page lists
  the documents whose text matches any of its words, each with its exact excerpt and line, so the knowledge is connected across files.
  Spaces are kept in `.atlas-cache/spaces.json` inside the documents folder (plain JSON, the owner's own words only).
* **Discovery**: words that occur in the names of at least two documents and are not yet a Space are offered as Space suggestions.
  Deterministic counting only; no model, no network.

Everything shown is escaped. Nothing is sent anywhere; the pages read the folder each time."""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote

MAX_SPACES = 50
MAX_WORDS = 10
MAX_SHOWN = 50
RECENT = 5
SUGGESTIONS = 5
_NAME = re.compile(r"[\w][\w '&-]{0,39}\Z")
_WORD = re.compile(r"[^\W\d_]{3,30}\Z")
_STOP = frozenset({"the", "and", "for", "from", "with", "copy", "scan", "final", "draft", "new", "old", "file", "document", "img", "jpg", "pdf", "txt"})


class SpaceError(ValueError):
    """A Space that cannot be saved; the message is shown to the owner."""


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _store(docs: Path) -> Path:
    return docs / ".atlas-cache" / "spaces.json"


def load_spaces(docs: Path) -> list[dict[str, Any]]:
    try:
        raw = json.loads(_store(docs).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    spaces = raw.get("spaces") if isinstance(raw, dict) else None
    return [s for s in spaces or [] if isinstance(s, dict) and isinstance(s.get("name"), str) and isinstance(s.get("words"), list)]


def _save(docs: Path, spaces: list[dict[str, Any]]) -> None:
    path = _store(docs)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"spaces": spaces}, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)


def add_space(docs: Path, name: str, words_text: str) -> dict[str, Any]:
    name = " ".join(name.split())
    given = [w.lower() for w in re.split(r"[,\s]+", words_text) if w]
    words = list(dict.fromkeys(given))
    if not _NAME.match(name):
        raise SpaceError("A Space name is 1 to 40 letters, numbers, spaces, apostrophes, ampersands or hyphens.")
    if not words or len(given) > MAX_WORDS or not all(_WORD.match(w) for w in words):
        raise SpaceError(f"Give 1 to {MAX_WORDS} words of 3 to 30 letters, separated by commas or spaces.")
    spaces = load_spaces(docs)
    if any(s["name"].lower() == name.lower() for s in spaces):
        raise SpaceError("A Space with that name already exists.")
    if len(spaces) >= MAX_SPACES:
        raise SpaceError(f"There are already {MAX_SPACES} Spaces. Remove one first.")
    space = {"name": name, "words": words}
    _save(docs, [*spaces, space])
    return space


def remove_space(docs: Path, name: str) -> bool:
    spaces = load_spaces(docs)
    kept = [s for s in spaces if s["name"] != name]
    if len(kept) == len(spaces):
        return False
    _save(docs, kept)
    return True


def space_query(space: dict[str, Any]) -> str:
    return " OR ".join(str(w) for w in space["words"])


def space_hits(site: Any, space: dict[str, Any]) -> list[Any]:
    result = site.search(space_query(space))
    return list(result.hits) if result.state in {"results", "partial"} else []


def suggestions(docs: Path, files: list[str], spaces: list[dict[str, Any]]) -> list[tuple[str, int]]:
    """Words in at least two document names that no Space uses yet, most frequent first."""
    used = {w for s in spaces for w in s["words"]}
    counts: Counter[str] = Counter()
    for name in files:
        stem = Path(name).stem.lower()
        counts.update({w for w in re.split(r"[^a-z]+", stem) if len(w) >= 3 and w not in _STOP})  # noqa: PLR2004
    ranked = sorted(((w, n) for w, n in counts.items() if n >= 2 and w not in used), key=lambda item: (-item[1], item[0]))  # noqa: PLR2004
    return ranked[:SUGGESTIONS]


def recent(docs: Path, files: list[str]) -> list[str]:
    def mtime(name: str) -> float:
        try:
            return (docs / name).stat().st_mtime
        except OSError:
            return 0.0

    return sorted(files, key=lambda n: (-mtime(n), n))[:RECENT]


NAV = (
    "<nav aria-label='Atlas'><a href='/home'>Home</a> · <a href='/'>Search</a> · <a href='/photos'>Photos</a> · "
    "<a href='/mail'>Mail</a> · <a href='/tasks'>Tasks</a></nav>"
)


def _page(title: str, body: str) -> bytes:
    return (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{_e(title)}</title></head>"
        f"<body>{NAV}<main><h1>{_e(title)}</h1>{body}</main></body></html>"
    ).encode()


def home_page(site: Any, notice: str = "") -> bytes:
    docs, files = site.docs, site.files()
    spaces = load_spaces(docs)
    rows = "".join(
        f"<li><a href='/spaces/view?name={quote(s['name'])}'>{_e(s['name'])}</a>: {len({h.file for h in space_hits(site, s)})} documents "
        f"({_e(', '.join(s['words']))})</li>"
        for s in spaces
    )
    spaces_html = f"<ul>{rows}</ul>" if rows else "<p>No Spaces yet. A Space gathers the documents about one part of your life.</p>"
    added = "".join(f"<li>{_e(n)}</li>" for n in recent(docs, files)) or "<li>Nothing added yet.</li>"
    offers = "".join(
        f"<li>{_e(w)} ({n} documents) <form method='post' action='/spaces/add' style='display:inline'>"
        f"<input type='hidden' name='name' value='{_e(w.title())}'><input type='hidden' name='words' value='{_e(w)}'>"
        "<button>Make a Space</button></form></li>"
        for w, n in suggestions(docs, files, spaces)
    )
    discovery = f"<ul>{offers}</ul>" if offers else "<p>No suggestions yet. They appear when several documents share a word in their names.</p>"
    form = (
        "<form method='post' action='/spaces/add'><label>Name <input name='name' maxlength='40' required></label> "
        "<label>Words <input name='words' maxlength='330' required></label> <button>Add Space</button></form>"
    )
    alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    body = (
        f"{alert}<p>{len(files)} documents in your folder. Everything here stays on this computer.</p>"
        f"<h2>Your Spaces</h2>{spaces_html}{form}<h2>Recently added</h2><ul>{added}</ul><h2>Discover</h2>{discovery}"
    )
    return _page("Atlas home", body)


def space_view(site: Any, name: str) -> bytes:
    space = next((s for s in load_spaces(site.docs) if s["name"] == name), None)
    if space is None:
        return _page("Space not found", "<p>That Space does not exist. <a href='/home'>Back to home</a>.</p>")
    hits = space_hits(site, space)
    files = sorted({h.file for h in hits})
    items = "".join(f"<li><strong>{_e(h.file)}</strong> {_e(h.where)} {h.line}: {_e(h.excerpt)}</li>" for h in hits[:MAX_SHOWN])
    more = f"<p>Showing {MAX_SHOWN} of {len(hits)} passages.</p>" if len(hits) > MAX_SHOWN else ""
    listing = f"<p>{len(files)} documents, {len(hits)} passages.</p><ul>{items}</ul>{more}" if hits else "<p>No document matches this Space's words yet.</p>"
    remove = (
        f"<form method='post' action='/spaces/remove'><input type='hidden' name='name' value='{_e(space['name'])}'>"
        "<button>Remove this Space</button></form><p>Removing a Space keeps every document.</p>"
    )
    words = _e(", ".join(space["words"]))
    return _page(space["name"], f"<p>Words: {words}. <a href='/?q={quote(space_query(space))}'>Search with these words</a>.</p>{listing}{remove}")


__all__ = ["SpaceError", "add_space", "home_page", "load_spaces", "remove_space", "space_query", "space_view", "suggestions"]
