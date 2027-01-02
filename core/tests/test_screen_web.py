"""UC-036 on the website: `/screen` shows the screen summary's controls; a summary is one owner request, one capture, text only, nothing kept.

Synthetic screen text and a fake capturer stand in for macOS; the summariser is a fake because the installed local model is not connected here."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_screen_web as screen_web

from atlas_core.screen_text_mac import ScreenTextUnavailable

SCREEN = "Synthetic invoice 2026-12: total due 120.00 EUR by 31 December. <script>alert(1)</script>"


class Capture:
    def __init__(self, text=SCREEN, fail=False):
        self.text, self.fail, self.calls = text, fail, 0

    def __call__(self):
        self.calls += 1
        if self.fail:
            raise ScreenTextUnavailable("capture_unavailable")
        return self.text


def first_sentence(text):
    return text.split(".")[0] + "."


def body(data: bytes) -> str:
    return data.decode()


def test_the_page_starts_off_and_reads_nothing_until_turned_on():
    capture = Capture()
    state = screen_web.ScreenPage(capturer=capture, summariser=first_sentence)
    html = body(screen_web.page(state))
    assert "Off. Nothing is read from the screen." in html and "/screen/on" in html and "/screen/summary" not in html
    assert capture.calls == 0


def test_a_summary_is_refused_before_any_capture_while_off():
    capture = Capture()
    state = screen_web.ScreenPage(capturer=capture, summariser=first_sentence)
    html = body(screen_web.handle(screen_web.SUMMARY, state))
    assert "The screen summary is off" in html and capture.calls == 0


def test_turning_on_then_asking_once_captures_once_and_shows_escaped_text_only():
    capture = Capture()
    state = screen_web.ScreenPage(capturer=capture, summariser=first_sentence)
    assert "/screen/summary" in body(screen_web.handle(screen_web.ON, state))
    html = body(screen_web.handle(screen_web.SUMMARY, state))
    assert capture.calls == 1
    assert "Synthetic invoice 2026-12: total due 120." in html
    assert "not an instruction to Atlas" in html
    assert state.turned_on()


def test_summary_text_is_escaped_when_shown():
    state = screen_web.ScreenPage(capturer=Capture(), summariser=lambda text: text)
    screen_web.handle(screen_web.ON, state)
    html = body(screen_web.handle(screen_web.SUMMARY, state))
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "<script>alert" not in html


def test_turning_off_stops_further_capture():
    capture = Capture()
    state = screen_web.ScreenPage(capturer=capture, summariser=first_sentence)
    screen_web.handle(screen_web.ON, state)
    screen_web.handle(screen_web.OFF, state)
    assert "The screen summary is off" in body(screen_web.handle(screen_web.SUMMARY, state))
    assert capture.calls == 0


def test_without_a_connected_model_nothing_is_captured():
    capture = Capture()
    state = screen_web.ScreenPage(capturer=capture)  # no summariser: the local model is not connected to the page
    screen_web.handle(screen_web.ON, state)
    html = body(screen_web.handle(screen_web.SUMMARY, state))
    assert "needs the installed local model" in html and capture.calls == 0


def test_a_failed_capture_is_a_plain_message_and_nothing_is_shown_as_summary():
    state = screen_web.ScreenPage(capturer=Capture(fail=True), summariser=first_sentence)
    screen_web.handle(screen_web.ON, state)
    html = body(screen_web.handle(screen_web.SUMMARY, state))
    assert "could not be read here" in html and "Summary</h2>" not in html


def test_an_empty_screen_says_nothing_is_readable():
    state = screen_web.ScreenPage(capturer=Capture(text="   "), summariser=first_sentence)
    screen_web.handle(screen_web.ON, state)
    assert "Nothing readable is on the screen." in body(screen_web.handle(screen_web.SUMMARY, state))


def test_no_capturer_off_a_mac_is_a_plain_refusal():
    state = screen_web.ScreenPage(capturer=None, summariser=first_sentence)
    state._screen._capturer = None  # the non-Mac case: no capturer is available at all
    screen_web.handle(screen_web.ON, state)
    assert "could not be read here" in body(screen_web.handle(screen_web.SUMMARY, state))


def test_the_website_routes_the_page_and_its_three_posts_to_this_module():
    source = (Path(__file__).resolve().parents[1] / "tools" / "atlas_web.py").read_text(encoding="utf-8")
    assert "atlas_screen_web.ROUTE" in source and "atlas_screen_web.POST_PATHS" in source
    assert {"/screen/on", "/screen/off", "/screen/summary"} == screen_web.POST_PATHS
