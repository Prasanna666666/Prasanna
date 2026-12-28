"""CMP-01: a page has no form with a text box. Where one was, the page has the one chat line: the owner says what to add or change, the installed
local model fills that page's own form from the sentence, and the page shows the result with its own button. Nothing is saved before that button.

This works on the finished page, so it knows no page, topic or field by name: any form with a box to type in becomes the chat line."""

from __future__ import annotations

import html
import re
import secrets
import threading
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlencode

from atlas_shell import close_shell, open_shell
from atlas_style import CSS

ROUTE = "/say"
MAX_FORM_BYTES = 64 * 1024
MAX_SAID = 4_000
KEPT = 32
# the chat itself, and the pages where the owner types the key or address of an account or a site once, which no model should see
EXEMPT = ("/", "/home", "/chat", "/say", "/connections", "/mail/connect", "/sites", "/setup", "/settings")
_FORM = re.compile(r"<form\b[^>]*>.*?</form>", re.DOTALL | re.IGNORECASE)
_HEADING = re.compile(r"<h[1-3]\b[^>]*>(.*?)</h[1-3]>", re.DOTALL | re.IGNORECASE)
_SHOWN = re.compile(r"<(table|p|ul|dl)\b.*?</\1>", re.DOTALL | re.IGNORECASE)
_PARTS = re.compile(r"<(input|textarea|select|button|label)\b|\bid=", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")
_KINDS = {"date": "date", "time": "time", "datetime-local": "datetime", "number": "number", "range": "number"}
_TYPED = ("text", "search", "email", "tel", "url")


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _plain(text: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", text)).split())


@dataclass
class Field:
    """One field of a page's form."""

    name: str
    label: str = ""
    kind: str = "text"
    now: str = ""
    required: bool = False
    options: list[tuple[str, str]] = field(default_factory=list)  # (value sent, what the owner sees)


@dataclass
class Form:
    """One form of a page, as the page itself had it."""

    action: str
    reads: bool = False  # a search: it changes nothing, so its result is opened at once
    about: str = ""
    button: str = "Save"
    hidden: list[tuple[str, str]] = field(default_factory=list)
    fields: list[Field] = field(default_factory=list)
    talk: bool = False  # a conversation: what the owner types is sent as it is, with no model and no second step
    typed: bool = False  # it has a box to type in
    other: bool = False  # a file, a password or a script-bound part: the form stays as it is


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.form = Form("")
        self._label: list[str] | None = None
        self._labelled: list[Field] = []
        self._for: dict[str, str] = {}
        self._ids: dict[str, Field] = {}
        self._label_for = ""
        self._select: Field | None = None
        self._option: tuple[str | None, bool] | None = None
        self._text: list[str] = []
        self._area: Field | None = None
        self._button: tuple[str, str] | None = None

    def _add(self, one: Field, given: Mapping[str, str | None]) -> Field:
        one.label = one.label or str(given.get("aria-label") or given.get("placeholder") or "")
        one.required = "required" in given
        self.form.fields.append(one)
        if self._label is not None:
            self._labelled.append(one)
        if given.get("id"):
            self._ids[str(given["id"])] = one
        return one

    def _input(self, given: dict[str, str | None]) -> None:
        kind, name, value = str(given.get("type") or "text").lower(), str(given.get("name") or ""), str(given.get("value") or "")
        if kind == "submit":
            self.form.button = value or self.form.button
            if name:
                self.form.hidden.append((name, value))
        elif kind in ("file", "password") or given.get("form"):
            self.form.other = True
        elif not name:
            return
        elif kind == "hidden":
            self.form.hidden.append((name, value))
        elif kind in ("radio", "checkbox"):
            same = next((one for one in self.form.fields if one.name == name and one.kind == kind), None) or self._add(Field(name, kind=kind), {})
            same.options.append((value or "on", ""))
            if self._label is not None and same not in self._labelled:
                self._labelled.append(same)
            if "checked" in given:
                same.now = value or "on"
        else:
            self.form.typed = self.form.typed or kind in _TYPED
            self._add(Field(name, kind=_KINDS.get(kind, "text"), now=value), given)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Take one element of the form."""
        given = dict(attrs)
        if tag == "form":
            self.form.action = str(given.get("action") or "")
            self.form.reads = str(given.get("method") or "get").lower() != "post"
            self.form.other = given.get("id") == "home-ask" or "data-asks" in given  # a question about the rows ticked beside it is itself a chat line
            self.form.talk = "data-talk" in given
        elif tag == "label":
            self._label, self._labelled, self._label_for = [], [], str(given.get("for") or "")
        elif tag == "input":
            self._input(given)
        elif tag == "textarea" and given.get("name"):
            self.form.typed = True
            self._area, self._text = self._add(Field(str(given["name"])), given), []
        elif tag == "select" and given.get("name"):
            self._select = self._add(Field(str(given["name"]), kind="select"), given)
        elif tag == "option" and self._select is not None:
            self._option, self._text = (given.get("value"), "selected" in given), []
        elif tag == "button":
            self._button, self._text = (str(given.get("name") or ""), str(given.get("value") or "")), []

    def handle_endtag(self, tag: str) -> None:
        """Close one element of the form."""
        said = " ".join("".join(self._text).split())
        if tag == "label" and self._label is not None:
            label = " ".join("".join(self._label).split())
            if self._label_for:
                self._for[self._label_for] = label
            for one in self._labelled:
                if one.kind in ("radio", "checkbox") and one.options and not one.options[-1][1]:
                    one.options[-1] = (one.options[-1][0], label)
                one.label = one.label or label
            self._label = None
        elif tag == "textarea" and self._area is not None:
            self._area.now, self._area = "".join(self._text).strip(), None
        elif tag == "option" and self._select is not None and self._option is not None:
            value = said if self._option[0] is None else str(self._option[0])
            self._select.options.append((value, said))
            if self._option[1]:
                self._select.now = value
            self._option = None
        elif tag == "select":
            self._select = None
        elif tag == "button" and self._button is not None:
            self.form.button = said or self.form.button
            if self._button[0]:
                self.form.hidden.append(self._button)
            self._button = None

    def handle_data(self, data: str) -> None:
        """Keep the words of a label, an option, a box or a button."""
        inside = self._area is not None or self._option is not None or self._button is not None
        if inside:
            self._text.append(data)
        elif self._label is not None:
            self._label.append(data)

    def done(self) -> Form:
        """The form, with the labels that name a field by its id."""
        for identity, label in self._for.items():
            if identity in self._ids and label:
                self._ids[identity].label = label
        for one in self.form.fields:
            one.label = one.label or one.name.replace("_", " ")
        return self.form


def read_form_of(block: str) -> Form:
    """One form's own parts."""
    reader = _Reader()
    reader.feed(block)
    reader.close()
    return reader.done()


SAY_CSS = (
    ".own-form{display:none}"
    ".say{position:sticky;bottom:0;z-index:3;margin:26px 0 0;padding:14px 0 22px;background:linear-gradient(to top,var(--bg) 74%,transparent)}"
    ".say .ask-row{display:flex;align-items:center;gap:4px;padding:9px;border-radius:33px;background:var(--surface);box-shadow:0 0 0 1px var(--line)}"
    ".say .ask-row:focus-within{box-shadow:0 0 0 2px var(--accent)}"
    ".say input[type=text]{flex:1 1 auto;width:auto;max-width:none;min-width:0;min-height:48px;margin:0;padding:0 14px;border:0;background:none;font-size:1.05rem}.say input:focus-visible{outline:2px solid var(--accent);outline-offset:-3px;border-radius:26px}"
    ".say .send{flex:0 0 auto;display:grid;place-items:center;width:48px;height:48px;min-height:0;padding:0;margin:0;border-radius:50%}"
    ".said .row{display:flex;justify-content:space-between;gap:18px;padding:10px 0;border-bottom:1px solid var(--line)}.said .row strong{text-align:right;white-space:pre-wrap}"
    "[data-asks] input:is([type=text],:not([type])){width:100%;max-width:none;min-height:52px;padding:0 20px;border:0;border-radius:33px;background:var(--surface);box-shadow:0 0 0 1px var(--line);font-size:1.05rem}"
    "@media(max-width:760px){.say{bottom:0;padding-bottom:100px}}"
)


def _bar(action: str, hidden: list[tuple[str, str]], name: str, example: str, said: str) -> str:
    kept = "".join(f"<input type='hidden' name='{_e(key)}' value='{_e(value)}'>" for key, value in hidden)
    return (
        f"<style>{SAY_CSS}</style><form method='post' action='{_e(action)}' class='composer say'>{kept}"
        f"<div class='ask-row'><input type='text' name='{_e(name)}' aria-label='Tell Atlas' placeholder='{_e(example)}' maxlength='{MAX_SAID}' autocomplete='off' value='{_e(said)}'>"
        "<button type='submit' class='send' aria-label='Send'>&#8593;</button></div></form>"
    )


def _composer(token: str, page: str, example: str, said: str = "") -> str:
    return _bar(ROUTE, [("say", token), ("page", page)], "q", example, said)


class Said:
    """The forms of the pages shown last, so a sentence is read against the page the owner was looking at."""

    def __init__(self) -> None:
        self._lock, self._pages = threading.Lock(), OrderedDict[str, tuple[str, list[Form]]]()

    def keep(self, page: str, forms: list[Form]) -> str:
        """Keep one page's forms and return the token its chat line carries."""
        token = secrets.token_hex(16)
        with self._lock:
            self._pages[token] = (page, forms)
            while len(self._pages) > KEPT:
                self._pages.popitem(last=False)
        return token

    def get(self, token: str) -> tuple[str, list[Form]] | None:
        """The page and its forms, or None when it is no longer kept."""
        with self._lock:
            return self._pages.get(token)


def applies(path: str) -> bool:
    """True for a page whose text boxes become the chat line."""
    return path not in EXEMPT


def rewrite(page: str, body: str, said: Said) -> str:
    """The page with every form that has a box to type in replaced by the one chat line at its end."""
    taken: list[Form] = []

    def swap(found: re.Match[str]) -> str:
        form = read_form_of(found.group(0))
        if form.other or not form.typed or not form.action.startswith("/"):
            return found.group(0)
        inner = _HEADING.search(found.group(0))
        before = list(_HEADING.finditer(body, 0, found.start()))
        form.about = _plain(inner.group(1) if inner else before[-1].group(1) if before else "")
        taken.append(form)
        shown = [part.group(0) for part in _SHOWN.finditer(found.group(0)) if not _PARTS.search(part.group(0))]  # what the form told the owner stays in sight
        return f"{''.join(shown)}<div hidden class='own-form'>{found.group(0)}</div>"

    changed = _FORM.sub(swap, body)
    if not taken:
        return _placed(body, f"<style>{SAY_CSS}</style>") if "data-asks" in body else body
    talk = next((form for form in taken if form.talk), None)
    if talk is not None:
        line = _bar(talk.action, talk.hidden, talk.fields[0].name, talk.fields[0].label, "")
        return _placed(changed, line)
    names = list(dict.fromkeys(form.button for form in taken))
    line = _composer(said.keep(page, taken), page, f"Tell Atlas: {', '.join(names[:3]).lower()}…")
    return _placed(changed, line)


def _placed(changed: str, line: str) -> str:
    at = changed.rfind("</main>")
    return changed[:at] + line + changed[at:] if at >= 0 else changed + line


def _asked(form: Form, name: str) -> dict[str, Any]:
    fields = []
    for one in form.fields:
        row: dict[str, Any] = {"name": one.name[:60], "label": one.label[:200] or one.name[:60], "kind": "choice" if one.options else one.kind}
        if one.options:
            row["options"] = [(label or value)[:120] or "none" for value, label in one.options[:80]]
        if one.now:
            row["now"] = next((label or value for value, label in one.options if value == one.now), one.now)[:2000]
        fields.append(row)
    return {"name": name, "about": (f"{form.about}: {form.button}" if form.about else form.button)[:300] or "Save", "fields": fields[:40]}


def _filled(form: Form, values: dict[str, str]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(what the page's own form sends, what the owner is shown). A field the owner said nothing about keeps what the page had in it."""
    sent, shown = list(form.hidden), []
    for one in form.fields:
        given = values.get(one.name)
        if given is not None and one.options:
            pair = next(((value, label) for value, label in one.options if (label or value)[:120] == given), None)
            if pair is None:
                continue
            sent.append((one.name, pair[0]))
            shown.append((one.label if one.kind == "select" else one.name.replace("_", " ").capitalize(), pair[1] or pair[0]))
        elif given is not None:
            sent.append((one.name, given))
            shown.append((one.label, given))
        elif one.now or one.kind not in ("radio", "checkbox"):
            sent.append((one.name, one.now or (one.options[0][0] if one.options else "")))
    return sent, shown


def _page(title: str, body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_e(title)}</title><style>{CSS}</style></head><body>{open_shell('settings')}<h1>{_e(title)}</h1>{body}{close_shell()}</body></html>"
    ).encode()


def _result(form: Form, values: dict[str, str], below: str) -> tuple[int, bytes, str]:
    """What the page's own form would send, shown to the owner; a search is opened at once."""
    sent, shown = _filled(form, values)
    if form.reads:
        return 303, b"", f"{form.action}?{urlencode(sent)}"
    missing = [one.label for one in form.fields if one.required and not dict(sent).get(one.name)]
    rows = "".join(f"<div class='row'><span>{_e(label)}</span><strong>{_e(value)}</strong></div>" for label, value in shown)
    title = form.about or form.button
    if missing:
        return 200, _page(title, f"<div class='card said'>{rows}<p role='status'>Still needed: {_e(', '.join(missing))}.</p></div>{below}"), ""
    hidden = "".join(f"<input type='hidden' name='{_e(name)}' value='{_e(value)}'>" for name, value in sent)
    card = f"<form method='post' action='{_e(form.action)}' class='card said'>{rows}{hidden}<p><button type='submit' class='btn'>{_e(form.button)}</button></p></form>"
    return 200, _page(title, card + below), ""


def answer(link: Any, said: Said, given: dict[str, str]) -> tuple[int, bytes, str]:
    """(status, page, where to go instead) for one sentence. The result is only shown: the page's own button sends it."""
    text, held = str(given.get("q", "")).strip()[:MAX_SAID], said.get(str(given.get("say", "")))
    if held is None:
        page = str(given.get("page", ""))
        return 303, b"", page if re.fullmatch(r"/[A-Za-z0-9/_?=&%.-]*", page) and not page.startswith("//") else "/home"
    page, forms = held
    back = f"<p><a class='btn ghost' href='{_e(page)}'>Back</a></p>"
    again = _composer(str(given["say"]), page, "Say it another way", text)
    if not text:
        return 303, b"", page
    named = {f"form{number}": form for number, form in enumerate(forms[:40], 1)}
    ask = getattr(link, "task_plan", None)
    asked = {
        "kind": "page",
        "task": text,
        "today": datetime.now().astimezone().strftime("%Y-%m-%d (%A)"),
        "forms": [_asked(form, name) for name, form in named.items()],
    }
    plan = ask(asked) if ask is not None else None
    if not plan or plan.get("state") == "model_unavailable":
        return 200, _page("Not done", f"<p role='alert'>The model is not ready, so nothing was changed. Try again in a moment.</p>{again}{back}"), ""
    fill = plan.get("fill")
    form = named.get(fill["form"]) if fill else None
    if form is None:
        return 200, _page("Not done", f"<p role='status'>That did not fit this page. Nothing was changed.</p>{again}{back}"), ""
    return _result(form, {row["name"]: row["value"] for row in fill["values"]}, again + back)
