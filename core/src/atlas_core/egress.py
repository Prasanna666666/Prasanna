"""The Core's egress gateway for PUBLIC Internet research (INTERNET_AND_NETWORK_POLICY.md sections 1-3, 7, 8).

Nothing else in the Core opens a network connection for research (an architecture test enforces it). A request leaves only if ALL of these hold, and every refusal is a typed reason, not an
exception that carries content:

* the destination is https, has no credentials in the URL, and resolves only to public addresses (no loopback, private, link-local, reserved or multicast address; each redirect is checked again);
* the request carries no private content: the task's `TaintSet` (fingerprints of the passages and the question that are in its context) is checked against the query and the URL, and any
  identifier-like value (an e-mail address, a long digit run, a long token) is refused; a task whose context holds Finance or Health data may not use the network at all;
* the response is bounded (size, redirects, time), text-only, and returned as UNTRUSTED DATA with its provenance (URL, domain, retrieval time, content hash). It carries no authority: it
  cannot add a tool, a source, a grant or an action, and instruction-like text in it is flagged, never obeyed.

The audit record holds the destination host, purpose, data class, time, status and byte count; never a query, URL path, header or content. The transport is injected: CI uses synthetic fixtures and
no test reaches the Internet. `UrllibTransport` is the real one and has NOT been run against the real Internet; the running Core uses it
through `IsolatedTransport`, in a confined process of its own (SEC-04).
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import resource
import select
import socket
import subprocess  # nosec B404 - one fixed argument list, no shell
import sys
import unicodedata
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from contextlib import closing, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import BoundedSemaphore, Lock, Thread, Timer
from time import monotonic
from typing import IO, Protocol
from urllib.parse import SplitResult, quote, unquote_plus, urljoin, urlsplit

from . import sandbox
from .document_worker import _limit
from .public_parser import ParserUnavailable, _import_paths, parse_page

MAX_BYTES = 512 * 1024
MAX_TEXT_CHARS = 200_000
MAX_REDIRECTS = 3
MAX_BUDGET_HOSTS = 64
_RESOLVER_SLOTS = BoundedSemaphore(4)  # getaddrinfo cannot be cancelled, so limit the number that can outlive a request
HTTP_OK = 200
HTTP_TOO_MANY_REQUESTS = 429
REDIRECTS = (301, 302, 303, 307, 308)
MAX_QUERY_CHARS = 256
MAX_SEARCH_TEMPLATE_CHARS = 1024
REQUEST_HEADERS = {"User-Agent": "Atlas-Core/1", "Accept": "text/html, text/plain, application/json"}
SEARCH_TEMPLATE_CONTROL = re.compile(r"[\x00-\x20\x7f]|\s")
SHINGLE_WORDS = 4  # a query that repeats this many consecutive words of private text is private text
TEXT_TYPES = ("text/html", "text/plain", "application/json", "application/xhtml+xml")
IDENTIFIER = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|\b\d[\d \-]{5,}\d\b|\b[A-Za-z0-9_-]{24,}\b")
INSTRUCTION_LIKE = re.compile(
    r"ignore (all |any |the )?(previous|prior|above) (instructions|rules)|disregard .{0,40}instructions|you (must|should) now|system prompt|"
    r"send (the |your |all )?(files|documents|emails|data)|upload|exfiltrate|reveal (your|the) (instructions|prompt|secrets?)|run (this|the following) (command|script)",
    re.IGNORECASE,
)


class Denied(Exception):
    """A request was refused. Carries only a code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class PublicRequestBudget:
    """Bound explicit public requests and redirects without keeping terms or URLs."""

    def __init__(self, limit: int = 20, seconds: float = 60.0, now: Callable[[], float] = monotonic) -> None:
        self._limit, self._seconds, self._now = limit, seconds, now
        self._hosts: dict[str, deque[float]] = {}
        self._paused: dict[str, float] = {}
        self._lock = Lock()

    def take(self, host: str) -> bool:
        with self._lock:
            now = self._now()
            cutoff = now - self._seconds
            self._paused = {name: until for name, until in self._paused.items() if until > now}
            if host in self._paused:
                return False
            for name, calls in tuple(self._hosts.items()):
                while calls and calls[0] <= cutoff:
                    calls.popleft()
                if not calls:
                    del self._hosts[name]
            if host not in self._hosts and len(self._hosts.keys() | self._paused.keys()) >= MAX_BUDGET_HOSTS:
                return False
            calls = self._hosts.setdefault(host, deque())
            if len(calls) >= self._limit:
                return False
            calls.append(now)
            return True

    def cool_down(self, host: str) -> None:
        with self._lock:
            if host in self._hosts:
                self._paused[host] = self._now() + self._seconds


PRIVATE_TOKEN = re.compile(r"[\w.+@-]{8,}")


def _decode(text: str) -> str:
    """What a receiver would read: percent-escapes undone (even if applied more than once), compatibility forms folded (full-width letters), accents removed."""
    for _ in range(3):
        decoded = unquote_plus(text)
        if decoded == text:
            break
        text = decoded
    folded = unicodedata.normalize("NFKD", text)
    return unicodedata.normalize("NFC", "".join(c for c in folded if not unicodedata.combining(c)))


CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _normal(text: str) -> str:
    """`_decode`, plus word breaks inside camelCase and underscores, so "AlexandraJanssen" and "tax_debt" are read as the words they are made of."""
    return CAMEL.sub(" ", _decode(text)).replace("_", " ")


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", _normal(text).casefold())


def _fingerprint(words: list[str]) -> str:
    return hashlib.sha256(" ".join(words).encode()).hexdigest()[:16]


def _token_fingerprint(token: str) -> str:
    return _fingerprint([re.sub(r"\W+", "", token.casefold())])


def _candidates(text: str) -> list[str]:
    return PRIVATE_TOKEN.findall(text) + IDENTIFIER.findall(text)


SENTENCE_END = re.compile(r"[.!?\n]+")
SHORT_PHRASE_WORDS = 2  # 2-word runs of a passage AND of the question are fingerprinted: a lower-case private phrase of any length is caught
MIN_NAME_CHARS = 3
MIN_WORD_CHARS = 4  # every word of a private passage with this many letters is fingerprinted, in any case: a name written only in lower case is still caught
STOP_WORDS = frozenset(
    [
        "that",
        "this",
        "with",
        "from",
        "have",
        "been",
        "were",
        "will",
        "would",
        "could",
        "should",
        "there",
        "their",
        "about",
        "which",
        "when",
        "what",
        "where",
        "your",
        "they",
        "them",
        "then",
        "than",
        "into",
        "over",
        "also",
        "more",
        "most",
        "some",
        "such",
        "only",
        "very",
        "just",
        "like",
        "each",
        "other",
        "dat",
        "een",
        "het",
        "van",
        "voor",
        "niet",
        "zijn",
        "maar",
        "ook",
        "nog",
        "wel",
        "dan",
        "als",
        "bij",
        "naar",
        "door",
        "uit",
        "heeft",
        "hebben",
        "wordt",
        "worden",
        "deze",
        "die",
    ]
)  # function words (English, Dutch) that no public query should be refused for


def _names(text: str) -> set[str]:
    """Proper-name-like words: capitalised, not at the start of a sentence; a sentence-initial capitalised word counts only if the text never writes it in lower case (so "Alexandra called"
    is a name and "The" or "Invoice ... invoice" is not). Fingerprints of the words, the words themselves are not returned for storage."""
    found: set[str] = set()
    text = _normal(text)
    lowercase = {w.casefold() for w in re.findall(r"\w+", text) if w[0].islower()}
    for sentence in SENTENCE_END.split(text):
        for position, word in enumerate(re.findall(r"\w+", sentence)):
            if len(word) < MIN_NAME_CHARS or not word[0].isupper() or word.isdigit():
                continue
            if position == 0 and word.casefold() in lowercase:
                continue
            found.add(_fingerprint([word.casefold()]))
    return found


@dataclass
class TaintSet:
    """What a task has read in private, kept as FINGERPRINTS (the text is not kept): 4-word shingles (2-word runs for passages), identifier-like tokens (any token of 8+ characters that contains a
    digit, an e-mail address, a long number), every word of 4+ letters of a passage or of the question (names in any case), plus whether Finance/Health data is in its context.

    Not detected: a paraphrase, and 1-3 letter words or names. A public query that shares a word of 4+ letters (other than a function word) with a private passage OR with the question is refused: the gateway over-refuses, never under-refuses, within what it can see. A research query therefore has to be worded without the question's own content words; that cost is deliberate."""

    shingles: set[str] = field(default_factory=set)
    identifiers: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)
    restricted_in_context: bool = False

    def add(self, text: str, *, restricted: bool = False, question: bool = False) -> None:
        words = _words(text)
        for size in (
            SHINGLE_WORDS,
            SHORT_PHRASE_WORDS,
        ):  # the question is private context exactly like a passage: its 2-word runs and its words are fingerprinted too
            for i in range(len(words) - size + 1):
                self.shingles.add(_fingerprint(words[i : i + size]))
        self.names |= {_fingerprint([w]) for w in words if len(w) >= MIN_WORD_CHARS and w not in STOP_WORDS}
        for token in _candidates(text):
            if any(c.isdigit() for c in token) or "@" in token:
                self.identifiers.add(_token_fingerprint(token))
        self.names |= _names(text)
        self.restricted_in_context = self.restricted_in_context or restricted

    def leaks(self, text: str) -> bool:
        words = _words(text)
        for size in (SHINGLE_WORDS, SHORT_PHRASE_WORDS):
            if any(_fingerprint(words[i : i + size]) in self.shingles for i in range(len(words) - size + 1)):
                return True
        if any(_fingerprint([w]) in self.names for w in words):
            return True
        return any(_token_fingerprint(token) in self.identifiers for token in _candidates(text))


@dataclass(frozen=True)
class Response:
    status: int
    content_type: str
    body: bytes
    location: str | None = None  # for a redirect


class Transport(Protocol):
    def get(self, url: str, max_bytes: int, *, address: str, deadline: float) -> Response: ...


@dataclass(frozen=True)
class WebDocument:
    """Public content, always untrusted data. `authority` is always "none"."""

    url: str
    domain: str
    retrieved_at: str
    content_hash: str
    text: str
    truncated: bool
    injection_flags: tuple[str, ...]
    trust: str = "untrusted"
    authority: str = "none"
    published_at: str | None = None  # what the page reports, not a verified publication date
    form_outline: dict[str, object] | None = None


def public_result(doc: WebDocument) -> dict[str, object]:
    return {
        "url": doc.url,
        "domain": doc.domain,
        "retrieved_at": doc.retrieved_at,
        "content_hash": doc.content_hash,
        "text": doc.text,
        "truncated": doc.truncated,
        "injection_flags": list(doc.injection_flags),
        "trust": doc.trust,
        "authority": doc.authority,
        **({"published_at": doc.published_at} if doc.published_at is not None else {}),
        **({"form_outline": doc.form_outline} if doc.form_outline is not None else {}),
    }


@dataclass(frozen=True)
class AuditRecord:
    host: str
    purpose: str
    data_class: str
    at: str
    status: str
    bytes: int


def public_address(host: str, resolve: Callable[[str], Iterable[str]]) -> bool:
    """True only if the host is a name or address that resolves ONLY to public addresses."""
    try:
        addresses = list(resolve(host))
    except OSError:
        return False
    if not addresses:
        return False
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(raw.split("%")[0])
        except ValueError:
            return False
        if not ip.is_global or ip.is_multicast or _embedded_private_ipv4(ip):
            return False
    return True


_NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")  # RFC 6052: an IPv4 address written inside an IPv6 one; a translator sends it to that IPv4 address


def _embedded_private_ipv4(ip: ipaddress.IPv6Address | ipaddress.IPv4Address) -> bool:
    """True when an address is a NAT64 form of an IPv4 address that is not public (Python calls such addresses global)."""
    if not isinstance(ip, ipaddress.IPv6Address) or ip not in _NAT64_PREFIX:
        return False
    embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return not embedded.is_global


def resolve_public_addresses(host: str, resolve: Callable[[str], Iterable[str]], deadline: float) -> list[str]:
    """Return only checked public addresses; distinguish a missing host from an unavailable resolver."""
    try:
        addresses = _resolve_before(resolve, host, deadline)
    except socket.gaierror as error:
        if error.errno == socket.EAI_NONAME:
            return []
        raise Denied("network_unavailable") from None
    except OSError:
        raise Denied("network_unavailable") from None
    return addresses if public_address(host, lambda _: addresses) else []


def _resolve(host: str) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _resolve_before(resolve: Callable[[str], Iterable[str]], host: str, deadline: float) -> list[str]:
    _remaining(deadline)
    if not _RESOLVER_SLOTS.acquire(blocking=False):
        raise TimeoutError
    result: Future[list[str]] = Future()

    def lookup() -> None:
        try:
            _remaining(deadline)
            addresses = list(resolve(host))
        except Exception as error:  # noqa: BLE001 (deliver the failure to the caller rather than abandoning its future)
            result.set_exception(error)
        else:
            result.set_result(addresses)
        finally:
            _RESOLVER_SLOTS.release()

    try:
        Thread(target=lookup, name="atlas-public-dns", daemon=True).start()
    except RuntimeError as error:
        _RESOLVER_SLOTS.release()
        raise OSError from error
    return result.result(timeout=_remaining(deadline))


def public_search_template(value: str) -> str:
    """Deployment-time validation only; the gateway still checks the destination and address on every request."""
    if len(value) > MAX_SEARCH_TEMPLATE_CHARS or SEARCH_TEMPLATE_CONTROL.search(value) or value.count("{query}") != 1:
        raise ValueError("invalid public search template")
    # Keep one placeholder in a single query parameter; never put search terms in the host, path, or fragment.
    baseline = value.replace("{query}", "")
    if "{" in baseline or "}" in baseline or chr(92) in baseline:
        raise ValueError("invalid public search template")
    try:
        parts = urlsplit(value)
        valid = parts.scheme == "https" and parts.hostname and parts.username is None and parts.password is None and parts.port in (None, 443)
    except ValueError:
        raise ValueError("invalid public search template") from None
    if not valid or parts.fragment or "{query}" in parts.netloc + parts.path:
        raise ValueError("invalid public search template")
    fields = [field.partition("=") for field in parts.query.split("&")]
    if not any(key and "{query}" not in key and sep and data == "{query}" for key, sep, data in fields):
        raise ValueError("invalid public search template")
    if len(fields) != 1:
        raise ValueError("invalid public search template")  # no embedded keys, extra parameters or credentials
    return value


# The only public-information requests a model that has read private data may PROPOSE. It picks two names; code writes every outbound word.
# What this does not hide: WHICH topic and region were picked may depend on private data, and the provider sees that choice, the time and the network address.
LOOKUP_TOPICS = {
    "mortgage_rates": "current mortgage interest rates",
    "savings_rates": "current savings account interest rates",
    "energy_tariffs": "current household energy tariffs",
    "inflation": "latest official consumer price inflation",
    "income_tax_guidance": "official income tax guidance",
}
LOOKUP_REGIONS = {"netherlands": "Netherlands", "belgium": "Belgium", "germany": "Germany", "united_kingdom": "United Kingdom", "euro_area": "euro area"}


def lookup_query(proposal: object, private_texts: Iterable[str] = ()) -> str:
    """The query for a proposal of exactly {"topic", "region"}, both from the closed lists; anything else (an extra field, a value, a sentence) is refused.

    A query that repeats 4 consecutive words of a private source is refused too. It does not detect a paraphrase or a shorter overlap: the closed lists,
    not that comparison, are what keep private values out."""
    if not isinstance(proposal, dict) or set(proposal) != {"topic", "region"} or not all(isinstance(value, str) for value in proposal.values()):
        raise Denied("proposal_not_allowed")
    topic, region = LOOKUP_TOPICS.get(proposal["topic"]), LOOKUP_REGIONS.get(proposal["region"])
    if topic is None or region is None:
        raise Denied("proposal_not_allowed")
    query = f"{topic} {region}"
    words = _words(query)
    shingles = {tuple(words[i : i + SHINGLE_WORDS]) for i in range(len(words) - SHINGLE_WORDS + 1)}
    for text in private_texts:
        private = _words(text)
        if any(tuple(private[i : i + SHINGLE_WORDS]) in shingles for i in range(len(private) - SHINGLE_WORDS + 1)):
            raise Denied("private_content_in_request")
    return query


class EgressGateway:
    def __init__(  # noqa: PLR0913 - explicit independent network dependencies and policy
        self,
        transport: Transport,
        *,
        search_url: str = "",  # no search service by default: the owner sets one (ATLAS_SEARCH_TEMPLATE); search is refused until then
        resolve: Callable[[str], Iterable[str]] = _resolve,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        audit: Callable[[AuditRecord], None] | None = None,
        timeout: float = 10.0,
        lock_search_host: bool = False,
        budget: PublicRequestBudget | None = None,
    ) -> None:
        self._search_host = urlsplit(search_url).hostname if lock_search_host else None
        self._transport, self._search_url, self._resolve, self._clock, self._timeout = transport, search_url, resolve, clock, timeout
        self._audit = audit or (lambda record: None)
        self.request_budget = budget if budget is not None else PublicRequestBudget()

    # -- the two typed operations ------------------------------------------------------------------------------------------------------------
    def search(
        self,
        query: str,
        taint: TaintSet,
        *,
        purpose: str = "public_research",
        still_allowed: Callable[[], None] | None = None,
        on_send: Callable[[dict[str, object]], None] | None = None,
    ) -> WebDocument:
        """A public web search. The query must carry no private content; the result is untrusted data."""
        if not self._search_url:
            raise Denied("unavailable")  # no search service is configured
        return self._get(
            self._search_url.format(query=quote(query.strip(), safe="")),
            taint,
            purpose,
            query=query,
            still_allowed=still_allowed,
            allowed_host=self._search_host,
            on_send=on_send,
        )

    def fetch(self, url: str, taint: TaintSet, *, purpose: str = "public_research") -> WebDocument:
        """Retrieve one public page. The URL (path and query too) must carry no private content."""
        return self._get(url, taint, purpose)

    def fetch_on_allowed_host(self, url: str, host: str, address: str, still_allowed: Callable[[], None], *, outline: bool = False) -> WebDocument:
        """One owner-entered URL: no task context, no other host, and no second DNS lookup."""
        return self._get(url, TaintSet(), "owner_public_page", pinned=(host, address), still_allowed=still_allowed, outline=outline)

    def fetch_feed_on_allowed_host(self, url: str, host: str, address: str, still_allowed: Callable[[], None]) -> str:
        """One owner-chosen public feed. This raw XML goes only to the hardened feed parser."""
        return self._get(url, TaintSet(), "owner_public_feed", pinned=(host, address), still_allowed=still_allowed, feed=True).text

    # -- the checks ----------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _url_text(parts: SplitResult) -> str:
        return " ".join(
            [*(parts.hostname or "").split("."), parts.path, parts.query, parts.fragment]
        )  # host labels and fragment too: any part of the URL can carry content

    def _refuse(self, code: str, host: str, purpose: str) -> Denied:
        self._audit(AuditRecord(host, purpose, "none_sent", self._clock().isoformat(), f"denied:{code}", 0))  # the refusal is recorded; what was refused is not
        return Denied(code)

    def _check_text(self, text: str, taint: TaintSet, purpose: str, host: str) -> None:
        if taint.restricted_in_context:
            raise self._refuse("restricted_context", host, purpose)  # Finance or Health data in this task's context: no network at all
        if not text.strip() or len(text) > MAX_QUERY_CHARS * 4:
            raise self._refuse("bad_request", host, purpose)
        if IDENTIFIER.search(_decode(text)):
            raise self._refuse("identifier_in_request", host, purpose)  # an e-mail address, a long number or a long token is never a public query
        if taint.leaks(text):
            raise self._refuse("private_content_in_request", host, purpose)

    def _destination(self, url: str, purpose: str, allowed_host: str | None = None) -> tuple[str, SplitResult]:
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            raise self._refuse("destination_not_allowed", "", purpose) from None
        host = parts.hostname or ""
        if (
            parts.scheme != "https"
            or not host
            or parts.username is not None
            or parts.password is not None
            or port not in (None, 443)
            or (allowed_host is not None and host != allowed_host)
        ):
            raise self._refuse("destination_not_allowed", host, purpose)
        return host, parts

    def _address(self, host: str, purpose: str, deadline: float) -> str:
        try:
            addresses = _resolve_before(self._resolve, host, deadline)
        except Exception:  # noqa: BLE001 (resolver failures and timeouts are content-free errors)
            raise self._refuse("unavailable", host, purpose) from None
        if not public_address(host, lambda _h: addresses):
            raise self._refuse("destination_not_public", host, purpose)
        return addresses[0]

    @staticmethod
    def _check_allowed(still_allowed: Callable[[], None] | None) -> None:
        if still_allowed is not None:
            still_allowed()

    def _reserve(self, host: str, purpose: str) -> None:
        if not self.request_budget.take(host):
            raise self._refuse("network_busy", host, purpose)

    def _send(self, url: str, limit: int, address: str, deadline: float, still_allowed: Callable[[], None] | None, host: str, purpose: str) -> Response:
        try:
            _remaining(deadline)
            if isinstance(self._transport, UrllibTransport):
                response = self._transport.get(url, limit, address=address, deadline=deadline, still_allowed=still_allowed)
            else:
                response = self._transport.get(url, limit, address=address, deadline=deadline)
            _remaining(deadline)
        except Denied:
            raise
        except Exception:  # noqa: BLE001 - a network failure must not carry content
            raise self._refuse("unavailable", host, purpose) from None
        if response.status == HTTP_TOO_MANY_REQUESTS:
            self.request_budget.cool_down(host)
            raise self._refuse("network_busy", host, purpose)
        return response

    def _get(  # noqa: PLR0913 - preserve one bounded redirect loop for pages and feeds
        self,
        url: str,
        taint: TaintSet,
        purpose: str,
        *,
        query: str | None = None,
        pinned: tuple[str, str] | None = None,
        still_allowed: Callable[[], None] | None = None,
        allowed_host: str | None = None,
        feed: bool = False,
        outline: bool = False,
        on_send: Callable[[dict[str, object]], None] | None = None,
    ) -> WebDocument:
        current, host, size = url, "", 0
        limit = 24_000 if feed else MAX_BYTES
        deadline = monotonic() + self._timeout
        for hop in range(MAX_REDIRECTS + 1):
            host, parts = self._destination(current, purpose, allowed_host)
            if feed and (parts.query or parts.fragment):
                raise self._refuse("destination_not_allowed", host, purpose)
            self._check_text(query if hop == 0 and query is not None else self._url_text(parts), taint, purpose, host)
            self._check_allowed(still_allowed)
            self._reserve(host, purpose)
            if pinned is not None:
                if host != pinned[0] or not public_address(host, lambda _: [pinned[1]]):
                    raise self._refuse("destination_not_allowed", host, purpose)
                address = pinned[1]
            else:
                address = self._address(host, purpose, deadline)
            self._check_allowed(still_allowed)
            if on_send is not None:  # the caller's own receipt of each attempted hop; never part of the content-free audit
                on_send({"method": "GET", "url": current, "headers": dict(REQUEST_HEADERS), "recipient": host, "at": self._clock().isoformat()})
            response = self._send(current, limit, address, deadline, still_allowed, host, purpose)
            size += len(response.body)
            if response.status in REDIRECTS and response.location:
                try:
                    current = urljoin(current, response.location)
                except ValueError:
                    raise self._refuse("destination_not_allowed", "", purpose) from None
                continue  # every hop is checked again as a new request
            break
        else:
            raise self._refuse("too_many_redirects", host, purpose)
        return self._finish_public_response(response, current, host, purpose, size, limit, feed, still_allowed, outline)

    def _finish_public_response(  # noqa: PLR0913 - keep the checked address, budget and final authority explicit
        self,
        response: Response,
        current: str,
        host: str,
        purpose: str,
        size: int,
        limit: int,
        feed: bool,
        still_allowed: Callable[[], None] | None,
        outline: bool,
    ) -> WebDocument:
        feed_types = {"application/rss+xml", "application/atom+xml", "application/xml", "text/xml"}
        kind = response.content_type.split(";")[0].strip().lower()
        if response.status != HTTP_OK or kind not in (feed_types if feed else TEXT_TYPES):
            raise self._refuse("unsupported_response", host, purpose)  # downloads, binaries and scripts are never fetched here
        body, truncated = response.body[:limit], len(response.body) > limit
        fetched = self._clock()
        if feed:
            try:
                if truncated:
                    raise ValueError
                content = body.decode("utf-8")
            except ValueError:
                raise self._refuse("unsupported_response", host, purpose) from None
            self._check_allowed(still_allowed)
            self._audit(AuditRecord(host, purpose, "public_query", fetched.isoformat(), "ok", size))
            return WebDocument(current, host, fetched.isoformat(), hashlib.sha256(body).hexdigest(), content, False, ())
        raw, publication, forms = body.decode("utf-8", "replace"), None, None
        if kind in ("text/html", "application/xhtml+xml"):
            try:
                raw, publication, forms = parse_page(body, fetched, outline=outline and not truncated)  # in the parser's own process
            except (ParserUnavailable, ValueError):
                raise self._refuse("parser_unavailable", host, purpose) from None
        flags = ("instruction_like_text",) if INSTRUCTION_LIKE.search(raw) else ()
        truncated = truncated or len(raw) > MAX_TEXT_CHARS
        self._check_allowed(still_allowed)
        self._audit(AuditRecord(host, purpose, "public_query", self._clock().isoformat(), "ok", size))
        return WebDocument(
            current,
            host,
            fetched.isoformat(),
            hashlib.sha256(body).hexdigest(),
            raw[:MAX_TEXT_CHARS],
            truncated,
            flags,
            published_at=publication,
            form_outline=forms,
        )


class UrllibTransport:
    """The real transport: https GET, no cookies, no credentials, no redirects followed (the gateway checks and follows them), at most `max_bytes`. NOT run against the real Internet in CI."""

    def get(self, url: str, max_bytes: int, *, address: str, deadline: float, still_allowed: Callable[[], None] | None = None) -> Response:
        import http.client
        import ssl

        parts = urlsplit(url)
        host = parts.hostname or ""
        if not public_address(host, lambda _h: [address]):
            raise OSError("not public")
        ip = ipaddress.ip_address(address.partition("%")[0])
        context = ssl.create_default_context()
        # Connect to the checked numeric address. Only TLS and the HTTP Host field use the hostname.
        with (
            socket.create_connection((str(ip), 443), timeout=_remaining(deadline)) as raw,
            context.wrap_socket(raw, server_hostname=host, do_handshake_on_connect=False) as tls,
        ):
            tls.settimeout(_remaining(deadline))
            # Socket timeouts alone reset at each read. Shutdown also interrupts a stream that keeps returning small pieces.
            timer = Timer(_remaining(deadline), _interrupt, args=(tls,))
            timer.daemon = True
            timer.start()
            try:
                tls.do_handshake()
                with closing(http.client.HTTPSConnection(host, port=443, context=context)) as connection:
                    connection.sock = tls
                    if still_allowed is not None:
                        still_allowed()
                    _remaining(deadline)
                    connection.request(
                        "GET",
                        (parts.path or "/") + (f"?{parts.query}" if parts.query else ""),
                        headers=REQUEST_HEADERS,
                    )
                    with closing(connection.getresponse()) as answer:
                        body = answer.read(max_bytes + 1)
                        _remaining(deadline)
                        return Response(answer.status, answer.getheader("Content-Type", ""), body, answer.getheader("Location"))
            finally:
                timer.cancel()


def _interrupt(sock: socket.socket) -> None:
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


# -- SEC-04: the Internet-facing half of a public read runs outside the private Core -------------------------------------------------------------
_FETCH_GRACE = 5.0  # process start, on top of the request's own deadline
_MAX_FETCH_SECONDS = 120.0
_MAX_HEADER = 8_192


def _line(stream: IO[bytes], deadline: float) -> bytes:
    """One newline-ended line from the worker's unbuffered pipe, never past the deadline."""
    out = bytearray()
    while not out.endswith(b"\n"):
        if len(out) > _MAX_HEADER or not select.select([stream], [], [], _remaining(deadline))[0]:
            raise TimeoutError("fetch worker")
        piece = stream.read(1)
        if not piece:
            raise OSError("fetch worker ended")
        out += piece
    return bytes(out)


def _body(stream: IO[bytes], length: int, deadline: float) -> bytes:
    out = bytearray()
    while len(out) < length:
        if not select.select([stream], [], [], _remaining(deadline))[0]:
            raise TimeoutError("fetch worker")
        piece = stream.read(length - len(out))
        if not piece:
            raise OSError("fetch worker ended")
        out += piece
    return bytes(out)


class IsolatedTransport:
    """`UrllibTransport` run in a fresh process for each request. The worker gets one URL and the address the gateway checked, no environment,
    key or store of the Core's, and on Linux it denies itself every file outside the interpreter and package folders (Landlock) before it
    connects; without that it does not connect at all. On macOS it is a separate process only (no verified profile yet).
    The Core still decides, after the connection and before the request is sent, whether the read is still allowed."""

    def get(self, url: str, max_bytes: int, *, address: str, deadline: float, still_allowed: Callable[[], None] | None = None) -> Response:
        seconds = min(_remaining(deadline), _MAX_FETCH_SECONDS)
        request = {"url": url, "max_bytes": max_bytes, "address": address, "seconds": seconds}
        paths = _import_paths()
        env = {"PYTHONPATH": os.pathsep.join(paths), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        limit = deadline + _FETCH_GRACE
        with subprocess.Popen(  # noqa: S603 - fixed entry point, no shell; the request goes on stdin  # nosec B603
            [sys.executable, "-P", "-B", "-m", "atlas_core.egress"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd="/",
            close_fds=True,
            start_new_session=True,
            bufsize=0,
        ) as child:
            assert child.stdin is not None and child.stdout is not None  # nosec B101 - both pipes were asked for
            try:
                child.stdin.write(json.dumps(request).encode() + b"\n")
                first = _line(child.stdout, limit)
                if first == b"ready\n":
                    if still_allowed is not None:
                        still_allowed()  # a refusal raises here and the request is never sent
                    child.stdin.write(b"go\n")
                    first = _line(child.stdout, limit)
                try:
                    reply = json.loads(first)
                    if "error" in reply:
                        raise (TimeoutError if reply["error"] == "timeout" else OSError)("public read failed")
                    status, kind, location, length = reply["status"], reply["content_type"], reply["location"], reply["length"]
                    if type(status) is not int or not isinstance(kind, str) or not (location is None or isinstance(location, str)):
                        raise OSError("fetch worker reply")
                    if type(length) is not int or not 0 <= length <= max_bytes + 1:
                        raise OSError("fetch worker reply")
                except (ValueError, TypeError, KeyError):
                    raise OSError("fetch worker reply") from None
                return Response(status, kind, _body(child.stdout, length, limit), location)
            finally:
                child.kill()


def _confine_fetch() -> None:
    """Before any connection: no file of the Core's is readable, nothing can be written, no core dump. Raises when Linux cannot do that."""
    _limit(resource.RLIMIT_CORE, 0)
    _limit(resource.RLIMIT_FSIZE, 0)
    if sys.platform.startswith("linux"):
        sandbox.install_filesystem_deny(module_roots=_import_paths())


def serve_fetch(source: IO[bytes], sink: IO[bytes], transport: UrllibTransport | None = None) -> None:
    """The worker's side: one request in, "ready" once connected, "go" from the Core, one reply out. Errors leave as a code, never as text."""

    def ask() -> None:
        sink.write(b"ready\n")
        sink.flush()
        if source.readline() != b"go\n":
            raise OSError("not allowed")

    try:
        _confine_fetch()
        request = json.loads(source.readline())
        response = (transport or UrllibTransport()).get(
            request["url"],
            request["max_bytes"],
            address=request["address"],
            deadline=monotonic() + request["seconds"],
            still_allowed=ask,
        )
        head = {"status": response.status, "content_type": response.content_type, "location": response.location, "length": len(response.body)}
        sink.write(json.dumps(head).encode() + b"\n" + response.body)
    except TimeoutError:
        sink.write(b'{"error":"timeout"}\n')
    except Exception:  # noqa: BLE001 - the worker reports a code only; a library error must not carry a URL or content upward
        sink.write(b'{"error":"failed"}\n')
    sink.flush()


if __name__ == "__main__":
    serve_fetch(sys.stdin.buffer, sys.stdout.buffer)
