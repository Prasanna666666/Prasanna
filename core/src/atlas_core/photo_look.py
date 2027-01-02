"""PHO-04: what is in a photo, found on this Mac by Apple's image recognition and by reading its colours.

Everything the recognition offers is used: things and scenes, cats and dogs, how many people, written words, codes, documents and the main subject. Code
adds the colour of the animal, the clothes and the main subject, and what the picture itself is like. Nothing leaves the Mac and no photo is copied. It counts
people; it never says who someone is. The Vision module is passed in, so the logic is tested with a stand-in; the real recognition runs only on a Mac."""

from __future__ import annotations

import colorsys
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from PIL import Image, ImageFilter, ImageOps, ImageStat

MIN_CONFIDENCE = 0.3
MAX_THINGS = 24
MAX_WORDS = 400  # characters of text kept from one photo
MAX_LOOKS = 16
SIDE = 384  # pixels of the small copy the colours are read from
MIN_AREA = 0.01  # a person or animal smaller than this share of the photo has no colour worth saying
GROUP = 4  # people
CLOSE_FACE = 0.12  # share of the photo one face fills in a close-up
WIDE = 2.0  # width to height of a panorama
DARK, BRIGHT = 45, 225  # mean brightness out of 255
BLURRED = 12.0  # how little the edges vary in a blurred photo
GREY_LEVEL, BLACK_LEVEL, WHITE_LEVEL = 0.16, 0.2, 0.82
COLOURLESS = 10  # mean colour strength out of 255 of a black and white photo
MAIN_SHARE = 0.3  # a second colour is named when it covers at least this much
_HUES = ((15, "red"), (42, "orange"), (68, "yellow"), (165, "green"), (195, "turquoise"), (255, "blue"), (290, "purple"), (340, "pink"), (361, "red"))
_BROWN = (15, 45)
_PARTS_OF_DAY = ((5, "night"), (12, "morning"), (17, "afternoon"), (22, "evening"), (25, "night"))
_EXIF, _TAKEN, _LENS = 0x8769, 0x9003, 0xA434

Look = Callable[[Path, frozenset[str]], dict[str, str] | None]  # what one photo shows of the kinds asked for; None: this file cannot be looked at
Box = tuple[float, float, float, float]  # left, top, right, bottom, as shares of the photo


def seen_text(details: dict[str, Any]) -> str:
    """What a photo shows, as the end of the one text it is found and cited by; empty until it has been looked at."""
    people, names = str(details.get("people") or ""), str(details.get("names") or "")
    who = names or ("" if not people else "1 person" if people == "1" else f"{people} people")  # names only as the owner gave them
    shows = ", ".join(part for part in (str(details.get("shows") or ""), who, str(details.get("looks") or "")) if part)
    words, said = str(details.get("text_in_photo") or ""), str(details.get("description") or "").rstrip(".")
    return (f" {said}." if said else "") + (f" Shows {shows}." if shows else "") + (f" Text in the photo: {words}." if words else "")


def added(known: dict[str, str], seen: dict[str, str] | None) -> dict[str, str] | None:
    """What was just seen, with what an earlier index already knew kept in front of it."""
    if seen is None:
        return None
    joined = {
        name: ", ".join(dict.fromkeys(part for source in (known, seen) for part in (source.get(name) or "").split(", ") if part)) for name in ("shows", "looks")
    }
    people = max((int(value) for value in (known.get("people") or "0", seen.get("people") or "0") if value.isdigit()), default=0)
    words = max(known.get("text_in_photo") or "", seen.get("text_in_photo") or "", key=len)
    return {**seen, **joined, "people": str(people) if people else "", "text_in_photo": words}


# -- colours and the picture itself -------------------------------------------------------------------------------------------------------------------------
def _colour(red: int, green: int, blue: int) -> str:
    hue, saturation, value = colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
    degrees = hue * 360
    if value < BLACK_LEVEL:
        return "black"
    if saturation < GREY_LEVEL:
        return "white" if value > WHITE_LEVEL else "grey"
    if _BROWN[0] <= degrees < _BROWN[1] and value < 0.72:  # noqa: PLR2004 - a dark orange is called brown
        return "brown"
    if _BROWN[0] <= degrees < 60 and saturation < 0.45:  # noqa: PLR2004 - a pale orange or yellow is called beige
        return "beige"
    return next(name for limit, name in _HUES if degrees < limit)


def colours(picture: Image.Image, box: Box | None = None) -> list[str]:
    """The one or two colours that cover most of a part of the photo. Of a box only the middle is read: its edges are mostly background."""
    if box is not None:
        left, top, right, bottom = box
        across, down = (right - left) / 4, (bottom - top) / 4
        wide, high = picture.size
        part = (int((left + across) * wide), int((top + down) * high), int((right - across) * wide), int((bottom - down) * high))
        if part[2] - part[0] < 1 or part[3] - part[1] < 1:
            return []
        picture = picture.crop(part)
    small = picture.convert("RGB").resize((24, 24))
    seen = Counter(_colour(*pixel) for _count, pixel in small.getcolors(576) or [] for _ in range(_count))
    return [name for at, (name, count) in enumerate(seen.most_common(2)) if at == 0 or count >= MAIN_SHARE * seen.total()]


def _opened(path: Path) -> tuple[Image.Image | None, dict[int, Any], float]:
    """A small upright copy of the photo in memory, its EXIF and its shape; None when this computer cannot open the format."""
    with suppress(OSError, ValueError, SyntaxError, Image.DecompressionBombError), Image.open(path) as photo:
        exif = dict(photo.getexif().get_ifd(_EXIF))
        shape = max(photo.size) / max(1, min(photo.size))
        photo.draft("RGB", (SIDE, SIDE))
        upright = ImageOps.exif_transpose(photo).convert("RGB")
        upright.thumbnail((SIDE, SIDE))
        return upright, exif, shape
    return None, {}, 1.0


def blurred(grey: Image.Image) -> bool:
    """The edges of a small grey copy hardly vary: nothing in the photo is sharp."""
    return bool(ImageStat.Stat(grey.filter(ImageFilter.FIND_EDGES)).stddev[0] < BLURRED)


def _itself(picture: Image.Image, exif: dict[int, Any], shape: float) -> list[str]:
    """What the photo is like as a picture: its light, sharpness, shape, colours, and the part of the day it was taken in."""
    grey = picture.convert("L")
    light = ImageStat.Stat(grey).mean[0]
    found = [
        *(["dark photo"] if light < DARK else ["bright photo"] if light > BRIGHT else []),
        *(["blurred"] if blurred(grey) else []),
        *(["panorama"] if shape >= WIDE else []),
    ]
    main = colours(picture)
    found.append(
        "black and white"
        if set(main) <= {"black", "white", "grey"} and ImageStat.Stat(picture.convert("HSV")).mean[1] < COLOURLESS
        else f"mostly {' and '.join(main)}"
    )
    if "front" in str(exif.get(_LENS, "")).lower():
        found.append("selfie")
    with suppress(ValueError):
        hour = datetime.strptime(str(exif.get(_TAKEN, "")), "%Y:%m:%d %H:%M:%S").hour  # noqa: DTZ007 - the camera's own clock
        found.append(f"taken in the {next(name for limit, name in _PARTS_OF_DAY if hour < limit)}".replace("in the night", "at night"))
    return found


# -- Apple's recognition ------------------------------------------------------------------------------------------------------------------------------------
KINDS = ("things", "animals", "people", "words", "codes", "colours", "picture")  # what the owner can switch on or off
VERSION = 2  # one higher when the looking gets better: every photo is then looked at again
_REQUESTS = {  # what is asked for, and the owner's switch it belongs to; one this macOS does not have is left out
    "things": ("VNClassifyImageRequest", "things"),
    "animals": ("VNRecognizeAnimalsRequest", "animals"),
    "faces": ("VNDetectFaceRectanglesRequest", "people"),
    "bodies": ("VNDetectHumanRectanglesRequest", "people"),
    "words": ("VNRecognizeTextRequest", "words"),
    "codes": ("VNDetectBarcodesRequest", "codes"),
    "papers": ("VNDetectDocumentSegmentationRequest", "codes"),
    "subject": ("VNGenerateObjectnessBasedSaliencyImageRequest", "colours"),
    "purpose": ("VNCalculateImageAestheticsScoresRequest", "codes"),
}


def marks(kinds: Iterable[str]) -> list[str]:
    """How it is noted with a photo that it was looked at for these kinds, by this version."""
    return [f"v{VERSION}+{kind}" for kind in KINDS if kind in kinds]


def _box(found: Any) -> Box:
    """Apple measures from the bottom left; a picture is read from the top left."""
    area = found.boundingBox()
    left, low = float(area.origin.x), float(area.origin.y)
    return left, 1 - low - float(area.size.height), left + float(area.size.width), 1 - low


def _area(box: Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _plain(name: Any) -> str:
    return str(name).replace("_", " ").strip().lower()


def _of_colour(picture: Image.Image | None, boxes: Iterable[tuple[str, Box]], say: str) -> list[str]:
    if picture is None:
        return []
    return [say.format(colour=" and ".join(named), thing=thing) for thing, box in boxes if _area(box) >= MIN_AREA and (named := colours(picture, box))]


class AppleLook:
    """Looks at one photo with Apple's Vision framework, on the device."""

    def __init__(self, vision: ModuleType | None = None, url: Callable[[Path], Any] | None = None) -> None:
        self._vision, self._url = vision or _vision(), url or _file_url

    def _ask(self, path: Path, wanted: frozenset[str]) -> dict[str, list[Any]] | None:
        kinds = {name: getattr(self._vision, ask) for name, (ask, kind) in _REQUESTS.items() if kind in wanted and hasattr(self._vision, ask)}
        requests = {name: kind.alloc().init() for name, kind in kinds.items()}
        handler = self._vision.VNImageRequestHandler.alloc().initWithURL_options_(self._url(path), {})
        done, _ = handler.performRequests_error_(list(requests.values()), None)
        if not done:  # one kind of recognition this Mac cannot run must not hide the others
            answered = [name for name, request in requests.items() if handler.performRequests_error_([request], None)[0]]
            if not answered:
                return None
            requests = {name: requests[name] for name in answered}
        return {name: list(requests[name].results() or []) if name in requests else [] for name in _REQUESTS}

    def __call__(self, path: Path, kinds: frozenset[str] = frozenset(KINDS)) -> dict[str, str] | None:
        found = self._ask(path, kinds)
        if found is None:
            return None
        picture, exif, shape = _opened(path) if kinds & {"colours", "picture"} else (None, {}, 1.0)
        painted = picture if "colours" in kinds else None
        animals = [(_plain(best.identifier()), _box(one)) for one in found["animals"] for best in list(one.labels() or [])[:1]]
        faces, bodies = [_box(one) for one in found["faces"]], [_box(one) for one in found["bodies"]]
        people = max(len(faces), len(bodies))
        sure = sorted((o for o in found["things"] if o.confidence() >= MIN_CONFIDENCE), key=lambda o: -o.confidence())
        read = [str(best[0].string()) for o in found["words"] if (best := o.topCandidates_(1))]
        codes = ["QR code" if "qr" in str(one.symbology()).lower() else "barcode" for one in found["codes"]]
        useful = any(one.isUtility() for one in found["purpose"])  # Apple's word for screenshots, receipts and other pictures kept for their content
        things = [
            *(name for name, _place in animals),
            *(_plain(o.identifier()) for o in sure),
            *codes,
            *(["document"] if found["papers"] and read else []),
            *(["screenshot or note"] if useful else []),
            *(["group photo"] if people >= GROUP else []),
            *(["close-up of a face"] if any(_area(face) >= CLOSE_FACE for face in faces) else []),
        ]
        looks = [
            *_of_colour(painted, animals, "{colour} {thing}"),
            *_of_colour(painted, (("", _clothes(body)) for body in bodies), "person in {colour}"),
            *([] if animals or people else _of_colour(painted, _subject(found["subject"]), "{colour} {thing}")),
            *([] if picture is None or "picture" not in kinds else _itself(picture, exif, shape)),
        ]
        return {
            "shows": ", ".join(list(dict.fromkeys(things))[:MAX_THINGS]),
            "people": str(people) if people else "",
            "looks": ", ".join(list(dict.fromkeys(looks))[:MAX_LOOKS]),
            "text_in_photo": " ".join(" ".join(read).split())[:MAX_WORDS],
        }


def _clothes(body: Box) -> Box:
    """Where the clothes are in the box Apple draws around a person's upper body: below the head."""
    left, top, right, bottom = body
    return left, top + (bottom - top) * 0.45, right, bottom


def _subject(found: list[Any]) -> list[tuple[str, Box]]:
    """The largest thing the eye goes to, when no person or animal is it."""
    boxes = [_box(one) for picture in found for one in picture.salientObjects() or []]
    return [("main subject", max(boxes, key=_area))] if boxes else []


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
