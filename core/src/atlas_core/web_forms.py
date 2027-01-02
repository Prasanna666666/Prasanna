"""Static public-form inspection: never retain names, values, URLs or executable data."""

from __future__ import annotations

from html.parser import HTMLParser

MAX_FORMS = 6
MAX_FIELDS = 24
MAX_INERT_DEPTH = 64
_INERT = frozenset({"script", "style", "template", "noscript", "iframe", "object", "svg", "math"})
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
_TYPES = {
    "text": "text",
    "search": "text",
    "email": "email",
    "tel": "phone",
    "url": "website",
    "number": "number",
    "range": "number",
    "checkbox": "checkbox",
    "radio": "choice",
    "date": "date",
    "datetime-local": "date",
    "month": "date",
    "week": "date",
    "time": "date",
    "password": "password",  # nosec B105 - a field name or a state marker, not a credential
    "file": "upload",
}


class _Limit(ValueError):
    pass


def _suppressed(tag: str, values: dict[str, str | None]) -> bool:
    return tag in _INERT or "hidden" in values or "inert" in values or (values.get("aria-hidden") or "").lower() == "true"


def _field_type(tag: str, attrs: dict[str, str | None]) -> str | None:
    if "disabled" in attrs or "readonly" in attrs or "form" in attrs:
        return None  # externally associated controls are not inferable from a bounded outline
    if tag == "select":
        return "choice"
    if tag == "textarea":
        return "text"
    if tag == "input":
        return _TYPES.get((attrs.get("type") or "text").casefold())
    return None


class _Forms(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict[str, object]] = []
        self.current: list[dict[str, object]] | None = None
        self.inert_depth: list[str] = []
        self.partial = False
        self.current_partial = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Start an HTML tag, tracking inert elements and collecting the form values it contains."""
        values = dict(attrs)
        if self.inert_depth or _suppressed(tag, values):
            if tag not in _VOID:
                if len(self.inert_depth) >= MAX_INERT_DEPTH:
                    raise _Limit
                self.inert_depth.append(tag)
            return
        if tag == "form":
            if self.current is not None:
                self.partial = True
                self.current = None
                raise _Limit
            if len(self.forms) >= MAX_FORMS:
                raise _Limit
            self.current = []
            self.current_partial = False
            return
        if self.current is not None and (typ := _field_type(tag, values)) is not None:
            if len(self.current) == MAX_FIELDS:
                self.current_partial = True
            else:
                self.current.append({"kind": typ, "required": "required" in values})

    def handle_endtag(self, tag: str) -> None:
        """End an HTML tag, closing the inert element it matches."""
        if self.inert_depth:
            if self.inert_depth[-1] == tag:
                self.inert_depth.pop()
            return
        if tag == "form" and self.current is not None:
            self.forms.append({"fields": self.current, "partial": self.current_partial})
            self.current = None


def form_outline(body: bytes) -> dict[str, object] | None:
    """From an already checked HTML response; an incomplete form is never presented as complete."""
    parser = _Forms()
    try:
        parser.feed(body.decode("utf-8", "replace"))
        parser.close()
    except (ValueError, AssertionError):  # HTMLParser also refuses malformed declarations
        parser.partial = True
    partial = parser.partial or parser.current is not None or bool(parser.inert_depth)
    return {"forms": parser.forms, "partial": partial} if parser.forms or partial else None
