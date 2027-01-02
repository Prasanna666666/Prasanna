"""The Mac screen-text capturer (UC-036 in docs/REQUIREMENTS.md). Fake command runner and fake Vision module with synthetic text only; nothing is captured here."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_core.screen_text_mac import MacScreenText, ScreenTextUnavailable


class FakeCandidate:
    def __init__(self, text):
        self._text = text

    def string(self):
        return self._text


class FakeObservation:
    def __init__(self, text):
        self._text = text

    def topCandidates_(self, count):
        return [FakeCandidate(self._text)]


def fake_vision(lines, *, ok=True):
    class Request:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

        def setRecognitionLevel_(self, value):
            pass

        def setUsesLanguageCorrection_(self, value):
            pass

        def results(self):
            return [FakeObservation(line) for line in lines]

    class Handler:
        @classmethod
        def alloc(cls):
            return cls()

        def initWithURL_options_(self, url, options):
            self.url = url
            return self

        def performRequests_error_(self, requests, error):
            return ok, None

    return SimpleNamespace(
        VNRecognizeTextRequest=Request,
        VNImageRequestHandler=Handler,
        VNRequestTextRecognitionLevelAccurate=1,
    )


def runner_writing(data=b"\x89PNG synthetic", returncode=0, seen=None):
    def run(args, **kwargs):
        if seen is not None:
            seen.append(args)
        Path(args[-1]).write_bytes(data)
        return subprocess.CompletedProcess(args, returncode)

    return run


@pytest.fixture(autouse=True)
def foundation(monkeypatch):
    import types

    module = types.ModuleType("Foundation")
    module.NSURL = SimpleNamespace(fileURLWithPath_=lambda path: path)
    monkeypatch.setitem(sys.modules, "Foundation", module)


def test_one_capture_returns_the_text_on_screen_and_deletes_the_image():
    seen = []
    capture = MacScreenText(vision=fake_vision(["Synthetic line one", "Synthetic line two"]), run=runner_writing(seen=seen))
    assert capture() == "Synthetic line one\nSynthetic line two"
    assert seen and seen[0][:2] == ["/usr/sbin/screencapture", "-x"]
    assert not Path(seen[0][-1]).exists()


def test_a_failed_capture_is_unavailable_and_nothing_is_read():
    seen = []
    capture = MacScreenText(vision=fake_vision(["never read"]), run=runner_writing(returncode=1, seen=seen))
    with pytest.raises(ScreenTextUnavailable, match="capture_unavailable"):
        capture()


def test_an_empty_capture_is_unavailable():
    capture = MacScreenText(vision=fake_vision(["x"]), run=runner_writing(data=b""))
    with pytest.raises(ScreenTextUnavailable, match="capture_unavailable"):
        capture()


def test_a_missing_screenshot_tool_is_unavailable():
    def missing(args, **kwargs):
        raise FileNotFoundError(args[0])

    with pytest.raises(ScreenTextUnavailable, match="capture_unavailable"):
        MacScreenText(vision=fake_vision([]), run=missing)()


def test_a_failed_recognition_is_unavailable_and_the_image_is_still_deleted():
    seen = []
    capture = MacScreenText(vision=fake_vision([], ok=False), run=runner_writing(seen=seen))
    with pytest.raises(ScreenTextUnavailable, match="recognition_failed"):
        capture()
    assert not Path(seen[0][-1]).exists()
