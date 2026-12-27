"""Search the owner's connected Gmail from the local website (MAIL-09): a search page, a results list, and a read page.

Every call goes through ProviderMailConnect.find / read / original, which use the same connection fences as the signed API. The ticket in the link is the session's own single-use selection key; nothing else about the account is shown or stored here.

Home also uses this module (MAIL-01, MAIL-02, UC-047, PRD-Q05): a mail request typed in the question box is read by fixed rules (never a model), the
provider is asked on demand with plain words, the few messages it returns are matched, sorted and filtered here by exact rules, and each result is cited
with its stored From header, its quoted earlier text kept apart. Nothing is indexed.

The owner may then pick one result and ask the local model about it (MAIL-09, PRD-Q05). That answer is the Core's existing provider-mail path: the Core's
own Gmail sign-in, search, preview and ask routes, over the signed link. The website sends the Core the search words and the question, never mail text,
and the Core's message is used only when its original bytes are the ones the owner picked. Only quotes the Core verified as exact are shown.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from typing import Any, NamedTuple
from urllib.parse import quote, urlencode

import atlas_chat_web as chat_web
from atlas_mail_connect_web import OWNER
from atlas_mail_web import _notice, _page, entry_page, first_value, search_form, valid_day
from atlas_style import field_error, field_error_attributes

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


MAX_QUESTION = 400  # the Core's own limit for a question about one message
MAX_PICKS = 50
# PRD-Q05: the bounds of one lookup. The provider port returns one page of 8 and never follows its next page, so more is found only by more
# searches. 5 searches are at most 40 originals fetched (within MAX_PICKS) and 5 search tickets (the session keeps 12, so a second lookup of the
# same Ask does not drop the first one's). The time budget keeps a slow provider from holding the page through all of them.
MAIL_SEARCHES = 5
MAIL_SECONDS = 12.0  # checked between requests: one request already sent is waited for
MAX_QUERY_BYTES = 160  # the provider search's own limit for the whole query
SIGN_IN = "https://accounts.google.com/"


class Pick(NamedTuple):
    """A chosen mail search result: its phrase, hash and subject."""

    phrase: str
    sha256: str
    subject: str
    question: str


Picks = dict[tuple[str, int], Pick]


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _notice_for(error: BaseException) -> str:
    return FAILED.get(str(error), FALLBACK)


def search_page(connect: object, params: dict[str, list[str]]) -> bytes:
    """Render the Gmail search page for the query in the request."""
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
    """Render one Gmail message from a ticket and position, or an error page."""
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
MAX_PHRASE_BYTES = MAX_QUERY_BYTES  # the words of a first search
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
        "When Gmail has more matches than one search returns, Atlas searches a few more times, adding any sender and dates, "
        "all the words together, or an older-than time. "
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


@dataclass
class Lookup:
    """What one bounded lookup read. Each message carries the ticket, position and query that found it."""

    messages: list[dict[str, Any]]
    queries: list[str]  # every search sent, in order
    partial: bool  # Gmail has or may have matches that were not read
    unread: int
    stopped: str  # why further searching ended while more may remain; empty when it did not
    current: Callable[[], bool]  # the delivery fence of everything read


def _narrowed(phrase: str, extra: str) -> str:
    """The phrase with a further condition; alternatives are bracketed so the condition applies to all of them."""
    return f"({phrase}) {extra}" if " OR " in phrase else f"{phrase} {extra}"


def _operators(sender: str | None, since: str | None, until: str | None) -> str:
    """The typed sender and dates as Gmail conditions, a day wider on each side for time zones. The exact rules still filter here."""
    found = []
    words = re.findall(r"[\w@.+-]+", sender or "")
    if words:
        found.append(f"from:({' '.join(words)})" if len(words) > 1 else f"from:{words[0]}")
    if since:
        found.append(f"after:{date.fromisoformat(since) - timedelta(days=1):%Y/%m/%d}")
    if until:
        found.append(f"before:{date.fromisoformat(until) + timedelta(days=2):%Y/%m/%d}")
    return " ".join(found)


@dataclass
class _Reading:
    """What the searches of one lookup have read so far."""

    seen: dict[str, dict[str, Any]] = field(default_factory=dict)  # by message id: a message found twice is kept once
    fences: list[Callable[[], bool]] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    unread: int = 0
    stopped: str = ""


def _too_long() -> str:
    return f"Atlas stopped at its {MAIL_SECONDS:g}-second limit."


def _search(connect: Any, query: str, state: _Reading, deadline: float | None) -> tuple[list[float], bool] | None:
    """One provider search and the originals it returned: (their dates, whether Gmail has more). The first search (no deadline) fails as a
    whole; a later one that fails only ends the lookup (None). Losing the connection always raises."""
    try:
        ticket, count, more = connect.find(OWNER, PROVIDER, query, owner_current=lambda: True)
    except (OSError, ValueError) as error:
        if deadline is None or str(error) in _EXPIRED:
            raise
        state.stopped = "A further search failed."
        return None
    state.queries.append(query)
    dates: list[float] = []
    for position in range(1, min(count, MAX_RESULTS) + 1):
        if deadline is not None and time.monotonic() > deadline:
            state.stopped = _too_long()
            return dates, True
        try:
            identity, raw, fence = connect.original(OWNER, PROVIDER, ticket, position, owner_current=lambda: True)
            message = ms.from_original(identity, raw)
        except ms.MailSearchError:
            state.unread += 1
            continue
        except OSError as error:
            if str(error) in _EXPIRED:
                raise
            state.unread += 1
            continue
        state.fences.append(fence)
        if message["date"]:
            dates.append(datetime.fromisoformat(message["date"]).timestamp())
        state.seen.setdefault(identity, message | {"ticket": ticket, "position": position, "query": query})
    return dates, more


def _lookup(connect: Any, phrase: str, narrower: str = "") -> Lookup:
    """Bounded provider searches and the originals of what they returned (never the mailbox). The first search is the phrase. Only when Gmail
    says there are more: the narrower search, then the same search for messages older than the oldest one read, until Gmail has no more, the
    search or time limit is reached, or no older cut-off can be made."""
    deadline = time.monotonic() + MAIL_SECONDS
    state = _Reading()
    waiting: list[tuple[str, str, int | None]] = [(phrase, phrase, None)]  # (query to send, what it continues, older than this time)
    partial = False
    while waiting:
        query, base, before = waiting.pop(0)
        first = not state.queries
        if not first and (len(state.queries) >= MAIL_SEARCHES or time.monotonic() > deadline):
            state.stopped = f"Atlas stops after {MAIL_SEARCHES} searches." if len(state.queries) >= MAIL_SEARCHES else _too_long()
            break
        result = _search(connect, query, state, None if first else deadline)
        if result is None:
            break
        dates, more = result
        if base == phrase:  # the widest search decides whether everything Gmail matched was returned
            partial = more
            if not more:
                break
        if first and narrower and narrower != phrase and len(narrower.encode()) <= MAX_QUERY_BYTES:
            waiting.append((narrower, narrower, None))
        oldest = int(min(dates)) + 1 if dates else None  # + 1: messages of the same second are asked for again, and kept once
        if more and oldest is not None and (before is None or oldest < before):
            older = _narrowed(base, f"before:{oldest}")
            if len(older.encode()) <= MAX_QUERY_BYTES:
                waiting.append((older, base, oldest))

    def current() -> bool:  # every selection read from still stands (or, with nothing read, the connection)
        return all(fence() for fence in state.fences) if state.fences else connected(connect)

    return Lookup(list(state.seen.values()), state.queries, partial, state.unread, state.stopped if partial else "", current)


def _excerpt(text: str, patterns: list[re.Pattern[str]]) -> str:
    """An exact slice of the text around the first word found, at most EXCERPT characters."""
    found = [m.start() for p in patterns if (m := p.search(text))]
    start = max(0, min(found, default=0) - EXCERPT // 3)
    return text[start : start + EXCERPT]


def _attachment_lines(message: dict[str, Any], hits: list[dict[str, str]]) -> str:
    """MAIL-03: the exact attachment lines that matched, each with a link to the text kept for that attachment."""
    rows = ""
    for hit in hits:
        link = urlencode({"ticket": message["ticket"], "n": message["position"], "name": hit["attachment"]})
        rows += (
            f"<p><small>Attachment {_e(hit['attachment'])}</small><br><span class='quote' style='white-space: pre-wrap'>{_e(hit['line'])}</span> "
            f"<a href='/mail/attachment?{_e(link)}'>Preview</a></p>"
        )
    return rows


def _cited(message: dict[str, Any], patterns: list[re.Pattern[str]], ask: bool = False, attachments: list[dict[str, str]] | None = None) -> str:
    """One result: the stored From header, then exact text, with a quoted or forwarded earlier email kept apart. No author is inferred for it."""
    body, ticket = message["body"], message["ticket"]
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
        f" · {_e(message['date'][:10] or 'no date')} · Gmail message ID {_e(message['id'])}</small>{passages}{_attachment_lines(message, attachments or [])}"
        f"<a href='/mail/gmail/read?ticket={quote(ticket)}&amp;n={message['position']}'>Open message</a>"
        + (f" · <a href='/mail/gmail/ask?ticket={quote(ticket)}&amp;n={message['position']}'>Ask about this message</a>" if ask and message["body"] else "")
        + "</li>"
    )


def _coverage(found: Lookup, attachments: bool = False) -> str:
    more = " Gmail has or may have more matches than were read; use more specific words." if found.partial else ""
    stopped = f" {found.stopped}" if found.stopped else ""
    older = (
        " Older messages were asked for by date, so a message whose Date header is far from when it arrived can be missed."
        if any("before:" in query for query in found.queries[1:])
        else ""
    )
    lost = f" {found.unread} time(s) a returned message could not be read, so it was not searched." if found.unread else ""
    kept = (
        "their attachment text was searched on this computer and is kept there encrypted"
        if attachments
        else "attachment text was not searched (it is off until its separate safety check has passed) and nothing was indexed"
    )
    return (
        f"<p><small>{len(found.messages)} message(s) read, only those Gmail returned for {len(found.queries)} search(es), at most 8 messages each; "
        f"{kept}.{more}{stopped}{older}{lost}</small></p>"
    )


def _sent(found: Lookup) -> str:
    return f"<p>Sent to Gmail: {'; then '.join(_e(query) for query in found.queries)}</p>"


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


_PICKS_LOCK = threading.Lock()  # request threads share Site.mail_picks: insert and eviction happen together, under this lock


def _keep(picks: Picks | None, messages: list[dict[str, Any]], question: str) -> None:
    """What a later pick needs, in memory only: the words that found the message, a digest of its original bytes, its subject and the question."""
    if picks is None:
        return
    with _PICKS_LOCK:
        for message in messages:
            picks[(message["ticket"], message["position"])] = Pick(
                message["query"], hashlib.sha256(message["raw"]).hexdigest(), message["subject"], question[:MAX_QUESTION]
            )
        while len(picks) > MAX_PICKS:
            del picks[next(iter(picks))]


def _not_searched(skipped: list[dict[str, str]]) -> str:
    """MAIL-03: every attachment that was not read, or only in part, with the reason."""
    rows = "".join(f"<li>{_e(row['attachment'])}: {_e(row['reason'].replace('_', ' '))}</li>" for row in skipped[:MAX_PICKS])
    return f"<h3>Attachments not fully searched</h3><ul>{rows}</ul>" if rows else ""


def request_block(  # noqa: PLR0911 - one page part; each return is a refusal or the result
    connect: object,
    request: ms.MailRequest,
    ticked: bool,
    picks: Picks | None = None,
    question: str = "",
    index: ms.AttachmentIndex | None = None,
) -> str:
    """MAIL-01 / MAIL-02 from the question box: say how the request was understood and, only with the owner's tick, search Gmail by those rules.
    With an `index` (qualified attachment text only) the attachments of the messages read are searched too (MAIL-03, MAIL-04)."""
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
        operators = _operators(request.sender, request.since, request.until)
        found = _lookup(connect, phrase, _narrowed(phrase, operators) if operators else "")
    except (OSError, ValueError) as error:
        return heading + _alert(_notice_for(error))
    try:
        result = ms.run(
            found.messages,
            ms.Query(request.words, request.excluded),
            index,
            sort=request.sort,
            descending=request.descending,
            filters=ms.Filters(since=request.since, until=request.until, sender=request.sender, with_attachments=request.with_attachments),
        )
    except ms.MailSearchError as error:
        return heading + _alert(f"Search not run: {error.code.replace('_', ' ')}.")
    except (OSError, ValueError):
        return heading + _alert("The attachment text could not be read or kept on this computer. Nothing is shown.")
    by_id = {message["id"]: message for message in found.messages}
    patterns = ms.Query((), ()).patterns(request.words)
    _keep(picks, [by_id[hit["id"]] for hit in result["hits"]], question)
    rows = "".join(_cited(by_id[hit["id"]], patterns, picks is not None, hit["attachment_hits"]) for hit in result["hits"])
    listing = f"<ol class='results'>{rows}</ol>" if rows else "<p role='status'>No message Gmail returned matches.</p>"
    if not found.current():  # the connection was withdrawn while the messages were read: show nothing of them
        return heading + _alert(FAILED["mail_connection_unavailable"])
    return (
        f"{heading}{_sent(found)}"
        f"<p>{result['total']} match(es) among {len(found.messages)} message(s) read. No answer was written by a model.</p>{listing}"
        f"<p><small>The rules were applied only to the messages read.</small></p>{_not_searched(result['not_searched'])}{_coverage(found, index is not None)}"
    )


def _page_request(params: dict[str, list[str]]) -> ms.MailRequest:
    """The Mail page's form as the same rules a typed request becomes."""
    query, sender = first_value(params, "q").strip(), first_value(params, "sender").strip()
    since, until = first_value(params, "since"), first_value(params, "until")
    if not all(valid_day(day) for day in (since, until)):
        return ms.MailRequest(problem="A date is not a valid day.")
    try:
        words = ms.parse_query(query) if query else ms.Query((), ())
    except ms.MailSearchError as error:
        return ms.MailRequest(problem=f"Search not run: {error.code.replace('_', ' ')}.")
    if not words.words and not sender:
        return ms.MailRequest(problem="Type a word the message must hold, or a sender.")
    sort = first_value(params, "sort", "date")
    return ms.MailRequest(
        words.words,
        words.excluded,
        sender or None,
        since or None,
        until or None,
        first_value(params, "attachments") == "1",
        sort if sort in ms.SORTS else "date",
        first_value(params, "order", "desc") != "asc",
    )


def mail_page(connect: object, params: dict[str, list[str]], picks: Picks, index: ms.AttachmentIndex | None) -> bytes:
    """MAIL-01, MAIL-03: the Mail page of a connected Gmail. Nothing is sent until the owner presses Search; the form says what is sent."""
    body = (
        "<p>Gmail is connected on this computer. Pressing Search sends your words (or the sender), and any dates, to Gmail; every rule is then applied "
        "on this computer to the messages it returns.</p>" + search_form(params)
    )
    if first_value(params, "q").strip() or first_value(params, "sender").strip():
        body += request_block(connect, _page_request(params), True, picks, "", index)
    if index is None:
        body += "<p><small>Attachment text is off: it waits for its separate safety check. Messages with attachments can still be found.</small></p>"
    else:
        body += "<form method='post' action='/mail/purge'><button type='submit' class='ghost'>Delete kept attachment text</button></form>"
    links = (
        "<p class='pill-row'><a href='/mail/connect'>Disconnect or reconnect Gmail</a><a href='/connections'>All connections</a>"
        "<a href='/home'>Ask in the Home chat box</a></p>"
    )
    return _page("Mail", body + links)


def attachment_page(connect: object, index: ms.AttachmentIndex | None, params: dict[str, list[str]]) -> bytes:
    """MAIL-03 / MAIL-04: one attachment's kept text. The picked message is fetched again, so a changed message is read again, never shown stale."""
    ticket, number = first_value(params, "ticket")[:200], first_value(params, "n")
    position = int(number) if number.isdecimal() and len(number) <= 3 else 0  # noqa: PLR2004
    if index is None:
        return _page("Attachment", _notice("Attachment text is off on this computer. Nothing was read."))
    try:
        identity, raw, fence = connect.original(OWNER, PROVIDER, ticket, position, owner_current=lambda: True)  # type: ignore[attr-defined]
    except (OSError, ValueError) as error:
        return _page("Attachment", _notice(_notice_for(error)))
    try:
        entries = index.ensure(identity, hashlib.sha256(raw).hexdigest(), raw)
    except OSError:
        return _page("Attachment", _notice("Attachments could not be read on this computer."))
    if not fence():
        return _page("Attachment", _notice(FAILED["mail_connection_unavailable"]))
    return entry_page(entries, first_value(params, "name"))


def question_words(question: str) -> list[str]:
    """The words of a question worth looking up: no short or filler words, each once, at most MAX_QUESTION_WORDS."""
    found = [w for w in re.findall(r"[^\W_]+", question.casefold()) if len(w) >= 3 and w not in _QUESTION_WORDS]  # noqa: PLR2004
    return _fitting(list(dict.fromkeys(found))[:MAX_QUESTION_WORDS], " OR ")[1]


MODEL_CHOICE = "/v1/model-choice"
CHAT_PLAN = "/v1/chat/plan"
_ALLOWED_LINE = re.compile(r"^Sources the owner allows: (.+)$", re.MULTILINE)


def local_tool_model(link: Any) -> Callable[[str, str], str] | None:
    """CHAT-01 / MAIL-09: the installed local model as the chat's lookup planner, or None when the Core lists no eligible model.

    The Core's planning route gives the model the question and the source names only, with the Core's planning instructions, and checks the
    reply. The accepted lookups are returned in the plan shape that the caller checks again before anything is read."""
    state = None if link is None else link.fetch(MODEL_CHOICE)
    if not isinstance(state, dict) or not state.get("eligible"):
        return None

    def choose(question: str, prompt: str) -> str:
        named = _ALLOWED_LINE.search(prompt)
        if named is None or not question_words(question):
            return ""
        reply = link.post(CHAT_PLAN, {"question": " ".join(question.split()), "sources": named.group(1).split(", ")})
        if not isinstance(reply, dict) or reply.get("status") != "planned":
            return ""
        return json.dumps({"lookups": reply["lookups"]})

    return choose


def on_demand(connect: object, words: list[str]) -> str:
    """PRD-Q05: with nothing indexed, one provider lookup for a question's words; each result holds at least one of them and is cited exactly."""
    heading = "<h3>Gmail, looked up just now</h3>"
    if not words:
        return heading + "<p role='status'>The question has no word to look up, so nothing was sent to Gmail.</p>"
    sent = " OR ".join(words)
    try:
        found = _lookup(connect, sent, " ".join(words))  # narrower: messages holding all the words
        held = {hit["id"] for word in words for hit in ms.run(found.messages, f'"{word}"')["hits"]}
    except ms.MailSearchError as error:
        return heading + _alert(f"Mail was not looked up: {error.code.replace('_', ' ')}.")
    except (OSError, ValueError) as error:
        return heading + _alert(_notice_for(error))
    patterns = ms.Query((), ()).patterns(words)
    ordered = sorted((m for m in found.messages if m["id"] in held), key=lambda m: m["date"], reverse=True)
    rows = "".join(_cited(message, patterns) for message in ordered)
    listing = f"<ol class='results'>{rows}</ol>" if rows else "<p role='status'>No message Gmail returned holds these words.</p>"
    if not found.current():
        return heading + _alert(FAILED["mail_connection_unavailable"])
    return f"{heading}{_sent(found)}{listing}{_coverage(found)}"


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


@dataclass(frozen=True)
class ToolRead:
    """One checked mail_search of an Ask. `lines` are the exact lines the local model may quote (empty when nothing was read); `html` is the
    section without any model answer; `permitted` is still true while the Gmail connection and every selection read from stand."""

    words: list[str]
    lines: list[_Line]
    html: str
    permitted: Callable[[], bool]


def tool_read(connect: object, request: ToolRequest, question: str) -> ToolRead:
    """CHAT-01 / PRD-Q05: run one checked mail_search request. The model's words go to Gmail; the sender and dates filter here by exact rules.
    Nothing is answered here: the caller writes one cited answer over the lines of every source."""
    heading = "<h3>Gmail, looked up for your question</h3>"
    words = _fitting(request.words, " OR ")[1]
    if not words:
        return ToolRead([], [], heading + _alert("There is no word that can be sent to Gmail. Nothing was searched."), lambda: True)
    sent = " OR ".join(words)
    filters = ms.Filters(since=request.since, until=request.until, sender=request.sender)
    try:
        operators = _operators(request.sender, request.since, request.until)
        found = _lookup(connect, sent, _narrowed(sent, operators) if operators else " ".join(words))
        held = {hit["id"] for word in words for hit in ms.run(found.messages, f'"{word}"', filters=filters)["hits"]}
    except ms.MailSearchError as error:
        return ToolRead([], [], heading + _alert(f"Mail was not looked up: {error.code.replace('_', ' ')}."), lambda: True)
    except (OSError, ValueError) as error:
        return ToolRead([], [], heading + _alert(_notice_for(error)), lambda: True)
    patterns = ms.Query((), ()).patterns(words)
    ordered = sorted((m for m in found.messages if m["id"] in held), key=lambda m: m["date"], reverse=True)
    rows = "".join(_cited(message, patterns) for message in ordered)
    listing = f"<ol class='results'>{rows}</ol>" if rows else "<p role='status'>No message Gmail returned matches.</p>"
    lines = [line for message in ordered for line in _lines(message, patterns)]
    narrowed = "".join(
        f" {label}: {_e(value)}." for label, value in (("Sender contains", request.sender), ("From", request.since), ("Up to", request.until)) if value
    )
    html = f"{heading}{_sent(found)}{f'<p>Filtered here.{narrowed}</p>' if narrowed else ''}{listing}{_coverage(found)}"
    return ToolRead(words, lines, html, found.current)


def research_lines(connect: object, request: ToolRequest) -> chat_web.Found:
    """PRD-Q05: one checked mail lookup for a research Ask; the same words, filters and permission rules as `tool_lookup`."""
    name = "Gmail"
    words = _fitting(request.words, " OR ")[1]
    if not words:
        return chat_web.Found(name, [], "unavailable: no word could be sent to Gmail.", False)
    sent = " OR ".join(words)
    try:
        found = _lookup(connect, sent, " ".join(words))
        held = {hit["id"] for word in words for hit in ms.run(found.messages, f'"{word}"')["hits"]}
    except ms.MailSearchError as error:
        return chat_web.Found(name, [], f"unavailable: {error.code.replace('_', ' ')}.", False)
    except (OSError, ValueError) as error:
        return chat_web.Found(name, [], f"unavailable: {_notice_for(error)}", False)
    patterns = ms.Query((), ()).patterns(words)
    ordered = sorted((m for m in found.messages if m["id"] in held), key=lambda m: m["date"], reverse=True)
    lines = [line for message in ordered for line in _lines(message, patterns)]
    complete = not (found.partial or found.unread)
    note = f"sent \u201c{sent}\u201d; {len(ordered)} message(s) matched" + ("." if complete else "; partial: Gmail may hold more.")
    return chat_web.Found(name, lines, note, complete, found.current)


# ---- one picked message, answered by the Core's local model ---------------------------------------------------------------------------------
NO_CORE = "The Core is not running, so no answer can be written. Start Atlas with its launcher."
NO_CLIENT = (
    "No answer can be written yet: the Core has no registered Google desktop client ID. "
    "Set ATLAS_GMAIL_DESKTOP_CLIENT to that public ID before starting Atlas with its launcher."
)
NOT_PICKED = "That message is no longer selected. Ask for your mail again on Home."


def core_state(link: Any) -> str:
    """The Core's own Gmail sign-in: not_configured, not_connected, waiting or connected; empty when the Core did not say."""
    reply = None if link is None else link.mail("status", {})
    return str(reply.get("status", "")) if reply else ""


def core_check(link: Any) -> tuple[tuple[datetime | None, bool], str, bool]:
    """UC-027: from the Core's status reply, its own last check (time, not connected now), account, and whether the time could not be
    stored. A missing or malformed time shows nothing rather than a guess."""
    reply = None if link is None else link.mail("status", {})
    if not reply:
        return (None, False), "", False
    account, unsaved = str(reply.get("account") or ""), reply.get("last_check_saved") is False
    try:
        when = datetime.fromisoformat(str(reply.get("last_check")))
    except ValueError:
        return (None, False), account, unsaved
    return (when, reply.get("status") != "connected"), account, unsaved


def core_sign_in(link: Any) -> str:
    """Start the Core's Gmail sign-in (read-only scope). Returns Google's sign-in address, or empty when it did not start."""
    reply = None if link is None else link.mail("begin", {})
    url = str(reply.get("authorization_url", "")) if reply else ""
    return url if url.startswith(SIGN_IN) else ""


def core_sign_out(link: Any) -> bool:
    """Drop the Core's Gmail sign-in too. False when the Core still says it is signed in."""
    if link is None:
        return True
    link.mail("disconnect", {})
    return core_state(link) not in ("connected", "waiting")


def _ask_page(body: str) -> bytes:
    return _page("Ask about one message", body + "<p><a href='/home'>Back to Home</a></p>")


def _question_form(ticket: str, position: int, question: str, error_id: str = "") -> str:
    attrs = field_error_attributes(error_id) if error_id else ""
    return (
        "<form method='post' action='/mail/gmail/ask'>"
        f"<input type='hidden' name='ticket' value='{_e(ticket)}'><input type='hidden' name='n' value='{position}'>"
        f"<label>Your question <input type='text' name='question' value='{_e(question)}' required maxlength='{MAX_QUESTION}' size='60'{attrs}></label> "
        "<button type='submit'>Answer from this message</button></form>"
        "<p><small>Atlas sends the same search words to Gmail again to fetch this message for the local model. Your question is not sent to Gmail. "
        "Only exact quotes from the message are shown; no other message, file or source is used.</small></p>"
    )


def _picked(connect: object, picks: Picks, values: dict[str, str]) -> tuple[str, int, Pick] | None:
    ticket, number = values.get("ticket", "")[:200], values.get("n", "")
    position = int(number) if number.isdecimal() and len(number) <= 3 else 0  # noqa: PLR2004
    pick = picks.get((ticket, position))
    return None if pick is None or not connected(connect) else (ticket, position, pick)


def ask_page(connect: object, link: Any, picks: Picks, values: dict[str, str]) -> bytes:
    """The question box for one picked message, or what is missing before the Core can answer. Nothing is sent to Gmail."""
    found = _picked(connect, picks, values)
    if found is None:
        return _ask_page(_alert(NOT_PICKED))
    ticket, position, pick = found
    head = f"<p><strong>{_e(pick.subject)}</strong></p>"
    state = core_state(link)
    here = f"/mail/gmail/ask?ticket={quote(ticket)}&amp;n={position}"
    if state == "connected":
        return _ask_page(head + _question_form(ticket, position, pick.question))
    if state == "not_configured":
        return _ask_page(head + _alert(NO_CLIENT))
    if state == "waiting":
        return _ask_page(head + f"<p>Waiting for Google. Finish the sign-in, then <a href='{here}'>check again</a>.</p>")
    if state == "not_connected":
        return _ask_page(
            head + "<p>The local model reads mail only through Atlas's Core, which has its own Gmail sign-in (read only; it cannot send, change or delete). "
            f"Sign in once, then <a href='{here}'>come back to this message</a>.</p>"
            "<form method='post' action='/mail/gmail/answers'><button type='submit'>Sign in to Gmail for answers</button></form>"
        )
    return _ask_page(head + _alert(NO_CORE))


def _core_answer(link: Any, pick: Pick, question: str) -> dict[str, Any] | str:
    """The Core's verified quotes for the picked message, or the sentence saying why there are none."""
    matches = link.mail("search", {"query": pick.phrase})
    if not matches:
        return "The Core could not search Gmail. Try again."
    for position in range(1, int(matches.get("count", 0)) + 1):
        preview = link.mail("preview", {"ticket": matches["ticket"], "position": position})
        if preview and preview.get("original_sha256") == pick.sha256:
            body = {"ticket": matches["ticket"], "position": position, "original_sha256": pick.sha256, "question": question}
            return link.mail("ask", body) or "The Core did not answer. The local model may be unavailable, or the message or sign-in changed. Try again."
    return "The Core did not find this exact message in the Gmail account it is signed in to. Nothing was given to the model."


def _answer_block(reply: dict[str, Any] | str) -> str:
    """The Core's verified exact quotes, or why none are shown."""
    if isinstance(reply, str):
        return _alert(reply)
    quotes = reply.get("quotes") if reply.get("status") == "verified_quotes" else None
    if not quotes:
        return "<p role='status'>The local model's answer could not be verified against this message, so nothing is shown.</p>"
    shown = "".join(f"<blockquote class='quote' style='white-space: pre-wrap'>{_e(value)}</blockquote>" for value in quotes)
    return (
        "<h2>Answer: exact quotes from this message</h2>"
        + shown
        + "<p><small>Chosen by the local model and checked to be exact text of this one message. The words are the sender's, not checked facts. "
        "Attachments and other messages were not read.</small></p>"
    )


def ask_post(connect: object, link: Any, picks: Picks, form: dict[str, str]) -> bytes:
    """Answer the owner's question about the picked message through the Core. Only verified exact quotes are shown."""
    found = _picked(connect, picks, form)
    if found is None:
        return _ask_page(_alert(NOT_PICKED))
    ticket, position, pick = found
    question = form.get("question", "").strip()
    invalid = not 1 <= len(question) <= MAX_QUESTION or not question.isprintable()
    head = f"<p><strong>{_e(pick.subject)}</strong></p>" + _question_form(ticket, position, question[:MAX_QUESTION], "question-error" if invalid else "")
    if invalid:
        return _ask_page(head + field_error("question-error", f"Type a question of at most {MAX_QUESTION} characters on one line."))
    if core_state(link) != "connected":
        return ask_page(connect, link, picks, form)
    reply = _core_answer(link, pick, question)
    if not connected(connect):  # disconnected while the model was reading: show nothing of the message
        return _ask_page(_alert(FAILED["mail_connection_unavailable"]))
    return _ask_page(head + _answer_block(reply))
