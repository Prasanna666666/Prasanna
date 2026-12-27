"""The Mac screen-text capturer for UC-036: one screenshot when the owner asks, read as text on the device, then deleted.

* One call takes one screenshot (macOS `screencapture`, silent) and reads it with Apple's Vision text recognition on the device.
* The screenshot is written to a private temporary PNG and deleted in every case; it is never kept.
* Screen Recording permission must be granted by the owner in macOS. Without it the capture fails and the call raises `capture_unavailable`.
* Only the text is returned. The summary step (a local model) is not part of this file.

The Vision module and the command runner are passed in, so the logic is tested here with fakes. The real capture and OCR have not been run on a Mac from this repository.
"""

from __future__ import annotations

import os
import subprocess  # nosec B404 - every call uses a fixed argument list, no shell
import tempfile
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from types import ModuleType
from typing import Any

CAPTURE_TIMEOUT_SECONDS = 20.0


class ScreenTextUnavailable(RuntimeError):
    """Raised with a fixed code; the message is never shown to the owner."""


def _vision() -> ModuleType:  # pragma: no cover - imports Apple's framework; only on a Mac with pyobjc installed
    try:
        import Vision
    except ImportError as error:
        raise ScreenTextUnavailable("vision_framework_missing") from error
    return Vision


class MacScreenText:
    """Reads text from the screen on macOS using the vision framework, with an injectable runner for tests."""

    def __init__(self, *, vision: ModuleType | None = None, run: Callable[..., Any] = subprocess.run, timeout: float = CAPTURE_TIMEOUT_SECONDS) -> None:
        self._vision = vision if vision is not None else _vision()
        self._run = run
        self._timeout = timeout

    def __call__(self) -> str:
        descriptor, name = tempfile.mkstemp(prefix="atlas-screen-", suffix=".png")
        os.close(descriptor)
        path = Path(name)
        try:
            self._capture(path)
            return self._read(path)
        finally:
            with suppress(OSError):
                path.unlink()

    def _capture(self, path: Path) -> None:
        try:
            done = self._run(["/usr/sbin/screencapture", "-x", "-t", "png", str(path)], capture_output=True, timeout=self._timeout, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            raise ScreenTextUnavailable("capture_unavailable") from error
        if done.returncode != 0 or not path.exists() or path.stat().st_size == 0:
            raise ScreenTextUnavailable("capture_unavailable")

    def _read(self, path: Path) -> str:
        request = self._vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(self._vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)
        handler = self._vision.VNImageRequestHandler.alloc().initWithURL_options_(_file_url(path), {})
        ok, error = handler.performRequests_error_([request], None)
        if not ok or error is not None:
            raise ScreenTextUnavailable("recognition_failed")
        lines = []
        for observation in request.results() or []:
            candidates = observation.topCandidates_(1)
            if candidates:
                lines.append(str(candidates[0].string()))
        return "\n".join(line for line in lines if line.strip())


def _file_url(path: Path) -> Any:  # pragma: no cover - Foundation bridge; only on a Mac
    from Foundation import NSURL

    return NSURL.fileURLWithPath_(str(path))
