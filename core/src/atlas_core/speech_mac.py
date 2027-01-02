"""The Mac on-device recogniser for speech input (PRD-4-21, UC-013): Apple's Speech framework, forced to run on the device.

* `on_device` is True only when the framework reports on-device recognition for this locale. Otherwise SpeechInput refuses it (`not_on_device`).
* The framework is requested with requiresOnDeviceRecognition, so audio is never sent to Apple's servers.
* The audio is written to a private temporary WAV file for the recognition call and deleted in every case; it is never kept.
* Speech recognition permission must be granted by the owner in macOS (System Settings > Privacy & Security > Speech Recognition). Without it, `transcribe` raises and SpeechInput falls back to typing.

The framework module is passed in (or imported on the Mac only), so the logic is tested here with a fake framework. The real Apple path has not been run on a Mac from this repository.
"""

from __future__ import annotations

import os
import tempfile
import threading
from contextlib import suppress
from pathlib import Path
from types import ModuleType
from typing import Any

DEFAULT_LOCALE = "en-US"
AUTHORIZED = 3  # SFSpeechRecognizerAuthorizationStatusAuthorized
RECOGNITION_TIMEOUT_SECONDS = 60.0


class MacSpeechUnavailable(RuntimeError):
    """Raised with a fixed code; the message is never shown to the owner."""


def _framework() -> ModuleType:  # pragma: no cover - imports Apple's framework; only on a Mac with pyobjc installed
    try:
        import Speech
    except ImportError as error:
        raise MacSpeechUnavailable("speech_framework_missing") from error
    return Speech


class MacSpeechRecogniser:
    """Speech recogniser that uses the macOS speech framework for a locale, with an injectable framework for tests."""

    def __init__(self, locale: str = DEFAULT_LOCALE, *, framework: ModuleType | None = None, timeout: float = RECOGNITION_TIMEOUT_SECONDS) -> None:
        self._framework = framework if framework is not None else _framework()
        self._timeout = timeout
        self._recogniser = self._make_recogniser(locale)
        self.on_device = bool(self._recogniser is not None and self._recogniser.supportsOnDeviceRecognition())

    def _make_recogniser(self, locale: str) -> Any:
        cls = self._framework.SFSpeechRecognizer
        try:
            from Foundation import NSLocale
        except ImportError as error:
            raise MacSpeechUnavailable("speech_framework_missing") from error
        return cls.alloc().initWithLocale_(NSLocale.localeWithLocaleIdentifier_(locale))

    def authorized(self) -> bool:
        """Ask macOS for speech recognition permission once; True only when the owner has allowed it."""
        done = threading.Event()
        status: list[int] = []

        def handler(value: int) -> None:
            status.append(int(value))
            done.set()

        self._framework.SFSpeechRecognizer.requestAuthorization_(handler)
        if not done.wait(self._timeout) or not status:
            return False
        return status[0] == AUTHORIZED

    def transcribe(self, audio: bytes) -> list[dict[str, Any]]:
        """Recognise WAV audio on the device; returns segments {"text", "confidence"} in order. Raises on any failure."""
        if not self.on_device:
            raise MacSpeechUnavailable("not_on_device")
        if not self.authorized():
            raise MacSpeechUnavailable("speech_permission_missing")
        descriptor, name = tempfile.mkstemp(prefix="atlas-speech-", suffix=".wav")
        path = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(audio)
            return self._recognise(path)
        finally:
            with suppress(OSError):
                path.unlink()

    def _recognise(self, path: Path) -> list[dict[str, Any]]:
        from Foundation import NSURL

        request = self._framework.SFSpeechURLRecognitionRequest.alloc().initWithURL_(NSURL.fileURLWithPath_(str(path)))
        request.setRequiresOnDeviceRecognition_(True)
        done = threading.Event()
        outcome: dict[str, Any] = {}

        def handler(result: Any, error: Any) -> None:
            if error is not None:
                outcome["error"] = True
                done.set()
                return
            if result is not None and result.isFinal():
                outcome["segments"] = [
                    {"text": str(segment.substring()), "confidence": float(segment.confidence())} for segment in result.bestTranscription().segments()
                ]
                done.set()

        task = self._recogniser.recognitionTaskWithRequest_resultHandler_(request, handler)
        if not done.wait(self._timeout):
            with suppress(Exception):
                task.cancel()
            raise MacSpeechUnavailable("recognition_timeout")
        if outcome.get("error") or "segments" not in outcome:
            raise MacSpeechUnavailable("recognition_failed")
        return outcome["segments"]
