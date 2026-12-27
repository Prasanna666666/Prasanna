"""The website's UC-L05 owner review page for recognised document text (`/attachments/review`).

Drafts come from the Core (POST /v1/library/scan-drafts, scope "documents"); the owner searches for words and sees each page's
recognised line with its confidence. Confirm posts the Core's review (POST /v1/library/scan-drafts/review) bound to that exact text
(file, page, scan version and draft digest). Nothing is kept on the website and nothing is answered from unconfirmed text.
Correction (saving different text) has no Core route yet, so the page does not offer it.

MAIL-03 / PRD-O04 (`/mail/attachments`): one attachment of one message the owner picked from an answer's sources. The page uses only the
Core's signed selected-message routes: list the message's MIME attachments, preview the one the owner picks, find the owner's words in that one
attachment, close. Nothing is listed or read until the owner presses a button, one attachment is read at a time, no model is asked and the
website keeps nothing.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

DRAFTS_PATH = "/v1/library/scan-drafts"
REVIEW_PATH = "/v1/library/scan-drafts/review"
ROUTES = frozenset({"/attachments/review"})
MAX_FORM_BYTES = 4096
REGION_LENGTH = 4  # x, y, width, height as fractions of the page
SCOPE = ["documents"]
QUERY_LIMIT = 200

Post = Callable[[str, dict[str, Any]], dict[str, Any] | None]


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def find(post: Post, query: str) -> list[dict[str, Any]] | None:
    """The Core's drafts for the words, or None if the Core did not answer in the expected shape."""
    reply = post(DRAFTS_PATH, {"query": query, "scope": SCOPE})
    if not isinstance(reply, dict) or not isinstance(reply.get("drafts"), list):
        return None
    return [d for d in reply["drafts"] if isinstance(d, dict) and d.get("reviewed") is not True]


def confirm(post: Post, draft: dict[str, Any]) -> bool:
    """Confirm one draft as it is. True only if the Core says the page is now reviewed."""
    reply = post(
        REVIEW_PATH,
        {
            "file_id": draft["file_id"],
            "page": draft["page"],
            "expected_version": draft["scan_version"],
            "draft_digest": draft["draft_digest"],
            "reviewed": True,
        },
    )
    return isinstance(reply, dict) and reply.get("reviewed") is True


def review_post(post: Post, form: dict[str, str]) -> str:
    """Handle one form: confirm the draft the form names. The form carries only the fields the Core needs; anything else is ignored."""
    try:
        draft = {
            "file_id": form["file_id"],
            "page": int(form["page"]),
            "scan_version": form["scan_version"],
            "draft_digest": form["draft_digest"],
        }
    except (KeyError, ValueError):
        return "That page could not be confirmed. Search again and try once more."
    if form.get("decision") != "confirm":
        return "Only confirming is available here. Nothing was changed."
    if confirm(post, draft):
        return "Recognised text confirmed. Answers can now use it."
    return "The Core did not confirm that page. It may have changed since you searched. Search again."


def _row(draft: dict[str, Any]) -> str:
    confidence = draft.get("confidence")
    shown = f"{confidence:.2f}" if isinstance(confidence, int | float) else "not given"
    copy_note = "<p class='notice'>A clearer copy of this page is needed for this line.</p>" if draft.get("better_copy_needed") else ""
    region = draft.get("region")
    where = (
        f"line at {region[0] * 100:.0f}% from the left, {region[1] * 100:.0f}% from the top, {region[2] * 100:.0f}% wide"
        if isinstance(region, list) and len(region) == REGION_LENGTH and all(isinstance(v, int | float) for v in region)
        else "position not given"
    )
    return (
        "<li class='row'>"
        f"<p><strong>Page {_e(draft.get('page'))}</strong> &middot; confidence {_e(shown)} &middot; {_e(where)}</p>"
        f"<pre class='ocr-text'>{_e(draft.get('excerpt'))}</pre>{copy_note}"
        "<form method='post' action='/attachments/review' class='inline'>"
        f"<input type='hidden' name='file_id' value='{_e(draft.get('file_id'))}'>"
        f"<input type='hidden' name='page' value='{_e(draft.get('page'))}'>"
        f"<input type='hidden' name='scan_version' value='{_e(draft.get('scan_version'))}'>"
        f"<input type='hidden' name='draft_digest' value='{_e(draft.get('draft_digest'))}'>"
        "<input type='hidden' name='decision' value='confirm'>"
        "<button class='btn' type='submit'>Confirm this text</button></form>"
        "</li>"
    )


def render(query: str, drafts: list[dict[str, Any]] | None, notice: str = "") -> bytes:
    """Render the document review page for a search, showing matching recognised text."""
    if not query:
        body = "<p class='empty'>Search for words from a scanned page to find recognised text to review.</p>"
    elif drafts is None:
        body = "<p class='empty'>The Core is not available for document review right now.</p>"
    elif not drafts:
        body = "<p class='empty'>No unreviewed recognised text matches those words.</p>"
    else:
        body = "<ul class='list'>" + "".join(_row(d) for d in drafts) + "</ul>"
    notice_html = f"<p class='notice' role='status'>{_e(notice)}</p>" if notice else ""
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Review recognised document text</title><style>{_CSS}</style></head><body>{open_shell('search')}"
        "<h1>Review recognised document text</h1>"
        "<p>Check the recognised text against the page. Confirm it as it is. Answers use only text you have confirmed.</p>"
        "<form method='get' action='/attachments/review'><label>Words to find<input name='q' maxlength='200' value='"
        f"{_e(query)}'></label> <button class='btn' type='submit'>Find</button></form>"
        f"{notice_html}{body}{close_shell()}</body></html>"
    )
    return page.encode("utf-8")


# ---- one selected attachment of one selected message --------------------------------------------------------------------------------------------------
SELECTED_ROUTE = "/mail/attachments"
ACCESS_PATH = "/v1/mail/attachments/access"
LIST_PATH = "/v1/mail/attachments/review"
PREVIEW_PATH = "/v1/mail/attachments/preview"
FIND_PATH = "/v1/mail/attachments/search-preview"
CLOSE_PATH = "/v1/mail/attachments/close"
MESSAGE_ID = re.compile(r"m[a-f0-9]{24}")
VERSION = re.compile(r"[a-f0-9]{64}")
TICKET = re.compile(r"[a-f0-9]{32}")
PART = re.compile(r"(?:(?:[0-9]|[1-8][0-9]|9[0-5])(?:\.(?:[0-9]|[1-8][0-9]|9[0-5])){0,7})?")
FIND_LIMIT = 120

Call = Callable[[str, "dict[str, Any] | None"], dict[str, Any]]  # CoreLink.attachment: {"result": ...} or {"code": ...}

REFUSALS = {
    "source_denied": "Atlas may not read this attachment now. Check that Mail is allowed and attachment review is turned on.",
    "conflict": "The message changed since it was picked. Ask again and pick it from the new answer.",
    "not_found": "This review has closed or expired, or attachment review is not set up in the Core. List the attachments again.",
    "invalid_request": "Unsupported: Atlas cannot read this file type, or this part of the message is not a valid attachment. Nothing was read.",
    "connection": "The Core is not available. Nothing was read.",
}
NOT_SET_UP = (
    "Attachment review is not set up in this copy of Atlas, so no attachment is listed or read. It stays off until the Mail review package "
    "has been independently qualified."
)
UNREADABLE = "Atlas could not read this file: it is encrypted, damaged, too large or too slow to read, or its reader is not installed."
STATUS = {
    "extracted": "Read in full.",
    "partial_document_parts": "Partly read: the main text was read; other parts of the file were not.",
    "partial_ocr_required": "Partly read: some pages need text recognition and were not read.",
    "ocr_required": "Not read: this file needs text recognition. Nothing is guessed from the image.",
    "unavailable": "Unsupported or unreadable. " + UNREADABLE,
}


def message_link(source_id: object, version: object) -> str:
    """The page address for one cited message, or "" when the reference is not a local mail message at a known version."""
    if not (isinstance(source_id, str) and isinstance(version, str) and MESSAGE_ID.fullmatch(source_id) and VERSION.fullmatch(version)):
        return ""
    return f"{SELECTED_ROUTE}?message={source_id}&version={version}"


def _refusal(reply: dict[str, Any]) -> str:
    return REFUSALS.get(str(reply.get("code")), REFUSALS["connection"])


def _page(body: str, notice: str = "") -> bytes:
    note = f"<p class='notice' role='status'>{_e(notice)}</p>" if notice else ""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Message attachments</title><style>{_CSS}</style></head><body>{open_shell('mail')}"
        "<h1>Message attachments</h1>"
        "<p>Atlas reads only the one attachment you pick from this message. It does not read other messages or the rest of the mailbox.</p>"
        f"{note}{body}{close_shell()}</body></html>"
    ).encode()


def _button(action: str, label: str, fields: dict[str, str], inner: str = "") -> str:
    hidden = "".join(f"<input type='hidden' name='{_e(key)}' value='{_e(value)}'>" for key, value in fields.items())
    return (
        f"<form method='post' action='{SELECTED_ROUTE}' class='inline'><input type='hidden' name='action' value='{action}'>"
        f"{hidden}{inner}<button class='btn' type='submit'>{_e(label)}</button></form>"
    )


def _start(call: Call, message: dict[str, str]) -> str:
    """The access switch (this session only) and the button that lists the picked message's attachments."""
    access = call(ACCESS_PATH, None)
    state = access.get("result")
    if state is None:
        return f"<p class='empty'>{_e(NOT_SET_UP if access.get('code') == 'not_found' else _refusal(access))}</p>"
    if not state.get("mail_access"):
        return "<p class='empty'>Mail is not allowed yet. Turn Mail on first, then come back to this message.</p>"
    if not state.get("enabled"):
        return "<p>Attachment review is off.</p>" + _button("allow", "Allow attachment review until Atlas closes", message)
    return _button("list", "List this message's attachments", message) + _button("stop", "Turn attachment review off", message)


def selected_page(call: Call | None, query: dict[str, list[str]]) -> bytes:
    """The page for a message picked from an answer. A visit reads nothing from the message."""
    message = {"message": (query.get("message") or [""])[0], "version": (query.get("version") or [""])[0]}
    if not message_link(message["message"], message["version"]):
        return _page("<p class='empty'>Ask a question about a message, then use “Attachments of this message” under its source.</p>")
    if call is None:
        return _page(f"<p class='empty'>{_e(REFUSALS['connection'])}</p>")
    return _page(_start(call, message))


def _choices(found: dict[str, Any], message: dict[str, str]) -> str:
    """The local MIME review: each attachment's name and part, and how many could not be listed safely."""
    rows = "".join(
        f"<li><strong>{_e(item['name'])}</strong> <small>MIME part {_e('.'.join(map(str, item['path'])) or 'whole message')}</small>"
        + _button("preview", "Read this attachment", message | {"ticket": str(found["ticket"]), "part": ".".join(map(str, item["path"]))})
        + "</li>"
        for item in found["choices"]
    )
    blocked = f"<p>{_e(found['blocked'])} attachment(s) are not listed because their names are not safe to show.</p>" if found["blocked"] else ""
    return (f"<h2>Attachments in this message</h2><ul class='list'>{rows}</ul>" if rows else "<p class='empty'>No attachment can be listed.</p>") + blocked


def _question(fields: dict[str, str], words: str = "") -> str:
    box = f"<label>Words to find in this attachment<input name='query' required maxlength='{FIND_LIMIT}' value='{_e(words)}'></label> "
    return _button("find", "Find", fields, box) + _button("close", "Close this review", fields)


def _preview(shown: dict[str, Any], fields: dict[str, str]) -> str:
    head = f"<h2>{_e(shown['name'])}</h2><p role='status'><strong>Source status:</strong> {_e(STATUS.get(shown['status'], STATUS['unavailable']))}</p>"
    pages = shown.get("scan_pages")
    if pages:
        head += f"<p>Pages not read: {_e(', '.join(map(str, pages)))}.</p>"
    if shown["status"] in ("unavailable", "ocr_required") or not shown["text"]:
        return head + _button("close", "Close this review", fields)
    cut = "<p>Only the first part of the text is shown.</p>" if shown["truncated"] else ""
    rows = "".join(
        f"<li value='{n}'><span style='white-space: pre-wrap'>{_e(line)}</span></li>" for n, line in enumerate(shown["text"].splitlines(), 1) if line
    )
    return head + _question(fields) + cut + f"<h3>Text read, by line number</h3><ol>{rows}</ol>"


def _where(match: dict[str, Any]) -> str:
    """The locator the Core gave for one match: page, row, paragraph, sheet, cell or slide as the format has them, then the line of the text read."""
    named = [f"{key} {_e(match[key])}" for key in ("page", "slide", "paragraph", "sheet", "row", "cell") if key in match]
    return ", ".join([*named, f"line {_e(match['line'])}"])


def _found(result: dict[str, Any], fields: dict[str, str], words: str) -> str:
    part = result["parts"][0]
    status = STATUS.get(part["status"], STATUS["unavailable"])
    head = f"<h2>{_e(part['name'])}</h2><p>You asked for: <q>{_e(words)}</q></p><p role='status'><strong>Source status:</strong> {_e(status)}</p>"
    rows = "".join(
        f"<li><small>{_where(match)}</small><br><span class='quote' style='white-space: pre-wrap'>{_e(match['text'])}</span>"
        + (" <small>(the line is longer than shown)</small>" if match["clipped"] else "")
        + "</li>"
        for match in part["matches"]
    )
    if part["status"] in ("unavailable", "ocr_required"):
        rows_html = ""
    elif rows:
        rows_html = f"<h3>Exact passages</h3><ul class='list'>{rows}</ul>"
    else:
        rows_html = "<p>Those words were not found in the text that was read.</p>"
    more = "<p>There may be more matches than shown.</p>" if part["limited"] else ""
    return head + rows_html + more + _question(fields, words)


def selected_post(call: Call | None, form: dict[str, str]) -> bytes:
    """One button of the attachment page. Each is at most one signed Core call for the picked message or the one picked attachment."""
    message = {"message": form.get("message", ""), "version": form.get("version", "")}
    if call is None:
        return _page(f"<p class='empty'>{_e(REFUSALS['connection'])}</p>")
    if not message_link(message["message"], message["version"]):
        return _page("", "Nothing was read: that message reference is not valid.")
    if form.get("action") in ("allow", "stop", "list"):
        return _message_action(call, message, form["action"])
    return _attachment_action(call, message, form)


def _message_action(call: Call, message: dict[str, str], action: str) -> bytes:
    """Turn attachment review on or off, or list the picked message's attachments."""
    if action == "list":
        reply = call(LIST_PATH, {"source_id": message["message"], "expected_body": message["version"]})
    else:
        reply = call(ACCESS_PATH, {"enabled": action == "allow"})
    if "result" not in reply:
        return _page(_start(call, message), _refusal(reply))
    return _page(_choices(reply["result"], message) if action == "list" else _start(call, message))


def _attachment_action(call: Call, message: dict[str, str], form: dict[str, str]) -> bytes:
    """Preview, find words in, or close the one picked attachment."""
    action, ticket, part = form.get("action", ""), form.get("ticket", ""), form.get("part", "")
    words = " ".join(form.get("query", "").split())[:FIND_LIMIT]
    if action not in ("preview", "find", "close") or not TICKET.fullmatch(ticket) or not PART.fullmatch(part) or (action == "find" and not words):
        return _page(_start(call, message), "Nothing was read: that form was not complete.")
    fields = message | {"ticket": ticket, "part": part}
    path = [int(index) for index in part.split(".") if index]
    if action == "close":
        reply = call(CLOSE_PATH, {"ticket": ticket})
        return _page(_start(call, message), "The review is closed." if "result" in reply else _refusal(reply))
    if action == "preview":
        reply = call(PREVIEW_PATH, {"ticket": ticket, "path": path})
    else:
        reply = call(FIND_PATH, {"ticket": ticket, "paths": [path], "query": words})
    if "result" not in reply:
        return _page(_start(call, message), _refusal(reply))
    return _page(_preview(reply["result"], fields) if action == "preview" else _found(reply["result"], fields, words))
