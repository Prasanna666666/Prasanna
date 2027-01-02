"""The Mac on-device speech recogniser (PRD-4-21, UC-013 in docs/REQUIREMENTS.md). A fake Speech framework and synthetic audio bytes only; the Apple framework is not run here."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_core.speech import SpeechInput
from atlas_core.speech_mac import MacSpeechRecogniser, MacSpeechUnavailable


class FakeSegment:
    def __init__(self, text, confidence):
        self._text, self._confidence = text, confidence

    def substring(self):
        return self._text

    def confidence(self):
        return self._confidence


class FakeRecogniser:
    def __init__(self, on_device=True, segments=None, error=False, final=True, permission=3):
        self._on_device, self._segments, self._error, self._final, self._permission = on_device, segments or [], error, final, permission
        self.requested_on_device = None
        self.last_path = None

    def supportsOnDeviceRecognition(self):
        return self._on_device

    def recognitionTaskWithRequest_resultHandler_(self, request, handler):
        self.requested_on_device = request.requires
        self.last_path = request.path
        if self._error:
            handler(None, "synthetic error")
        else:
            transcription = SimpleNamespace(segments=lambda: [FakeSegment(t, c) for t, c in self._segments])
            handler(SimpleNamespace(isFinal=lambda: self._final, bestTranscription=lambda: transcription), None)
        return SimpleNamespace(cancel=lambda: None)


def fake_framework(recogniser, permission=3):
    class Request:
        @classmethod
        def alloc(cls):
            return cls

        @classmethod
        def initWithURL_(cls, url):
            request = cls()
            request.path = url.path
            request.requires = None
            return request

        def setRequiresOnDeviceRecognition_(self, value):
            self.requires = value

    class Recognizer:
        @classmethod
        def alloc(cls):
            return cls

        @classmethod
        def initWithLocale_(cls, locale):
            return recogniser

        @classmethod
        def requestAuthorization_(cls, handler):
            handler(permission)

    return SimpleNamespace(SFSpeechRecognizer=Recognizer, SFSpeechURLRecognitionRequest=Request)


@pytest.fixture(autouse=True)
def fake_foundation(monkeypatch):
    """Stand-in for the Foundation bridge: a file URL object with a path."""
    import sys as _sys
    import types

    module = types.ModuleType("Foundation")

    class NSURL:
        @staticmethod
        def fileURLWithPath_(path):
            return SimpleNamespace(path=path)

    class NSLocale:
        @staticmethod
        def localeWithLocaleIdentifier_(value):
            return value

    module.NSURL, module.NSLocale = NSURL, NSLocale
    monkeypatch.setitem(_sys.modules, "Foundation", module)


AUDIO = b"RIFF synthetic wav bytes"


def test_the_recogniser_runs_only_on_the_device_and_reports_it():
    fake = FakeRecogniser(on_device=True)
    recogniser = MacSpeechRecogniser(framework=fake_framework(fake))
    assert recogniser.on_device is True
    segments = recogniser.transcribe(AUDIO)
    assert segments == [] and fake.requested_on_device is True


def test_a_recogniser_that_is_not_on_device_is_refused_by_speech_input():
    recogniser = MacSpeechRecogniser(framework=fake_framework(FakeRecogniser(on_device=False)))
    assert recogniser.on_device is False
    assert SpeechInput(recogniser).listen(AUDIO) == {"status": "type_instead", "code": "not_on_device"}


def test_a_recognised_phrase_becomes_a_draft_for_review():
    fake = FakeRecogniser(segments=[("pay", 0.95), ("forty", 0.4), ("two", 0.9)])
    speech = SpeechInput(MacSpeechRecogniser(framework=fake_framework(fake)))
    answer = speech.listen(AUDIO)
    assert answer["status"] == "needs_review" and answer["text"] == "pay forty two"
    assert answer["confirm"] == [1]  # an uncertain word that is a guess: must be confirmed


def test_the_audio_file_is_deleted_after_recognition():
    fake = FakeRecogniser(segments=[("hello", 0.9)])
    MacSpeechRecogniser(framework=fake_framework(fake)).transcribe(AUDIO)
    assert fake.last_path and not Path(fake.last_path).exists()


def test_a_failed_recognition_falls_back_to_typing_and_deletes_the_file():
    fake = FakeRecogniser(error=True)
    recogniser = MacSpeechRecogniser(framework=fake_framework(fake))
    assert SpeechInput(recogniser).listen(AUDIO) == {"status": "type_instead", "code": "recognition_failed"}
    assert fake.last_path and not Path(fake.last_path).exists()


def test_a_missing_speech_permission_stops_before_any_audio_is_written():
    fake = FakeRecogniser(segments=[("x", 0.9)])
    recogniser = MacSpeechRecogniser(framework=fake_framework(fake, permission=2))
    with pytest.raises(MacSpeechUnavailable, match="speech_permission_missing"):
        recogniser.transcribe(AUDIO)
    assert fake.last_path is None


def test_a_final_result_with_no_words_is_nothing_heard():
    fake = FakeRecogniser(segments=[])
    assert SpeechInput(MacSpeechRecogniser(framework=fake_framework(fake))).listen(AUDIO) == {"status": "type_instead", "code": "nothing_heard"}


def test_a_recognition_that_never_finishes_times_out_and_falls_back_to_typing():
    fake = FakeRecogniser(final=False, segments=[("partial", 0.9)])
    recogniser = MacSpeechRecogniser(framework=fake_framework(fake), timeout=0.05)
    with pytest.raises(MacSpeechUnavailable, match="recognition_timeout"):
        recogniser.transcribe(AUDIO)
    assert SpeechInput(recogniser).listen(AUDIO) == {"status": "type_instead", "code": "recognition_failed"}
