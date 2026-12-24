"""Search the owner's connected Gmail from the local website (MAIL-09): a search page, a results list, and a read page.

Every call goes through ProviderMailConnect.find / read / original, which use the same connection fences as the signed API. The ticket in the link is the session's own single-use selection key; nothing else about the account is shown or stored here.

Home also uses this module (MAIL-01, MAIL-02, UC-047, PRD-Q05): a mail request typed in the question box is read by fixed rules (never a model), the
provider is asked on demand with plain words, the few messages it returns are matched, sorted and filtered here by exact rules, and each result is cited
with its stored From header, its quoted earlier text kept apart. Nothing is indexed.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from typing import Any
from urllib.parse import quote

import atlas_chat_web as chat_web
from atlas_mail_connect_web import OWNER
from atlas_mail_web import _page

from atlas_core import mail_search as ms
from atlas_core.chat_plan import ToolRequest
from atlas_core.egress import STOP_WORDS
from atlas_core.mail import body_runs

PROVIDER = "gmail"
MAX_SHOWN = 20_000  # characters of one message shown on the read page
MAX_RESULTS = 50
FAILED = {
    "mail_connection_unavailable": "Gmail is not connected on this computer. Connect it first.",
    "invalid_mail_search": "Use plain words: no quotation marks or backslashes.",
    "mail_selection_changed": "That search has expired. Search again.",
    "mail_selection_unavailable": "That search has expired. Search again.",
    "mail_preview_unavailable": "This message cannot be shown as text.",
}
FALLBACK = "Gmail could not complete that. Try again."


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _notice_for(error: BaseException) -> str:
    return FAILED.get(str(error), FALLBACK)


def search_page(connect: object, params: dict[str, list[str]]) -> bytes:
    query = (params.get("q") or [""])[0][:200].strip()
    form = (
        "<form method='get' action='/mail/gmail'>"
        f"<label>Search Gmail <input type='search' name='q' value='{_e(query)}' size='40' maxlength='200'></label> "
        "<button type='submit'>Search</button></form>"
    )
    body = form + "<p><a href='/mail/connect'>Gmail connection</a></p>"
    if query:
        try:
            ticket, count, partial = connect.find(OWNER, PROVIDER, query, owner_current=lambda: True)  # type: ignore[attr-defined]
        except (OSError, ValueError) as error:
            body += f"<p role='status'><mark>{_e(_notice_for(error))}</mark></p>"
        else:
            if count == 0:
                body += "<p>No messages match.</p>"
            else:
                items = "".join(
                    f"<li><a href='/mail/gmail/read?ticket={quote(ticket)}&amp;n={n}'>Message {n}</a></li>" for n in range(1, min(count, MAX_RESULTS) + 1)
                )
                body += f"<p>{count} message(s) found.</p><ol>{items}</ol>"
                if partial or count > MAX_RESULTS:
                    body += "<p>There may be more matches than shown. Narrow the search.</p>"
    return _page("Search Gmail", body)


def read_page(connect: object, params: dict[str, list[str]]) -> bytes:
    ticket = (params.get("ticket") or [""])[0][:200]
    try:
        position = int((params.get("n") or ["0"])[0])
    except ValueError:
        position = 0
    if not ticket or not 1 <= position <= MAX_RESULTS:
        return _page(
            "Gmail message", "<p role='status'><mark>That message link is not valid. Search again.</mark></p><p><a href='/mail/gmail'>Back to search</a></p>"
        )
    try:
        item, still_delivering = connect.read(OWNER, PROVIDER, ticket, position, owner_current=lambda: True)  # type: ignore[attr-defined]
    except (OSError, ValueError) as error:
        body = f"<p role='status'><mark>{_e(_notice_for(error))}</mark></p>"
    else:
        if not still_delivering():  # the connection was revoked between retrieval and rendering: show nothing of the message
            body = f"<p role='status'><mark>{_e(FAILED['mail_connection_unavailable'])}</mark></p>"
            return _page("Gmail message", body + "<p><a href='/mail/gmail'>Back to search</a></p>")
        subject = getattr(item, "subject", None)
        text = getattr(item, "text", "") or ""
        if getattr(item, "attachment_only", False) or not text:
            body = "<p>This message has no text to show; it may contain only attachments.</p>"
        else:
            shown = text[:MAX_SHOWN]
            note = "" if len(text) <= MAX_SHOWN else f"<p>Showing the first {MAX_SHOWN} characters.</p>"
            body = (f"<p><strong>{_e(subject)}</strong></p>" if subject else "") + f"<pre>{_e(shown)}</pre>" + note
    return _page("Gmail message", body + "<p><a href='/mail/gmail'>Back to search</a></p>")


# ---- Home: provider mail search and the on-demand lookup of an Ask ------------------------------------------------------------------------------
MAX_PHRASE_BYTES = 160  # the provider search's own limit
MAX_QUESTION_WORDS = 8
EXCERPT = 300
_QUESTION_WORDS = STOP_WORDS | frozenset(
    [
        "the",
        "and",
        "for",
        "was",
        "were",
        "are",
        "did",
        "does",
        "how",
        "much",
        "many",
        "who",
        "why",
        "can",
        "has",
        "had",
        "any",
        "all",
        "our",
        "you",
        "its",
        "not",
        "but",
        "get",
        "got",
    ]
)
_EXPIRED = ("mail_connection_unavailable", "mail_selection_unavailable", "mail_selection_changed")


def connected(connect: object) -> bool:
    """Whether Gmail is connected. A local check: nothing is sent and no mail is read."""
    if connect is None:
        return False
    return connect.status(OWNER, PROVIDER, owner_current=lambda: True) == "connected"  # type: ignore[attr-defined]


def home_controls(connect: object) -> str:
    """The Gmail opt-in of the Home question box, with how to type a mail request; empty when Gmail is not connected."""
    if not connected(connect):
        return ""
    return (
        "<p><label><input form='home-ask' type='checkbox' name='also_gmail' value='1'> Also look in my Gmail</label><br>"
        "<small>When ticked, the main words of your question are sent to Gmail if no file or mail is indexed. "
        "For a mail request, the words it requires (or else the sender name) are sent to Gmail. "
        "When not ticked, Ask sends nothing to Gmail. "
        "When the local model chooses the lookup, it picks the search words, and the page shows what was sent.<br>"
        "A mail request looks like: emails from Amy about the boiler, not deposit, with attachments, newest first. "
        'Every word must be in the message; you can also use "a phrase", -word, since, before or between with full dates, sort by sender or subject.'
        "</small></p>"
    )


def _fitting(words: tuple[str, ...] | list[str], joiner: str) -> tuple[str, list[str]]:
    """The words that fit the provider's limit, joined; fewer words only widen an AND search."""
    kept: list[str] = []
    for word in words:
        clean = "".join(c for c in word if c.isprintable() and c not in '"\\').strip()
        if clean and len(joiner.join([*kept, clean]).encode("utf-8", "replace")) <= MAX_PHRASE_BYTES:
            kept.append(clean)
    return joiner.join(kept), kept


def _lookup(connect: Any, phrase: str) -> tuple[list[dict[str, Any]], str, bool, int, Callable[[], bool]]:
    """One provider search and the originals of what it returned (never the mailbox): (messages, ticket, partial, unread, delivery fence)."""
    ticket, count, partial = connect.find(OWNER, PROVIDER, phrase, owner_current=lambda: True)
    messages: list[dict[str, Any]] = []
    unread = 0

    def fence() -> bool:  # replaced by the selection's own fence with the first message read
        return connected(connect)

    for position in range(1, min(count, MAX_RESULTS) + 1):
        try:
            identity, raw, fence = connect.original(OWNER, PROVIDER, ticket, position, owner_current=lambda: True)
            messages.append(ms.from_original(identity, raw) | {"position": position})
        except ms.MailSearchError:
            unread += 1
        except OSError as error:
            if str(error) in _EXPIRED:
                raise
            unread += 1
    return messages, ticket, partial, unread, fence


def _excerpt(text: str, patterns: list[re.Pattern[str]]) -> str:
    """An exact slice of the text around the first word found, at most EXCERPT characters."""
    found = [m.start() for p in patterns if (m := p.search(text))]
    start = max(0, min(found, default=0) - EXCERPT // 3)
    return text[start : start + EXCERPT]


def _cited(message: dict[str, Any], patterns: list[re.Pattern[str]], ticket: str) -> str:
    """One result: the stored From header, then exact text, with a quoted or forwarded earlier email kept apart. No author is inferred for it."""
    body = message["body"]
    runs = body_runs(body)
    shown = [run for run in runs if any(p.search(body[run[0] : run[1]]) for p in patterns)] or [run for run in runs if not run[2]][:1]
    passages = "".join(
        "<p><small>"
        + ("Quoted or forwarded earlier email (Atlas does not say who wrote it)" if quoted else "Message text, not marked as quoted")
        + f"</small><br><span class='quote' style='white-space: pre-wrap'>{_e(_excerpt(body[start:end], patterns))}</span></p>"
        for start, end, quoted in shown[:4]
    )
    if not message["body_read"]:
        passages = "<p><small>This message's text could not be read, so it was not searched.</small></p>"
    return (
        f"<li><strong>{_e(message['subject'])}</strong><br><small>Stored sender (From header): {_e(message['sender'] or 'not recorded')}"
        f" · {_e(message['date'][:10] or 'no date')} · Gmail message ID {_e(message['id'])}</small>{passages}"
        f"<a href='/mail/gmail/read?ticket={quote(ticket)}&amp;n={message['position']}'>Open message</a></li>"
    )


def _coverage(read: int, partial: bool, unread: int) -> str:
    more = " Gmail has or may have more matches than it returned; use more specific words." if partial else ""
    lost = f" {unread} returned message(s) could not be read and were not searched." if unread else ""
    return (
        f"<p><small>{read} message(s) read, only those Gmail returned for this search; attachment text was not searched and nothing was indexed."
        f"{more}{lost}</small></p>"
    )


def _alert(text: str) -> str:
    return f"<p role='alert'>{_e(text)}</p>"


def _understood(request: ms.MailRequest) -> str:
    """The rules one sentence was read as, for the owner to check."""

    def listed(terms: tuple[str, ...]) -> str:
        return ", ".join(f'"{t}"' for t in terms) or "none"

    since, until = request.since, request.until
    dates = f"from {since} to {until}" if since and until else f"from {since}" if since else f"up to {until}" if until else "any"
    order = (
        ("newest first" if request.descending else "oldest first")
        if request.sort == "date"
        else f"by {request.sort}, {'Z to A' if request.descending else 'A to Z'}"
    )
    rows = (
        ("Words required (all, whole words, in sender, subject or text)", listed(request.words)),
        ("Words excluded", listed(request.excluded)),
        ("Sender (From header) contains", f'"{request.sender}"' if request.sender else "any"),
        ("Attachments", "only messages with an attachment" if request.with_attachments else "not filtered"),
        ("Dates (inclusive)", dates),
        ("Order", order),
    )
    return "<p>Atlas understood this as:</p><ul>" + "".join(f"<li>{_e(k)}: {_e(v)}</li>" for k, v in rows) + "</ul>"


def request_block(connect: object, request: ms.MailRequest, ticked: bool) -> str:  # noqa: PLR0911 - one return per refusal
    """MAIL-01 / MAIL-02 from the question box: say how the request was understood and, only with the owner's tick, search Gmail by those rules."""
    heading = "<h2>Your mail request</h2>"
    if request.problem:
        return heading + _alert(f"{request.problem} Nothing was searched and nothing was sent to Gmail.")
    heading += _understood(request)
    if not ticked:
        return heading + "<p role='status'>Nothing was sent to Gmail. To search it, tick \"Also look in my Gmail\" and Ask again.</p>"
    phrase, _ = _fitting(request.words or (request.sender or "",), " ")
    if not phrase:
        return heading + _alert("There is no word that can be sent to Gmail. Nothing was searched.")
    try:
        messages, ticket, partial, unread, current = _lookup(connect, phrase)
        result = ms.run(
            messages,
            ms.Query(request.words, request.excluded),
            sort=request.sort,
            descending=request.descending,
            filters=ms.Filters(since=request.since, until=request.until, sender=request.sender, with_attachments=request.with_attachments),
        )
    except ms.MailSearchError as error:
        return heading + _alert(f"Search not run: {error.code.replace('_', ' ')}.")
    except (OSError, ValueError) as error:
        return heading + _alert(_notice_for(error))
    by_id = {message["id"]: message for message in messages}
    patterns = ms.Query((), ()).patterns(request.words)
    rows = "".join(_cited(by_id[hit["id"]], patterns, ticket) for hit in result["hits"])
    listing = f"<ol class='results'>{rows}</ol>" if rows else "<p role='status'>No message Gmail returned matches.</p>"
    if not current():  # the connection was withdrawn while the messages were read: show nothing of them
        return heading + _alert(FAILED["mail_connection_unavailable"])
    return (
        f"{heading}<p>Sent to Gmail: {_e(phrase)}</p>"
        f"<p>{result['total']} match(es) among {len(messages)} message(s) read. No answer was written by a model.</p>{listing}"
        f"<p><small>Gmail returns at most 8 messages for one search; the rules were applied only to those.</small></p>"
        f"{_coverage(len(messages), partial, unread)}"
    )


def question_words(question: str) -> list[str]:
    """The words of a question worth looking up: no short or filler words, each once, at most MAX_QUESTION_WORDS."""
    found = [w for w in re.findall(r"[^\W_]+", question.casefold()) if len(w) >= 3 and w not in _QUESTION_WORDS]  # noqa: PLR2004
    return _fitting(list(dict.fromkeys(found))[:MAX_QUESTION_WORDS], " OR ")[1]


def on_demand(connect: object, words: list[str]) -> str:
    """PRD-Q05: with nothing indexed, one provider lookup for a question's words; each result holds at least one of them and is cited exactly."""
    heading = "<h3>Gmail, looked up just now</h3>"
    if not words:
        return heading + "<p role='status'>The question has no word to look up, so nothing was sent to Gmail.</p>"
    sent = " OR ".join(words)
    try:
        messages, ticket, partial, unread, current = _lookup(connect, sent)
        found = {hit["id"] for word in words for hit in ms.run(messages, f'"{word}"')["hits"]}
    except ms.MailSearchError as error:
        return heading + _alert(f"Mail was not looked up: {error.code.replace('_', ' ')}.")
    except (OSError, ValueError) as error:
        return heading + _alert(_notice_for(error))
    patterns = ms.Query((), ()).patterns(words)
    ordered = sorted((m for m in messages if m["id"] in found), key=lambda m: m["date"], reverse=True)
    rows = "".join(_cited(message, patterns, ticket) for message in ordered)
    listing = f"<ol class='results'>{rows}</ol>" if rows else "<p role='status'>No message Gmail returned holds these words.</p>"
    if not current():
        return heading + _alert(FAILED["mail_connection_unavailable"])
    return f"{heading}<p>Sent to Gmail: {_e(sent)}</p>{listing}{_coverage(len(messages), partial, unread)}"


@dataclass(frozen=True)
class _Line:
    """One exact line of a returned message, in the shape the cited-answer step reads."""

    excerpt: str
    file: str
    where: str
    line: int


def _lines(message: dict[str, Any], patterns: list[re.Pattern[str]]) -> list[_Line]:
    """Lines the model may quote: the message's own text, never quoted or forwarded earlier mail. Lines holding a word, else the first few."""
    body = message["body"]
    name = f"Gmail message ID {message['id']} ({message['subject']})"
    own = [
        _Line(text.strip(), name, "line", body.count("\n", 0, start) + number)
        for start, end, quoted in body_runs(body)
        if not quoted
        for number, text in enumerate(body[start:end].split("\n"), 1)
        if text.strip()
    ]
    return [row for row in own if any(p.search(row.excerpt) for p in patterns)] or own[:3]


def tool_lookup(connect: object, request: ToolRequest, link: object, question: str) -> str:
    """CHAT-01 / PRD-Q05: run one checked mail_search request. The model's words go to Gmail; the sender and dates filter here by exact rules.
    The local model then answers only with exact quotes from the returned messages, each cited by its message ID."""
    heading = "<h3>Gmail, looked up for your question</h3>"
    words = _fitting(request.words, " OR ")[1]
    if not words:
        return heading + _alert("There is no word that can be sent to Gmail. Nothing was searched.")
    sent = " OR ".join(words)
    filters = ms.Filters(since=request.since, until=request.until, sender=request.sender)
    try:
        messages, ticket, partial, unread, current = _lookup(connect, sent)
        found = {hit["id"] for word in words for hit in ms.run(messages, f'"{word}"', filters=filters)["hits"]}
    except ms.MailSearchError as error:
        return heading + _alert(f"Mail was not looked up: {error.code.replace('_', ' ')}.")
    except (OSError, ValueError) as error:
        return heading + _alert(_notice_for(error))
    patterns = ms.Query((), ()).patterns(words)
    ordered = sorted((m for m in messages if m["id"] in found), key=lambda m: m["date"], reverse=True)
    rows = "".join(_cited(message, patterns, ticket) for message in ordered)
    listing = f"<ol class='results'>{rows}</ol>" if rows else "<p role='status'>No message Gmail returned matches.</p>"
    lines = [line for message in ordered for line in _lines(message, patterns)]
    if not current():  # withdrawn before anything goes to the model
        return heading + _alert(FAILED["mail_connection_unavailable"])
    answer = chat_web._model_answer(link, question.strip(), words, lines, of="mail")
    if not current():  # withdrawn while the model worked: nothing from the mail is shown
        return heading + _alert(FAILED["mail_connection_unavailable"])
    narrowed = "".join(
        f" {label}: {_e(value)}." for label, value in (("Sender contains", request.sender), ("From", request.since), ("Up to", request.until)) if value
    )
    return f"{heading}<p>Sent to Gmail: {_e(sent)}{'.' if narrowed else ''}{narrowed}</p>{answer}{listing}{_coverage(len(messages), partial, unread)}"
