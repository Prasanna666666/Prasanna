"""The desktop connector's read-only window list. Synthetic windows only; the Mac query is replaced by a stand-in so the
tests run anywhere. Nothing here clicks, types or reads window contents."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from atlas_core import desktop_bridge
from atlas_core.desktop_bridge import DesktopBridge, DesktopError

ROWS = [{"app": "Notes", "title": "Shopping list"}, {"app": "Finder", "title": "Downloads"}]


@pytest.fixture
def bridge():
    b = DesktopBridge(lister=lambda: list(ROWS))
    b.start()
    yield b
    b.stop()


def call(bridge, path, method="GET", token=None):
    request = urllib.request.Request(bridge.address + path, method=method, data=b"{}" if method == "POST" else None)
    request.add_header("Authorization", f"Bearer {bridge.token if token is None else token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_lists_app_and_window_title_only(bridge):
    status, body = call(bridge, "/atlas/v1/read/windows")
    assert status == 200
    assert body == {"windows": ROWS, "truncated": False}


def test_requests_without_the_token_are_refused(bridge):
    assert call(bridge, "/atlas/v1/read/windows", token="wrong")[0] == 401


def test_no_actions_exist_so_writes_and_clicks_are_refused(bridge):
    assert call(bridge, "/atlas/v1/read/windows", method="POST")[0] == 404
    assert call(bridge, "/atlas/v1/click")[0] == 404


def test_missing_osascript_or_denied_permission_is_a_code_not_a_crash():
    def denied():
        raise DesktopError("permission_needed")

    b = DesktopBridge(lister=denied)
    b.start()
    try:
        status, body = call(b, "/atlas/v1/read/windows")
    finally:
        b.stop()
    assert status == 200 and body == {"windows": [], "truncated": False, "error": "permission_needed"}


def test_the_mac_query_is_refused_cleanly_where_there_is_no_mac(monkeypatch):
    def no_osascript(*args, **kwargs):
        raise FileNotFoundError("osascript")

    monkeypatch.setattr(desktop_bridge.subprocess, "run", no_osascript)
    with pytest.raises(DesktopError) as refused:
        desktop_bridge.mac_windows()
    assert refused.value.code == "not_on_a_mac"


def test_the_mac_script_contains_no_input_and_no_clicks():
    script = desktop_bridge.MAC_SCRIPT.lower()
    for word in ("keystroke", "click", "key code", "set value", "delete", "do shell script"):
        assert word not in script


def test_long_lists_are_cut_and_say_so():
    many = [{"app": "A", "title": str(i)} for i in range(desktop_bridge.MAX_WINDOWS + 3)]
    b = DesktopBridge(lister=lambda: many)
    body = b.windows()
    assert len(body["windows"]) == desktop_bridge.MAX_WINDOWS and body["truncated"] is True


# DSK-01: a bounded session the owner turns on. Only the chosen app windows are read, the state is visible, and it stops or expires.


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _counting_lister(rows):
    calls = []

    def lister():
        calls.append(1)
        return list(rows)

    return lister, calls


def test_no_desktop_session_is_on_until_the_owner_enables_one():
    lister, calls = _counting_lister(ROWS)
    session = desktop_bridge.DesktopSession(lister, clock=_Clock())
    assert session.status()["state"] == "off"
    reply = DesktopBridge(lister=lister, session=session).windows()
    assert reply["windows"] == [] and calls == []  # nothing is read while the session is off


def test_an_enabled_session_reads_only_the_chosen_windows():
    lister, _ = _counting_lister(ROWS)
    session = desktop_bridge.DesktopSession(lister, clock=_Clock())
    session.enable([{"app": "Notes", "window": "Shopping list"}], ttl=300)
    reply = DesktopBridge(lister=lister, session=session).windows()
    assert reply["windows"] == [{"app": "Notes", "title": "Shopping list"}]
    assert reply["state"] == "on" and reply["expires_in"] == 300


def test_a_session_with_no_chosen_window_is_refused():
    session = desktop_bridge.DesktopSession(list, clock=_Clock())
    with pytest.raises(ValueError):
        session.enable([])


def test_an_expired_session_reads_nothing_and_says_so():
    clock = _Clock()
    lister, calls = _counting_lister(ROWS)
    session = desktop_bridge.DesktopSession(lister, clock=clock)
    session.enable([{"app": "Notes", "window": "Shopping list"}], ttl=60)
    clock.now += 60
    reply = DesktopBridge(lister=lister, session=session).windows()
    assert reply["windows"] == [] and reply["state"] == "expired"
    assert calls == []
    assert session.status()["state"] == "expired"


def test_the_owner_can_stop_the_session_at_once():
    lister, calls = _counting_lister(ROWS)
    session = desktop_bridge.DesktopSession(lister, clock=_Clock())
    session.enable([{"app": "Finder", "window": "Downloads"}], ttl=300)
    session.stop()
    reply = DesktopBridge(lister=lister, session=session).windows()
    assert reply["windows"] == [] and reply["state"] == "off" and calls == []


def test_a_session_error_from_the_query_is_a_code_not_a_crash():
    def failing():
        raise DesktopError("permission_needed")

    session = desktop_bridge.DesktopSession(failing, clock=_Clock())
    session.enable([{"app": "Notes", "window": "Shopping list"}], ttl=300)
    assert DesktopBridge(lister=failing, session=session).windows()["error"] == "permission_needed"


def test_the_owner_can_pause_the_session_and_reads_stop_until_resumed():
    clock = _Clock()
    lister, calls = _counting_lister(ROWS)
    session = desktop_bridge.DesktopSession(lister, clock=clock)
    session.enable([{"app": "Notes", "window": "Shopping list"}], ttl=300)
    session.pause()
    reply = DesktopBridge(lister=lister, session=session).windows()
    assert reply["windows"] == [] and reply["state"] == "paused" and calls == []
    assert session.allows("Notes", "Shopping list") is False
    session.resume()
    reply = DesktopBridge(lister=lister, session=session).windows()
    assert reply["windows"] == [{"app": "Notes", "title": "Shopping list"}] and reply["state"] == "on"


def test_a_pause_does_not_extend_the_time_limit_and_expiry_still_applies():
    clock = _Clock()
    session = desktop_bridge.DesktopSession(list, clock=clock)
    session.enable([{"app": "Notes", "window": "Shopping list"}], ttl=60)
    session.pause()
    clock.now += 60
    assert session.status()["state"] == "expired"
    session.resume()
    assert session.status()["state"] == "expired"


def test_pause_and_resume_do_nothing_when_the_session_is_off_or_stopped():
    session = desktop_bridge.DesktopSession(list, clock=_Clock())
    session.pause()
    assert session.status()["state"] == "off"
    session.enable([{"app": "Notes", "window": "Shopping list"}], ttl=300)
    session.stop()
    session.resume()
    assert session.status()["state"] == "off"


# DSK-01 owner routes: the state, the window picker and the enable/stop change, through the Core API. Owner only; titles only.

from conftest import signed  # noqa: E402
from test_operations_api import OpsWorld  # noqa: E402

from atlas_core.api import Request  # noqa: E402

OPEN = [{"app": "Notes", "title": "Shopping list"}, {"app": "Finder", "title": "Downloads"}]


def _api(world, core, method, path, body=None, *, paired=False):
    key, name = (world.device_key, "phone-device-0001") if paired else (world.key, "client-mac-0001")
    data = b"" if body is None else json.dumps(body).encode()
    response = core.api.handle(Request(method, path, signed(key, method, path, data, world.clock(), client=name, version="1.1"), data))
    return response.status, json.loads(response.body)


def test_the_owner_routes_are_off_by_default_then_enable_choose_and_stop(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas_core.app.mac_windows", lambda: list(OPEN))
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert _api(world, core, "GET", "/v1/desktop/session") == (200, {"state": "off", "expires_in": 0, "chosen": [], "steps": []})
        assert _api(world, core, "GET", "/v1/desktop/windows") == (200, {"windows": OPEN, "truncated": False})
        chosen = {"app": "Notes", "window": "Shopping list"}
        status, body = _api(world, core, "POST", "/v1/desktop/session", {"action": "enable", "windows": [chosen], "ttl_seconds": 120})
        assert status == 200 and body["state"] == "on" and body["chosen"] == [chosen] and 0 < body["expires_in"] <= 120
        assert _api(world, core, "GET", "/v1/desktop/session")[1]["state"] == "on"
        assert _api(world, core, "POST", "/v1/desktop/session", {"action": "stop"}) == (200, {"state": "off", "expires_in": 0, "chosen": [], "steps": []})
        assert _api(world, core, "GET", "/v1/desktop/session")[1]["state"] == "off"
    finally:
        assert core.close()


def test_a_paired_device_cannot_read_or_change_the_desktop_session(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas_core.app.mac_windows", lambda: list(OPEN))
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert _api(world, core, "GET", "/v1/desktop/session", paired=True)[0] == 403
        assert _api(world, core, "GET", "/v1/desktop/windows", paired=True)[0] == 403
        body = {"action": "enable", "windows": [{"app": "Notes", "window": "Shopping list"}], "ttl_seconds": 60}
        assert _api(world, core, "POST", "/v1/desktop/session", body, paired=True)[0] == 403
        assert _api(world, core, "GET", "/v1/desktop/session")[1]["state"] == "off"  # nothing was turned on
    finally:
        assert core.close()


def test_a_bad_change_is_refused_and_leaves_the_session_off(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas_core.app.mac_windows", lambda: list(OPEN))
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert _api(world, core, "POST", "/v1/desktop/session", {"action": "enable", "windows": [], "ttl_seconds": 60})[0] == 400
        assert (
            _api(world, core, "POST", "/v1/desktop/session", {"action": "enable", "windows": [{"app": "Notes", "window": "x"}], "ttl_seconds": 99999})[0] == 400
        )
        assert _api(world, core, "POST", "/v1/desktop/session", {"action": "click"})[0] == 400
        assert _api(world, core, "GET", "/v1/desktop/session")[1]["state"] == "off"
    finally:
        assert core.close()


def test_the_window_picker_drops_titles_that_break_the_contract_and_reports_a_missing_query(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas_core.app.mac_windows", lambda: [{"app": "Notes", "title": "ok"}, {"app": "Bad", "title": "two\nlines"}])
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        assert _api(world, core, "GET", "/v1/desktop/windows")[1] == {"windows": [{"app": "Notes", "title": "ok"}], "truncated": False}
    finally:
        assert core.close()

    def no_mac():
        raise DesktopError("not_on_a_mac")

    monkeypatch.setattr("atlas_core.app.mac_windows", no_mac)
    (tmp_path / "again").mkdir()
    world = OpsWorld(tmp_path / "again")
    core = world.build()
    try:
        assert _api(world, core, "GET", "/v1/desktop/windows")[1] == {"windows": [], "truncated": False, "error": "not_on_a_mac"}
    finally:
        assert core.close()
