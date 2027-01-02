"""PRD-4-18: provider-native search for calendar, cloud files and work systems. Read-only, on demand, no index, no cache, no writes.

* **Ask the provider, do not copy it.** Each search is one GET to the provider's own search or list endpoint, with the owner's read-only grant and nothing else. Atlas keeps no inbox-like index of events, files or issues.
* **Ids only.** A search returns the provider's item identities for the caller to fetch narrowly later, never item bodies, and never follows a provider's next-page link. A short list is not proof of full coverage, so the selection says when it is partial.
* **Same fences as Mail.** The token is checked before each send, the request is re-checked by `before_send`, the search is refused the moment the connection generation changes, and a result that does not match the expected shape is refused rather than guessed at.
* **Closed providers.** Only the providers listed in `_ENDPOINTS` are reachable. Live provider connection stays with PRD-4-05; tests run against a fake transport.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

from .connector_transport import request

_PAGE_SIZE = 8
_MAX_QUERY_BYTES = 160
_OK = 200
_UNAUTHORIZED = 401
_MESSAGE_ID = re.compile(r"[A-Za-z0-9_+=-]{1,512}")
_TOKEN = re.compile(r"[A-Za-z0-9_.~+/=-]{1,8192}")
_SESSION_IDS = re.compile(r"[A-Za-z0-9._:-]{1,160}")
_GRAPH = "https://graph.microsoft.com/v1.0/me"


@dataclass(frozen=True)
class _Endpoint:
    kind: str
    scope: str
    path: Callable[[str], str]  # built from the validated, percent-safe phrase
    rows: str  # key of the result list in the provider's reply
    partial_keys: tuple[str, ...]  # provider keys that say more results exist


def _gcal(phrase: str) -> str:
    return "https://www.googleapis.com/calendar/v3/calendars/primary/events?" + urlencode(
        {"q": phrase, "maxResults": _PAGE_SIZE, "singleEvents": "true", "showDeleted": "false"}
    )


def _outlook_calendar(phrase: str) -> str:
    odata = phrase.replace("'", "''")
    return f"{_GRAPH}/events?" + urlencode({"$filter": f"contains(subject,'{odata}')", "$top": _PAGE_SIZE, "$select": "id"})


def _drive(phrase: str) -> str:
    query = "fullText contains '" + phrase.replace("'", "\\'") + "' and trashed = false"  # Drive escapes ' with a backslash
    return "https://www.googleapis.com/drive/v3/files?" + urlencode({"q": query, "pageSize": _PAGE_SIZE, "fields": "files(id),nextPageToken"})


def _onedrive(phrase: str) -> str:
    odata = phrase.replace("'", "''")
    return f"{_GRAPH}/drive/root/search(q='{quote(odata, safe='')}')?" + urlencode({"$top": _PAGE_SIZE, "$select": "id"})


def _github(phrase: str) -> str:
    return "https://api.github.com/search/issues?" + urlencode({"q": f"{phrase} in:title,body is:issue", "per_page": _PAGE_SIZE})


_ENDPOINTS: dict[str, _Endpoint] = {
    "google_calendar": _Endpoint("calendar", "https://www.googleapis.com/auth/calendar.readonly", _gcal, "items", ("nextPageToken",)),
    "outlook_calendar": _Endpoint("calendar", "Calendars.Read", _outlook_calendar, "value", ("@odata.nextLink",)),
    "google_drive": _Endpoint("files", "https://www.googleapis.com/auth/drive.readonly", _drive, "files", ("nextPageToken",)),
    "onedrive": _Endpoint("files", "Files.Read", _onedrive, "value", ("@odata.nextLink",)),
    "github_issues": _Endpoint("work", "issues:read", _github, "items", ()),
}


@dataclass(frozen=True)
class NativeSearchSelection:
    """Only construct from a single provider search under the confirmed connection generation."""

    kind: str
    provider: str
    generation: str
    choices: tuple[str, ...]
    partial: bool


def _phrase(raw: str) -> str:
    phrase = raw.strip()
    if (
        not phrase
        or len(phrase.encode("utf-8", errors="surrogatepass")) > _MAX_QUERY_BYTES
        or any(unicodedata.category(char).startswith("C") or char in '"\\' for char in phrase)
    ):
        raise ValueError("invalid_provider_search")
    return phrase


def _json(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise OSError("provider_search_result_unavailable") from None
    if not isinstance(value, dict):
        raise OSError("provider_search_result_unavailable")
    return value


def _identity(row: Any) -> str:
    identity = row.get("id") if isinstance(row, dict) else None
    if isinstance(identity, bool):
        raise OSError("provider_search_result_unavailable")
    if isinstance(identity, int):
        identity = str(identity)  # GitHub issue ids are numbers
    if not isinstance(identity, str) or not _MESSAGE_ID.fullmatch(identity):
        raise OSError("provider_search_result_unavailable")
    return identity


def _unique_identities(rows: list[Any]) -> list[str]:
    ids: list[str] = []
    for row in rows:
        identity = _identity(row)
        if identity in ids:
            raise OSError("provider_search_result_unavailable")
        ids.append(identity)
    return ids


def _partial_result(raw: dict[str, Any], endpoint: Any, ids: list[str]) -> bool:
    total = raw.get("total_count")
    more_total = isinstance(total, int) and not isinstance(total, bool) and total > len(ids)
    return bool(any(raw.get(key) for key in endpoint.partial_keys) or more_total or len(ids) == _PAGE_SIZE)


class ProviderNativeSearch:
    """Searches native provider endpoints through the given transport, accepting only known endpoints."""

    def __init__(self, transport: Callable[..., tuple[int, bytes]] = request) -> None:
        self._transport = transport

    def _checked_request(self, path: str, token: str, current: Callable[[], bool]) -> bytes:
        if not current() or not _TOKEN.fullmatch(token):
            raise OSError("provider_connection_unavailable")
        try:
            status, content = self._transport("GET", path, {"Authorization": f"Bearer {token}"}, None, require_public=True, before_send=current)
        except OSError:
            code = "provider_search_unavailable" if current() else "provider_connection_unavailable"
            raise OSError(code) from None
        if status == _UNAUTHORIZED or not current():
            raise OSError("provider_connection_unavailable")
        if status != _OK:
            raise OSError("provider_search_unavailable")
        return content

    def search(
        self,
        kind: str,
        provider: str,
        token: str,
        scope: str,
        generation: str,
        phrase: str,
        *,
        current: Callable[[], bool],
    ) -> NativeSearchSelection:
        """Run a native provider search on an allowed endpoint and session, and return the raw results."""
        endpoint = _ENDPOINTS.get(provider)
        if endpoint is None or endpoint.kind != kind or endpoint.scope != scope or not _SESSION_IDS.fullmatch(generation):
            raise OSError("provider_search_scope_unavailable")
        raw = _json(self._checked_request(endpoint.path(_phrase(phrase)), token, current))
        rows = raw.get(endpoint.rows)
        if not isinstance(rows, list) or len(rows) > _PAGE_SIZE:
            raise OSError("provider_search_result_unavailable")
        ids = _unique_identities(rows)
        # Provider next-page links are never followed, and a short list is not proof of entire-account coverage.
        if not current():
            raise OSError("provider_connection_unavailable")
        partial = _partial_result(raw, endpoint, ids)
        return NativeSearchSelection(kind, provider, generation, tuple(ids), partial)
