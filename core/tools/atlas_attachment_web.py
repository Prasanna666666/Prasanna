"""The website's UC-L05 owner review page for recognised document text (`/attachments/review`).

Drafts come from the Core (POST /v1/library/scan-drafts, scope "documents"); the owner searches for words and sees each page's
recognised line with its confidence. Confirm posts the Core's review (POST /v1/library/scan-drafts/review) bound to that exact text
(file, page, scan version and draft digest). Nothing is kept on the website and nothing is answered from unconfirmed text.
Correction (saving different text) has no Core route yet, so the page does not offer it.
"""

from __future__ import annotations

import html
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
