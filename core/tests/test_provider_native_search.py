"""PRD-4-18: provider-native search for calendar, cloud files and work systems. Fake transport, synthetic data, no account enrolment."""

import json
from urllib.parse import parse_qs, unquote_plus, urlsplit

import pytest

from atlas_core.provider_native_search import ProviderNativeSearch

_SCOPE = {
    "google_calendar": "https://www.googleapis.com/auth/calendar.readonly",
    "outlook_calendar": "Calendars.Read",
    "google_drive": "https://www.googleapis.com/auth/drive.readonly",
    "onedrive": "Files.Read",
    "github_issues": "issues:read",
}
_KIND = {"google_calendar": "calendar", "outlook_calendar": "calendar", "google_drive": "files", "onedrive": "files", "github_issues": "work"}
_HOST = {
    "google_calendar": "www.googleapis.com",
    "outlook_calendar": "graph.microsoft.com",
    "google_drive": "www.googleapis.com",
    "onedrive": "graph.microsoft.com",
    "github_issues": "api.github.com",
}
_REPLY = {  # the provider's own result shape, with one synthetic item id each
    "google_calendar": {"items": [{"id": "fixture-event-1"}], "nextPageToken": "ignored"},
    "outlook_calendar": {"value": [{"id": "fixture-event-1"}], "@odata.nextLink": "https://outside.example/ignore"},
    "google_drive": {"files": [{"id": "fixture-file-1"}], "nextPageToken": "ignored"},
    "onedrive": {"value": [{"id": "fixture-file-1"}], "@odata.nextLink": "https://outside.example/ignore"},
    "github_issues": {"total_count": 1, "items": [{"id": 4242}]},
}
_ALL = tuple(_SCOPE)
_EXPECTED_IDS = {
    "google_calendar": ("fixture-event-1",),
    "outlook_calendar": ("fixture-event-1",),
    "google_drive": ("fixture-file-1",),
    "onedrive": ("fixture-file-1",),
    "github_issues": ("4242",),  # GitHub issue numbers are returned as the string id
}


def _fake(provider, reply=None, status=200, calls=None):
    def fixture(method, url, headers, payload, *, require_public, before_send):
        assert method == "GET" and payload is None and require_public and before_send()
        assert headers == {"Authorization": "Bearer syntheticReadToken"}
        target = urlsplit(url)
        assert target.scheme == "https" and target.hostname == _HOST[provider]
        if calls is not None:
            calls.append(target)
        return status, json.dumps(reply if reply is not None else _REPLY[provider]).encode()

    return fixture


@pytest.mark.parametrize("provider", _ALL)
def test_each_provider_is_asked_once_and_returns_only_item_ids(provider):
    calls = []
    current = lambda: True  # noqa: E731
    found = ProviderNativeSearch(_fake(provider, calls=calls)).search(
        _KIND[provider], provider, "syntheticReadToken", _SCOPE[provider], "connected-1", "Eindhoven plan", current=current
    )
    assert len(calls) == 1  # the provider's next-page link is never followed
    assert found.kind == _KIND[provider] and found.provider == provider and found.generation == "connected-1"
    assert found.choices == _EXPECTED_IDS[provider]
    # A next-page marker means more results exist. GitHub's total_count says there are no more than the one returned.
    assert found.partial == (provider != "github_issues")


def test_the_query_reaches_each_provider_in_its_own_search_form():
    calls = []
    for provider in _ALL:
        search_calls = []
        ProviderNativeSearch(_fake(provider, reply={"items": [], "files": [], "value": [], "total_count": 0}, calls=search_calls)).search(
            _KIND[provider], provider, "syntheticReadToken", _SCOPE[provider], "connected-1", "Eindhoven plan", current=lambda: True
        )
        calls.extend(search_calls)
    queries = {c.hostname + c.path: parse_qs(c.query) for c in calls}
    assert queries["www.googleapis.com/calendar/v3/calendars/primary/events"]["q"] == ["Eindhoven plan"]
    assert queries["www.googleapis.com/calendar/v3/calendars/primary/events"]["singleEvents"] == ["true"]
    assert queries["graph.microsoft.com/v1.0/me/events"]["$filter"] == ["contains(subject,'Eindhoven plan')"]
    assert queries["www.googleapis.com/drive/v3/files"]["q"] == ["fullText contains 'Eindhoven plan' and trashed = false"]
    assert queries["graph.microsoft.com/v1.0/me/drive/root/search(q='Eindhoven%20plan')"]["$top"] == ["8"]
    assert queries["api.github.com/search/issues"]["q"] == ["Eindhoven plan in:title,body is:issue"]


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        ("google_drive", "fullText contains 'Bob\\'s plan' and trashed = false"),  # Drive escapes ' with a backslash
        ("outlook_calendar", "contains(subject,'Bob''s plan')"),  # OData doubles '
        ("onedrive", "search(q='Bob%27%27s%20plan')"),  # Graph search text: doubled ' and percent-encoded
    ],
)
def test_single_quotes_are_escaped_for_each_provider_query(provider, expected):
    calls = []
    empty = {"items": [], "files": [], "value": [], "total_count": 0}
    ProviderNativeSearch(_fake(provider, reply=empty, calls=calls)).search(
        _KIND[provider], provider, "syntheticReadToken", _SCOPE[provider], "connected-1", "Bob's plan", current=lambda: True
    )
    target = calls[0]
    assert expected in unquote_plus(target.query) or expected in target.path


@pytest.mark.parametrize("phrase", ["", "   ", "a" * 161, 'quoted "phrase"', "back\\slash", "tab\there"])
def test_a_refused_query_never_reaches_a_provider(phrase):
    calls = []
    for provider in _ALL:
        with pytest.raises(ValueError, match="invalid_provider_search"):
            ProviderNativeSearch(_fake(provider, calls=calls)).search(
                _KIND[provider], provider, "syntheticReadToken", _SCOPE[provider], "connected-1", phrase, current=lambda: True
            )
    assert calls == []


def test_a_provider_outside_the_closed_list_or_a_mismatched_kind_or_scope_is_refused_before_any_send():
    calls = []
    port = ProviderNativeSearch(_fake("google_drive", calls=calls))
    for kind, provider, scope in [
        ("calendar", "google_drive", _SCOPE["google_drive"]),
        ("files", "google_calendar", _SCOPE["google_calendar"]),
        ("files", "google_drive", "https://www.googleapis.com/auth/calendar.readonly"),
        ("files", "dropbox", "Files.Read"),
    ]:
        with pytest.raises(OSError, match="provider_search_scope_unavailable"):
            port.search(kind, provider, "syntheticReadToken", scope, "connected-1", "plan", current=lambda: True)
    with pytest.raises(OSError, match="provider_search_scope_unavailable"):
        port.search("files", "google_drive", "syntheticReadToken", _SCOPE["google_drive"], "bad generation!", "plan", current=lambda: True)
    assert calls == []


@pytest.mark.parametrize(
    "reply",
    [
        {"items": [{"id": "x"}] * 2},  # duplicate id
        {"items": [{"id": "bad id with spaces"}]},
        {"items": [{"id": True}]},  # a boolean is not an id
        {"items": [{"name": "no id"}]},
        {"items": "not a list"},
        {"items": [{"id": str(n)} for n in range(9)]},  # more rows than the page size
    ],
)
def test_a_malformed_result_is_refused_not_guessed(reply):
    with pytest.raises(OSError, match="provider_search_result_unavailable"):
        ProviderNativeSearch(_fake("google_calendar", reply=reply)).search(
            "calendar", "google_calendar", "syntheticReadToken", _SCOPE["google_calendar"], "connected-1", "plan", current=lambda: True
        )


def test_an_unparseable_or_non_object_reply_is_refused():
    for raw in (b"not json", b"[1, 2]"):
        port = ProviderNativeSearch(lambda *args, body=raw, **kwargs: (200, body))
        with pytest.raises(OSError, match="provider_search_result_unavailable"):
            port.search("work", "github_issues", "syntheticReadToken", _SCOPE["github_issues"], "connected-1", "plan", current=lambda: True)


def test_the_search_stops_before_send_when_the_connection_changed_and_maps_provider_errors():
    calls = []
    port = ProviderNativeSearch(_fake("onedrive", calls=calls))
    with pytest.raises(OSError, match="provider_connection_unavailable"):
        port.search("files", "onedrive", "syntheticReadToken", _SCOPE["onedrive"], "connected-1", "plan", current=lambda: False)
    assert calls == []
    with pytest.raises(OSError, match="provider_connection_unavailable"):
        ProviderNativeSearch(_fake("onedrive", status=401)).search(
            "files", "onedrive", "syntheticReadToken", _SCOPE["onedrive"], "connected-1", "plan", current=lambda: True
        )
    with pytest.raises(OSError, match="provider_search_unavailable"):
        ProviderNativeSearch(_fake("onedrive", status=503)).search(
            "files", "onedrive", "syntheticReadToken", _SCOPE["onedrive"], "connected-1", "plan", current=lambda: True
        )

    def down(*args, **kwargs):
        raise OSError("refused")

    with pytest.raises(OSError, match="provider_search_unavailable"):
        ProviderNativeSearch(down).search("work", "github_issues", "syntheticReadToken", _SCOPE["github_issues"], "connected-1", "plan", current=lambda: True)


def test_a_connection_that_changes_during_the_search_yields_no_selection():
    flips = iter([True, True, False])  # open for the send, closed before the reply is read

    def fixture(method, url, headers, payload, *, require_public, before_send):
        return 200, json.dumps(_REPLY["google_drive"]).encode()

    with pytest.raises(OSError, match="provider_connection_unavailable"):
        ProviderNativeSearch(fixture).search(
            "files", "google_drive", "syntheticReadToken", _SCOPE["google_drive"], "connected-1", "plan", current=lambda: next(flips)
        )


def test_an_unknown_total_still_marks_the_result_partial_and_a_full_total_does_not():
    partial = ProviderNativeSearch(_fake("github_issues", reply={"total_count": 3, "items": [{"id": 7}]})).search(
        "work", "github_issues", "syntheticReadToken", _SCOPE["github_issues"], "connected-1", "plan", current=lambda: True
    )
    assert partial.choices == ("7",) and partial.partial
    complete = ProviderNativeSearch(_fake("github_issues", reply={"total_count": 1, "items": [{"id": 7}]})).search(
        "work", "github_issues", "syntheticReadToken", _SCOPE["github_issues"], "connected-1", "plan", current=lambda: True
    )
    assert complete.choices == ("7",) and not complete.partial


def test_every_request_is_a_read_and_nothing_is_kept_between_searches():
    methods = []

    def fixture(method, url, headers, payload, *, require_public, before_send):
        methods.append(method)
        return 200, json.dumps({"items": [], "files": [], "value": [], "total_count": 0}).encode()

    port = ProviderNativeSearch(fixture)
    for provider in _ALL:
        port.search(_KIND[provider], provider, "syntheticReadToken", _SCOPE[provider], "connected-1", "plan", current=lambda: True)
    assert methods == ["GET"] * len(_ALL)
    assert set(vars(port)) == {"_transport"}  # no cache, index or stored result
