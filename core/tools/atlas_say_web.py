"""CMP-01: Chat is the only place to type. A page's form with a text box is not shown, nor the row, card or heading that held only that form.

This works on the finished page, so it knows no page, topic or field by name."""

from __future__ import annotations

import re

# the chat itself, and the pages where the owner types the key or address of an account or a site once
EXEMPT = (
    "/",
    "/home",
    "/chat",
    "/connections",
    "/mail/connect",
    "/sites",
    "/setup",
    "/settings",
    "/emergency",
)  # the packet is the owner's own letter, written there
# the detail pages from before the present screens, and the screen that took the place of each
OLD_PAGES = {
    "/calendar": "/pages/today",
    "/occasions": "/pages/today",
    "/household": "/pages/energy",
    "/house": "/pages/energy",
    "/week": "/pages/health",
    "/mail": "/pages/today",
    "/goals": "/home",
    "/practice": "/home",
    "/radar": "/home",
    "/news": "/home",
    "/do": "/home",
}
_FORM = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.DOTALL | re.IGNORECASE)
_TYPED = re.compile(r"<textarea\b|<input\b(?![^>]*\btype=['\"]?(?!text|search|email|tel|url)\w)(?=[^>]*\bname=)", re.IGNORECASE)
_KEPT = re.compile(r"type=['\"]?(?:file|password)\b", re.IGNORECASE)
_SHOWN = re.compile(r"<(table|p|ul|dl)\b.*?</\1>", re.DOTALL | re.IGNORECASE)
_BOX = re.compile(r"<input\b[^>]*>", re.IGNORECASE)
_PARTS = re.compile(r"<(textarea|select|button|label)\b|\bid=", re.IGNORECASE)
_MARK = re.compile("\ue000(\\d+)\ue001")
_HELD = re.compile(
    r"<(details|section|article|div|ul|li)\b[^>]*>(?:\s|\ue000\d+\ue001|<(h[1-4]|summary)\b[^>]*>(?:(?!</?(?:h[1-4]|summary)\b).)*</\2>)*?\ue000\d+\ue001"
    r"(?:\s|\ue000\d+\ue001)*</\1>",
    re.DOTALL | re.IGNORECASE,
)
_ROW = re.compile(  # a folded row with nothing in it but such a form and its explanation
    r"<details\b[^>]*>\s*<summary\b[^>]*>(?:(?!</?summary\b).)*</summary>(?:\s|\ue000\d+\ue001|<p\b[^>]*>(?:(?!</?p\b|<a\b).)*</p>)*?\ue000\d+\ue001"
    r"(?:\s|\ue000\d+\ue001|<p\b[^>]*>(?:(?!</?p\b|<a\b).)*</p>)*</details>",
    re.DOTALL | re.IGNORECASE,
)
_STYLE = "<style>.own-form{display:none}</style>"


def applies(path: str) -> bool:
    """True for a page that has no place to type."""
    return path not in EXEMPT and not path.startswith(tuple(f"{one}/" for one in EXEMPT if one != "/"))


def rewrite(body: str) -> str:
    """The page without its forms that have a box to type in. They stay in the page, hidden; what such a form told the owner stays in sight."""
    hidden: list[str] = []

    def hide(text: str) -> str:
        hidden.append(text)
        return f"\ue000{len(hidden) - 1}\ue001"

    def swap(found: re.Match[str]) -> str:
        inside = found.group(2)
        if "home-ask" in found.group(1) or _KEPT.search(inside) or not _TYPED.search(inside):
            return found.group(0)
        shown = (_BOX.sub("", part.group(0)) for part in _SHOWN.finditer(inside) if part.group(1).lower() == "table" or not _BOX.search(part.group(0)))
        return "".join(part for part in shown if not _PARTS.search(part)) + hide(found.group(0))

    changed = _FORM.sub(swap, body)
    if not hidden:
        return body
    while (smaller := _HELD.sub(lambda found: hide(found.group(0)), _ROW.sub(lambda found: hide(found.group(0)), changed))) != changed:
        changed = smaller
    changed = _MARK.sub(lambda mark: f"<div hidden class='own-form'>{hidden[int(mark.group(1))]}</div>", changed)
    while _MARK.search(changed):
        changed = _MARK.sub(lambda mark: hidden[int(mark.group(1))], changed)
    return changed.replace("</head>", f"{_STYLE}</head>", 1) if "</head>" in changed else _STYLE + changed
