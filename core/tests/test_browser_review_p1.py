"""Review P1 regressions for the browser engine gate: CON-04 (an approved press is bound at the gate to its exact endpoint, body and one
effect) and UC-L28 (no page-generated data leaves through a redirect hop). Fake route and request objects only: synthetic data, no
browser, no network. The gate is called directly, and the test records what was fetched (allowed) or aborted (refused)."""

from __future__ import annotations

from types import SimpleNamespace

from atlas_core.browser_engine import PlaywrightBrowser

HOST = "allowed.test"
SHOP = f"https://{HOST}"
PAGE = f"{SHOP}/form"
MAIN = SimpleNamespace(url=PAGE)
APPROVED = {"action": f"{SHOP}/order", "body": [["amount", "2"], ["email", "owner@example.invalid"]]}


class FakeResponse:
    def __init__(self, status: int = 200, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.headers = headers or {"Content-Type": "text/plain"}

    def body(self) -> bytes:
        return b"ok"


class FakeRequest:
    def __init__(self, url: str, *, method: str = "GET", body: str | None = None, navigation: bool = False) -> None:
        self.url, self.method, self.frame = url, method, MAIN
        self._navigation = navigation
        self.headers: dict[str, str] = {}
        self.post_data_buffer = body.encode() if body is not None else None
        self.resource_type = "document" if navigation else "fetch"

    def is_navigation_request(self) -> bool:
        return self._navigation


class FakeRoute:
    """`replies` maps a URL to the status and Location the fake server answers with; other URLs answer 200."""

    def __init__(self, request: FakeRequest, replies: dict[str, tuple[int, str]] | None = None) -> None:
        self.request = request
        self.replies = replies or {}
        self.fetched: list[tuple[str, str, bytes | None]] = []  # (url, method, body) of every request the gate actually made
        self.aborted = False

    def fetch(self, url: str, max_redirects: int, method: str | None = None, post_data: bytes | None = None) -> FakeResponse:
        self.fetched.append((url, method or self.request.method, post_data if method else self.request.post_data_buffer))
        status, location = self.replies.get(url, (200, ""))
        return FakeResponse(status, {"Location": location} if location else None)

    def abort(self) -> None:
        self.aborted = True

    def fulfill(self, status: int, headers: dict, body: bytes) -> None:
        return None

    def urls(self) -> list[str]:
        return [url for url, _method, _body in self.fetched]


def engine(*, sending: bool = False, opening: bool = False, expect: dict | None = None) -> PlaywrightBrowser:
    """A PlaywrightBrowser without a real browser: only the attributes the gate reads."""
    browser = PlaywrightBrowser.__new__(PlaywrightBrowser)
    browser.hosts, browser.schemes = frozenset({HOST}), frozenset({"https"})
    browser.blocked, browser.final, browser.pins = 0, None, {}
    browser._sending, browser._opening = sending, opening
    browser._expect = expect
    browser._page = SimpleNamespace(main_frame=MAIN)
    return browser


def send(browser: PlaywrightBrowser, url: str, *, body: str | None = None, replies: dict[str, tuple[int, str]] | None = None) -> FakeRoute:
    route = FakeRoute(FakeRequest(url, method="POST" if body is not None else "GET", body=body, navigation=body is not None), replies)
    browser._gate(route)
    return route


# CON-04: the press the owner approved is the only send, to its endpoint, with its body, once.


def test_con04_approved_post_to_a_changed_endpoint_is_refused_at_the_gate():
    # The owner approved POST /order; the page's click handler points the same form at /order-9 before the request leaves.
    route = send(engine(sending=True, expect=APPROVED), f"{SHOP}/order-9", body="amount=2&email=owner%40example.invalid")
    assert route.aborted and route.fetched == []


def test_con04_approved_post_with_a_changed_value_is_refused_at_the_gate():
    # Same endpoint, but the amount field was changed from 2 to 9 in the DOM during the click.
    route = send(engine(sending=True, expect=APPROVED), f"{SHOP}/order", body="amount=9&email=owner%40example.invalid")
    assert route.aborted and route.fetched == []


def test_con04_approved_post_with_an_added_field_is_refused_at_the_gate():
    route = send(engine(sending=True, expect=APPROVED), f"{SHOP}/order", body="amount=2&email=owner%40example.invalid&extra=synthetic")
    assert route.aborted and route.fetched == []


def test_con04_matching_approved_post_is_sent_exactly_once():
    browser = engine(sending=True, expect=APPROVED)
    first = send(browser, f"{SHOP}/order", body="email=owner%40example.invalid&amount=2")  # field order does not matter
    assert first.fetched and not first.aborted
    again = send(browser, f"{SHOP}/order", body="email=owner%40example.invalid&amount=2")  # a second effect from the same approval
    assert again.aborted and again.fetched == []


def test_con04_a_post_without_an_expectation_is_refused():
    route = send(engine(sending=True, expect=None), f"{SHOP}/order", body="amount=2")
    assert route.aborted and route.fetched == []


# UC-L28: a redirect hop is checked like a request of its own: no query carrying data unless it is the owner's own navigation.


def test_uc_l28_a_queryless_redirect_to_a_query_send_is_refused_while_nothing_is_approved():
    route = send(engine(), f"{SHOP}/start", replies={f"{SHOP}/start": (302, f"{SHOP}/send?text=synthetic-secret")})
    assert f"{SHOP}/send?text=synthetic-secret" not in route.urls()


def test_uc_l28_the_hop_after_an_approved_post_is_followed_as_a_get_without_the_body():
    # Standard post-redirect-get: the approved POST is answered 303; the browser follows it as a GET with no body (the body is not re-sent).
    route = send(
        engine(sending=True, expect=APPROVED),
        f"{SHOP}/order",
        body="amount=2&email=owner%40example.invalid",
        replies={f"{SHOP}/order": (303, f"{SHOP}/done?ref=receipt-1")},
    )
    assert (f"{SHOP}/done?ref=receipt-1", "GET", None) in route.fetched


def test_uc_l28_a_307_redirect_of_an_approved_post_is_refused_because_it_would_resend_the_body():
    route = send(
        engine(sending=True, expect=APPROVED),
        f"{SHOP}/order",
        body="amount=2&email=owner%40example.invalid",
        replies={f"{SHOP}/order": (307, f"{SHOP}/order-9")},
    )
    assert f"{SHOP}/order-9" not in route.urls()
