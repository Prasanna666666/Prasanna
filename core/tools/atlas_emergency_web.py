"""UC-045: one owner-reviewed, manually delivered emergency snapshot.

The caller must gate every route behind Atlas's existing local owner checks and send
responses with no-store. There is no source lookup, delivery, live grant, or file
write here. A reviewed draft and an encrypted download are each single-use and
expire in memory. The access code is never stored alongside the downloadable packet.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from html import escape
from time import monotonic

from atlas_shell import close_shell, open_shell
from atlas_style import CSS, field_error, field_error_attributes

from atlas_core.emergency_packet import open_packet, seal_packet

ROUTE = "/emergency"
REVIEW = f"{ROUTE}/review"
EDIT = f"{ROUTE}/edit"
EXPORT = f"{ROUTE}/export"
DOWNLOAD = f"{ROUTE}/download"
CANCEL = f"{ROUTE}/cancel"
POSTS = frozenset({REVIEW, EDIT, EXPORT, DOWNLOAD, CANCEL})
MAX_FORM = 160 * 1024  # percent-encoded UTF-8 of a 16 KiB note, plus form fields
REVIEW_TTL = 600
FILENAME = "emergency.atlasemergency"
INVALID = "That review is no longer available. Start a new packet. Nothing was sent."
_NOTE = "Enter only what your trusted person needs. Atlas does not include your records automatically or grant access to them."
_PAGE_CSS = """
.emergency{max-width:760px;margin:0 auto}
.emergency .packet{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:clamp(16px,3vw,30px);margin:18px 0}
.emergency textarea{width:100%;min-height:180px;resize:vertical}
.emergency .snapshot{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.55;border:1px solid var(--line);border-radius:var(--radius);padding:16px}
.emergency .packet-actions{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-top:18px}
.emergency .code{display:block;white-space:pre-wrap;overflow-wrap:anywhere;font:1rem/1.5 ui-monospace,monospace;padding:14px;border:1px solid var(--line);border-radius:var(--radius);user-select:all}
.emergency .steps{font-weight:600;color:var(--muted)}
"""


def _e(value: str) -> str:
    return escape(value, quote=True)


@dataclass(frozen=True)
class Reply:
    """An HTTP reply with its body, status code and content type."""

    body: bytes = field(repr=False)
    status: int = 200
    kind: str = "text/html; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Review:
    packet: bytes = field(repr=False)
    code: str = field(repr=False)
    token: str = field(repr=False)
    expires: float


@dataclass(frozen=True)
class _Download:
    packet: bytes = field(repr=False)
    token: str = field(repr=False)
    expires: float


class Workflow:
    """One local owner's transient packet review. A new review replaces an older one."""

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._review: _Review | None = None
        self._download: _Download | None = None

    def _expire(self) -> None:
        now = self._clock()
        if self._review is not None and self._review.expires <= now:
            self._review = None
        if self._download is not None and self._download.expires <= now:
            self._download = None

    def prepare(self, instructions: str) -> str:
        # The existing writer validates plain text and seals the exact UTF-8 bytes.
        # No clear note is retained in the workflow between requests.
        """Seal the instructions into a packet and return a one-time token for the review."""
        packet, code = seal_packet(instructions)
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._review = _Review(packet, code, token, self._clock() + REVIEW_TTL)
            self._download = None
        return token

    def edit(self, token: str) -> str | None:
        """Return the review for a token, or None when the token is no longer valid."""
        with self._lock:
            self._expire()
            review = self._review
            if review is None or not secrets.compare_digest(review.token, token):
                return None
            self._review = None
            return open_packet(review.packet, review.code)

    def export(self, token: str) -> tuple[str, str] | None:
        """Return the export name and content for a token, or None when it is not valid."""
        with self._lock:
            self._expire()
            review = self._review
            if review is None or not secrets.compare_digest(review.token, token):
                return None
            self._review = None
            download_token = secrets.token_urlsafe(24)
            self._download = _Download(review.packet, download_token, self._clock() + REVIEW_TTL)
            return review.code, download_token

    def download(self, token: str) -> bytes | None:
        """Return the downloadable bytes for a token, or None when it is not valid."""
        with self._lock:
            self._expire()
            download = self._download
            if download is None or not secrets.compare_digest(download.token, token):
                return None
            self._download = None
            return download.packet

    def cancel(self, token: str) -> bool:
        """Drop the review for a token; return True when the token matched and was dropped."""
        with self._lock:
            self._expire()
            if self._review is not None and secrets.compare_digest(self._review.token, token):
                self._review = None
                return True
            if self._download is not None and secrets.compare_digest(self._download.token, token):
                self._download = None
                return True
            return False

    def close(self) -> None:
        """Forget the current review and download."""
        with self._lock:
            self._review = None
            self._download = None


def _page(content: str, status: int = 200) -> Reply:
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>Emergency packet · Atlas</title><style>{CSS}{_PAGE_CSS}</style></head><body>{open_shell('settings')}"
        f"<div class='emergency'><h1>Emergency packet</h1>{content}</div>{close_shell()}</body></html>"
    )
    return Reply(html.encode("utf-8"), status)


def _button(path: str, token: str, label: str) -> str:
    return f"<form method='post' action='{path}'><input type='hidden' name='token' value='{_e(token)}'><button type='submit'>{label}</button></form>"


def page(note: str = "", error: str = "") -> Reply:
    """Render the emergency instructions page, with an optional note or error."""
    alert = field_error("instructions-error", error) if error else ""
    attrs = field_error_attributes("instructions-error") if error else ""
    return _page(
        f"<p>{_NOTE}</p><p class='steps'>1 Write · 2 Review · 3 Save encrypted file</p>{alert}"
        "<section class='packet'><h2>Write your instructions</h2>"
        f"<form method='post' action='{REVIEW}'><label for='instructions'>Emergency instructions</label>"
        f"<textarea id='instructions' name='instructions' required maxlength='16384' autocomplete='off' spellcheck='false'{attrs}>\n{_e(note)}</textarea>"
        "<p><small>Plain text, up to 16 KiB. Line endings are standardised to newlines. Only the exact text you review will enter the packet.</small></p>"
        "<button type='submit'>Review packet</button></form></section>"
        "<p>The recipient opens the file with its separately supplied code using the separate offline Atlas emergency reader (visual reader where available, or its terminal reader). "
        "Atlas never sends anything. <a href='/settings'>Back to Settings</a>.</p>",
        400 if error else 200,
    )


def _review_page(note: str, token: str) -> Reply:
    return _page(
        "<p class='steps'>1 Write · 2 Review · 3 Save encrypted file</p>"
        "<section class='packet'><h2>Review the exact snapshot</h2><p>No other records will be included. "
        "Only save it if these instructions are suitable for your trusted person.</p>"
        f"<div class='snapshot' aria-label='Reviewed instructions'>{_e(note)}</div><div class='packet-actions'>"
        f"{_button(EXPORT, token, 'Create encrypted packet')}{_button(EDIT, token, 'Edit instructions')}{_button(CANCEL, token, 'Cancel')}"
        "</div></section><p>This review expires in 10 minutes. Nothing has been saved or sent.</p>"
    )


def _export_page(code: str, token: str) -> Reply:
    return _page(
        "<p class='steps'>1 Write · 2 Review · 3 Save encrypted file</p>"
        "<section class='packet'><h2>Your encrypted packet is ready</h2>"
        "<p>Keep this access code separately from the file. The local Atlas server will not retain or show it again after this response.</p>"
        f"<code class='code'>{_e(code)}</code><div class='packet-actions'>{_button(DOWNLOAD, token, 'Download encrypted packet')}"
        f"{_button(CANCEL, token, 'Discard download')}</div></section>"
        "<p>Only the encrypted snapshot can be downloaded, once within 10 minutes. This page does not send anything. "
        "The recipient must have both the file and the code; neither grants live Atlas access.</p>"
    )


def _invalid() -> Reply:
    return _page(f"<p role='alert'>{INVALID}</p><p><a href='{ROUTE}'>Start a new packet</a></p>", 409)


def handle(path: str, form: Mapping[str, str], workflow: Workflow) -> Reply:  # noqa: PLR0911 - one result per POST route
    """Handle a bounded owner-authenticated POST. Never accept edited text at export."""
    if path == REVIEW:
        note = form.get("instructions", "").replace("\r\n", "\n").replace("\r", "\n")
        try:
            token = workflow.prepare(note)
        except ValueError:
            return page(note[:16384], "Use non-empty plain text of at most 16 KiB.")
        return _review_page(note, token)
    token = form.get("token", "")
    if not token.isascii() or len(token) != 32:  # noqa: PLR2004 - fixed urlsafe token length
        return _invalid()
    if path == EDIT:
        note = workflow.edit(token)
        return _invalid() if note is None else page(note)
    if path == EXPORT:
        result = workflow.export(token)
        return _invalid() if result is None else _export_page(*result)
    if path == DOWNLOAD:
        packet = workflow.download(token)
        if packet is None:
            return _invalid()
        return Reply(packet, kind="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{FILENAME}"'})
    if path == CANCEL:
        return _page(f"<p>Discarded. Atlas sent nothing.</p><a href='{ROUTE}'>Start a new packet</a>") if workflow.cancel(token) else _invalid()
    return _invalid()
