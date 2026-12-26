"""R8-P1-3 / UC-L28: a page script must not send data out through a GET while no action is approved.

Fake route and request objects only (synthetic data, no browser, no network): the gate is called directly, and the test records whether the
request was fetched (allowed) or aborted (refused).
"""

from __future__ import annotations

from types import SimpleNamespace

from atlas_core.browser_engine import PlaywrightBrowser

HOST = "allowed.test"
PAGE = f"https://{HOST}/page"
THIRD = "https://third.test"  # on the owner's allow-list, but not the page's own host


class FakeResponse:
    status = 200

    def __init__(self) -> None:
        self.headers = {"Content-Type": "text/plain"}

    def body(self) -> bytes:
        return b"ok"


class FakeRequest:
    def __init__(self, url: str, frame: object, *, method: str = "GET", resource_type: str = "fetch", navigation: bool = False) -> None:
        self.url, self.frame, self.method, self.resource_type = url, frame, method, resource_type
        self._navigation = navigation
        self.headers: dict[str, str] = {}
        self.post_data_buffer = None

    def is_navigation_request(self) -> bool:
        return self._navigation


class FakeRoute:
    def __init__(self, request: FakeRequest) -> None:
        self.request = request
        self.fetched: list[str] = []
        self.aborted = False

    def fetch(self, url: str, max_redirects: int, method: str | None = None, post_data: bytes | None = None) -> FakeResponse:
        self.fetched.append(url)
        return FakeResponse()

    def abort(self) -> None:
        self.aborted = True

    def fulfill(self, status: int, headers: dict, body: bytes) -> None:
        return None


def engine(*, sending: bool = False, opening: bool = False) -> PlaywrightBrowser:
    """A PlaywrightBrowser without a real browser: only the attributes `_gate` reads."""
    browser = PlaywrightBrowser.__new__(PlaywrightBrowser)
    browser.hosts, browser.schemes = frozenset({HOST, "third.test"}), frozenset({"https"})
    browser.blocked, browser.final, browser.pins = 0, None, {}
    browser._sending, browser._opening = sending, opening
    browser._page = SimpleNamespace(main_frame=MAIN)
    return browser


MAIN = SimpleNamespace(url=PAGE)


def request(browser: PlaywrightBrowser, url: str, **kw) -> FakeRoute:
    route = FakeRoute(FakeRequest(url, MAIN, **kw))
    browser._gate(route)
    return route


def test_a_page_script_cannot_send_secret_text_in_a_get_query_while_nothing_is_approved():
    route = request(engine(), f"https://{HOST}/send?text=synthetic-secret")  # what fetch('/send?text=...') issues
    assert route.aborted and route.fetched == []


def test_a_script_cannot_send_data_to_a_third_party_host_through_a_get_query_even_as_an_image():
    route = request(engine(), f"{THIRD}/pixel.gif?text=synthetic-secret", resource_type="image")
    assert route.aborted and route.fetched == []


def test_a_page_navigation_with_data_in_its_query_is_refused_while_nothing_is_approved():
    route = request(engine(), f"https://{HOST}/send?text=synthetic-secret", navigation=True, resource_type="document")
    assert route.aborted and route.fetched == []


def test_a_page_script_cannot_send_data_through_a_get_during_an_approved_press():
    route = request(engine(sending=True), f"https://{HOST}/send?text=synthetic-secret")  # only the press's own navigation is approved
    assert route.aborted and route.fetched == []


def test_the_owners_own_open_and_the_approved_press_navigation_may_carry_their_query():
    browser = engine(opening=True)
    assert request(browser, f"https://{HOST}/search?q=opening-hours", navigation=True, resource_type="document").fetched
    browser = engine(sending=True)
    assert request(browser, f"https://{HOST}/done?ref=receipt", navigation=True, resource_type="document").fetched


def test_same_host_resources_with_cache_busting_queries_are_refused_and_plain_gets_still_load():
    # R10 finding (UC-L28): a same-host image or script with a query can carry page data, so it is refused like any other query.
    assert not request(engine(), f"https://{HOST}/app.js?v=3", resource_type="script").fetched
    assert not request(engine(), f"https://{HOST}/style.css?v=3", resource_type="stylesheet").fetched
    assert not request(engine(), f"https://{HOST}/logo.png?secret=synthetic", resource_type="image").fetched
    assert request(engine(), f"https://{HOST}/page-two", resource_type="fetch").fetched  # no query: unchanged
