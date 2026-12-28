"""PHO-04: what is in a photo, found on this Mac by Apple's image recognition: things and scenes, how many people, and any text.

Nothing leaves the Mac and no photo is copied. It counts people; it never says who someone is. The Vision module is passed in, so the logic is
tested with a stand-in; the real recognition runs only on a Mac."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from types import ModuleType
from typing import Any

MIN_CONFIDENCE = 0.3
MAX_THINGS = 8
MAX_WORDS = 400  # characters of text kept from one photo

Look = Callable[[Path], dict[str, str] | None]  # what one photo shows; None: this file cannot be looked at


def seen_text(details: dict[str, Any]) -> str:
    """What a photo shows, as the end of the one text it is found and cited by; empty until it has been looked at."""
    people, names = str(details.get("people") or ""), str(details.get("names") or "")
    who = names or ("" if not people else "1 person" if people == "1" else f"{people} people")  # names only as the owner gave them
    shows = ", ".join(part for part in (str(details.get("shows") or ""), who) if part)
    words, said = str(details.get("text_in_photo") or ""), str(details.get("description") or "").rstrip(".")
    return (f" {said}." if said else "") + (f" Shows {shows}." if shows else "") + (f" Text in the photo: {words}." if words else "")


class AppleLook:
    """Looks at one photo with Apple's Vision framework, on the device."""

    def __init__(self, vision: ModuleType | None = None, url: Callable[[Path], Any] | None = None) -> None:
        self._vision, self._url = vision or _vision(), url or _file_url

    def __call__(self, path: Path) -> dict[str, str] | None:
        v = self._vision
        things, faces, words = (request.alloc().init() for request in (v.VNClassifyImageRequest, v.VNDetectFaceRectanglesRequest, v.VNRecognizeTextRequest))
        done, _ = v.VNImageRequestHandler.alloc().initWithURL_options_(self._url(path), {}).performRequests_error_([things, faces, words], None)
        if not done:
            return None
        sure = sorted((o for o in things.results() or [] if o.confidence() >= MIN_CONFIDENCE), key=lambda o: -o.confidence())
        read = [str(best[0].string()) for o in words.results() or [] if (best := o.topCandidates_(1))]
        people = len(faces.results() or [])
        return {
            "shows": ", ".join(str(o.identifier()).replace("_", " ") for o in sure[:MAX_THINGS]),
            "people": str(people) if people else "",
            "text_in_photo": " ".join(" ".join(read).split())[:MAX_WORDS],
        }


def apple_look() -> Look | None:
    """Apple's recognition when this computer has it, else None."""
    with suppress(ImportError):
        return AppleLook()
    return None


def _vision() -> ModuleType:  # pragma: no cover - Apple's framework, only on a Mac with pyobjc
    import Vision

    return Vision


def _file_url(path: Path) -> Any:  # pragma: no cover - Foundation bridge, only on a Mac
    from Foundation import NSURL

    return NSURL.fileURLWithPath_(str(path))
