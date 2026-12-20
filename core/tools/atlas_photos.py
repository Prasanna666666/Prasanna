"""Photos in a folder, for the local website: list and search by name, date and kind. No picture content is read or searched
(that needs a model). The date is the EXIF capture date when present, else the file's modification date. Nothing is stored.

Requirements (this module): supported files .jpg .jpeg .png .gif .webp; hidden files and symlinks ignored; files over 50 MB skipped and reported;
a file that cannot be opened as an image is reported as unreadable; results are ordered newest first, then by name.
"""

from __future__ import annotations

import functools
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image, UnidentifiedImageError

ALLOWED = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_PHOTO_BYTES = 50 * 1024 * 1024
MAX_QUERY_CHARS = 300
EXIF_DATE_TAG = 36867  # DateTimeOriginal
EXIF_FORMAT = "%Y:%m:%d %H:%M:%S"


@functools.lru_cache(maxsize=1)
def _engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR()


def _ocr_lines(path: Path) -> list[str]:
    """The text lines written inside a picture (RapidOCR, models bundled in the package). Nothing is stored."""
    found, _ = _engine()(str(path))
    return [row[1] for row in (found or [])]


GPS_IFD = 0x8825
GPS_LAT, GPS_LAT_REF, GPS_LON, GPS_LON_REF = 2, 1, 4, 3  # EXIF GPS tag numbers
MAX_LAT, MAX_LON = 90, 180
MIN_CITY_POPULATION = 1000


def _dms(value, ref) -> float | None:
    """Degrees, minutes, seconds (EXIF rationals) with a hemisphere letter, to signed decimal degrees."""
    try:
        degrees = sum(float(part) / (60**i) for i, part in enumerate(value))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return -degrees if str(ref).upper() in ("S", "W") else degrees


def _gps(path: Path) -> tuple[float, float] | None:
    """The GPS position stored in the photo's EXIF data, if any."""
    with Image.open(path) as image:
        gps = image.getexif().get_ifd(GPS_IFD)
    if not gps or GPS_LAT not in gps or GPS_LON not in gps:
        return None
    lat, lon = _dms(gps[GPS_LAT], gps.get(GPS_LAT_REF)), _dms(gps[GPS_LON], gps.get(GPS_LON_REF))
    if lat is None or lon is None or not (-MAX_LAT <= lat <= MAX_LAT and -MAX_LON <= lon <= MAX_LON):
        return None
    return lat, lon


@functools.lru_cache(maxsize=1)
def _cities():
    import numpy as np
    from geonamescache import GeonamesCache

    cities = [c for c in GeonamesCache().get_cities().values() if c["population"] >= MIN_CITY_POPULATION]
    names = [f"{c['name']}, {c['countrycode']}" for c in cities]
    coords = np.radians(np.asarray([[c["latitude"], c["longitude"]] for c in cities]))
    return names, coords


def place_name(lat: float, lon: float) -> str:
    """The nearest city with population of at least 1,000 (offline, from the bundled city list). Approximate, not an address."""
    import numpy as np

    names, coords = _cities()
    target = np.radians([lat, lon])
    a = np.sin((coords[:, 0] - target[0]) / 2) ** 2 + np.cos(target[0]) * np.cos(coords[:, 0]) * np.sin((coords[:, 1] - target[1]) / 2) ** 2
    return names[int(np.argmin(a))]


@dataclass
class Photo:
    file: str
    taken: str  # ISO date, from EXIF when present
    source: str  # "exif" or "file"
    kind: str  # file type, e.g. "jpeg"
    size_bytes: int
    album: str  # the folder the photo is in ("" for the top folder)
    place: str  # nearest city from the GPS position in the photo ("" if none)
    digest: str  # SHA-256 of the bytes: equal digests are duplicates


@dataclass
class PhotoResult:
    state: str  # "results" | "no_results" | "partial" | "refused"
    photos: list[Photo]
    unreadable: list[str]
    skipped: list[str]


def _files(folder: Path) -> list[Path]:
    found = []
    for path in folder.rglob("*"):
        if any(part.startswith(".") for part in path.relative_to(folder).parts) or path.is_symlink() or not path.is_file():
            continue
        if path.suffix.lower() in ALLOWED:
            found.append(path)
    return sorted(found, key=lambda p: p.relative_to(folder).as_posix())


def _taken(path: Path) -> tuple[str, str, str]:
    """(ISO date, source, kind). Raises if the file is not a readable image."""
    with Image.open(path) as image:
        image.verify()
    with Image.open(path) as image:
        kind = (image.format or "unknown").lower()
        raw = image.getexif().get(EXIF_DATE_TAG)
    if raw:
        try:
            return datetime.strptime(str(raw), EXIF_FORMAT).replace(tzinfo=UTC).isoformat(timespec="seconds"), "exif", kind
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds"), "file", kind


def search(folder: Path, query: str = "", since: str = "", until: str = "", kind: str = "", text: str = "", place_query: str = "") -> PhotoResult:
    """Photos whose name contains every word of `query`, dated between `since` and `until` (ISO dates, inclusive), of file type `kind`."""
    if len(query) > MAX_QUERY_CHARS:
        return PhotoResult("refused", [], [], [])
    result = PhotoResult("no_results", [], [], [])
    for path in _files(folder):
        rel = path.relative_to(folder).as_posix()
        if path.stat().st_size > MAX_PHOTO_BYTES:
            result.skipped.append(rel)
            continue
        try:
            taken, source, file_kind = _taken(path)
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
            result.unreadable.append(rel)
            continue
        if query and not matches(query, rel):
            continue
        if (since and taken[:10] < since) or (until and taken[:10] > until) or (kind and file_kind != kind.casefold()):
            continue
        if text:
            words_in_picture = text.casefold().split()
            lines = _ocr_lines(path)
            if not any(all(w in line.casefold() for w in words_in_picture) for line in lines):
                continue
        album = str(Path(rel).parent) if Path(rel).parent != Path(".") else ""
        position = _gps(path)
        place = place_name(*position) if position else ""
        if place_query and not matches(place_query, place):
            continue
        result.photos.append(Photo(rel, taken, source, file_kind, path.stat().st_size, album, place, hashlib.sha256(path.read_bytes()).hexdigest()))
    result.photos.sort(key=lambda p: (p.taken, p.file), reverse=True)
    if result.photos:
        result.state = "results"
    if result.unreadable or result.skipped:
        result.state = "partial" if result.photos else "no_results"
    return result


def albums(photos: list[Photo]) -> dict[str, list[Photo]]:
    """Photos grouped by folder, folder names sorted; the top folder is shown as "" (no album)."""
    grouped: dict[str, list[Photo]] = {}
    for photo in photos:
        grouped.setdefault(photo.album, []).append(photo)
    return dict(sorted(grouped.items()))


def duplicates(photos: list[Photo]) -> list[list[str]]:
    """Groups of files with identical bytes (two or more files)."""
    by_digest: dict[str, list[str]] = {}
    for photo in photos:
        by_digest.setdefault(photo.digest, []).append(photo.file)
    return [sorted(files) for files in by_digest.values() if len(files) > 1]


THUMB_SIZE = 240


def thumbnail(folder: Path, relative: str) -> bytes:
    """A JPEG thumbnail of one photo inside the folder. Refuses anything outside the folder, links, and non-images."""
    target = (folder / relative).resolve()
    if not target.is_relative_to(folder.resolve()) or target.is_symlink() or target.suffix.lower() not in ALLOWED:
        raise ValueError("not a photo in this folder")
    import io

    with Image.open(target) as source:
        picture = source.convert("RGB")
    picture.thumbnail((THUMB_SIZE, THUMB_SIZE))
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


def _providers() -> list[str]:
    """On a Mac, use Apple's accelerators (Core ML: Neural Engine and GPU) when the ONNX runtime offers them; otherwise the CPU.
    Results must be the same either way: checked on the same photos before this is trusted on a Mac."""
    import sys

    import onnxruntime

    available = onnxruntime.get_available_providers()
    if sys.platform == "darwin" and "CoreMLExecutionProvider" in available:
        return ["CoreMLExecutionProvider", "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


@functools.lru_cache(maxsize=1)
def _clip_image():
    from fastembed import ImageEmbedding

    return ImageEmbedding(model_name="Qdrant/clip-ViT-B-32-vision", providers=_providers())


@functools.lru_cache(maxsize=1)
def _clip_text():
    from fastembed import TextEmbedding

    return TextEmbedding(model_name="Qdrant/clip-ViT-B-32-text", providers=_providers())


def content_search(folder: Path, query: str, limit: int = 20, **filters) -> list[tuple[str, float]]:
    """Photos ranked by how closely a CLIP vision model matches their picture to the words (cosine similarity, highest first).
    These are ranked guesses, not exact matches. Each photo is read again on every search; nothing is stored."""
    import numpy as np

    photos = search(folder, **filters).photos
    if not photos or not query.strip():
        return []
    text_vector = np.asarray(next(iter(_clip_text().embed([query]))), dtype=float)
    images = [str(folder / p.file) for p in photos]
    picture_vectors = np.asarray(list(_clip_image().embed(images)), dtype=float)
    scores = picture_vectors @ text_vector / (np.linalg.norm(picture_vectors, axis=1) * np.linalg.norm(text_vector) + 1e-12)
    ranked = sorted(zip((p.file for p in photos), scores.tolist(), strict=True), key=lambda pair: pair[1], reverse=True)
    return [(name, round(score, 3)) for name, score in ranked[:limit]]


CACHE_DIR = ".atlas-cache"
CACHE_FILE = "photos.json"


def _cache_path(folder: Path) -> Path:
    return folder / CACHE_DIR / CACHE_FILE


def load_cache(folder: Path) -> dict:
    """Saved per-photo data keyed by SHA-256: {"clip": [floats], "ocr": [lines]}. Missing or damaged cache = empty (rebuilt as needed)."""
    import json

    try:
        data = json.loads(_cache_path(folder).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cache(folder: Path, cache: dict, present: set[str]) -> None:
    """Write the cache atomically, keeping only photos that are still in the folder."""
    import json
    import os

    path = _cache_path(folder)
    path.parent.mkdir(exist_ok=True)
    kept = {digest: value for digest, value in cache.items() if digest in present}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(kept), encoding="utf-8")
    os.replace(temporary, path)


def _clip_vectors(folder: Path, photos: list[Photo], cache: dict) -> dict[str, list[float]]:
    """CLIP vectors for photos not yet in the cache (computed in one batch). Returns the vector per digest."""
    missing = {}
    for photo in photos:
        if "clip" not in cache.get(photo.digest, {}):
            missing.setdefault(photo.digest, photo)
    if missing:
        paths = [str(folder / p.file) for p in missing.values()]
        vectors = list(_clip_image().embed(paths))
        for digest, vector in zip(missing, vectors, strict=True):
            cache.setdefault(digest, {})["clip"] = [float(x) for x in vector]
    return {p.digest: cache[p.digest]["clip"] for p in photos}


def _ocr_for(folder: Path, photo: Photo, cache: dict) -> list[str]:
    entry = cache.setdefault(photo.digest, {})
    if "ocr" not in entry:
        entry["ocr"] = _ocr_lines(folder / photo.file)
    return entry["ocr"]


def fast_content_search(folder: Path, query: str, limit: int = 20, save: bool = False, **filters) -> list[tuple[str, float]]:
    """Ranked CLIP matches using the saved cache: a photo is embedded once, then each search only compares saved numbers."""
    import numpy as np

    photos = search(folder, **filters).photos
    if not photos or not query.strip():
        return []
    cache = load_cache(folder) if save else {}
    vectors = _clip_vectors(folder, photos, cache)
    text = np.asarray(next(iter(_clip_text().embed([query]))), dtype=float)
    matrix = np.asarray([vectors[p.digest] for p in photos], dtype=float)
    scores = matrix @ text / (np.linalg.norm(matrix, axis=1) * np.linalg.norm(text) + 1e-12)
    if save:
        save_cache(folder, cache, {p.digest for p in search(folder).photos})
    ranked = sorted(zip((p.file for p in photos), scores.tolist(), strict=True), key=lambda pair: pair[1], reverse=True)
    return [(name, round(score, 3)) for name, score in ranked[:limit]]


def fast_text_search(folder: Path, text: str, save: bool = False, **filters) -> list[Photo]:
    """Photos whose written text contains every word of `text`, using saved OCR results (each photo is read once)."""
    photos = search(folder, **filters).photos
    cache = load_cache(folder) if save else {}
    hits = [p for p in photos if any(matches(text, line) for line in _ocr_for(folder, p, cache))]
    if save:
        save_cache(folder, cache, {p.digest for p in search(folder).photos})
    return hits


def _parse(query: str) -> tuple[list[str], list[str]]:
    """(required, excluded). Quoted text is an exact phrase; a bare word must appear; a word prefixed by - must not appear."""
    import shlex

    required: list[str] = []
    excluded: list[str] = []
    for token in shlex.split(query.casefold()) if query.count('"') % 2 == 0 else query.casefold().replace('"', "").split():
        if token.startswith("-") and len(token) > 1:
            excluded.append(token[1:])
        else:
            required.append(token)
    return required, excluded


def _has(term: str, folded: str, tokens: set[str]) -> bool:
    """A quoted phrase must appear as text; a single word must appear as a whole word (not inside another word)."""
    return term in folded if " " in term else term in tokens


def matches(query: str, text: str) -> bool:
    """True when `text` satisfies the query: every required word or phrase is present and no excluded one is."""
    import re

    required, excluded = _parse(query)
    folded = text.casefold()
    tokens = set(re.findall(r"[^\W_]+", folded))
    return all(_has(t, folded, tokens) for t in required) and not any(_has(t, folded, tokens) for t in excluded)


def events(photos: list[Photo]) -> dict[str, list[Photo]]:
    """Photos grouped into events: same calendar day and same place (place "" = no place). Newest first."""
    grouped: dict[str, list[Photo]] = {}
    for photo in photos:
        grouped.setdefault(f"{photo.taken[:10]} · {photo.place or 'no place'}", []).append(photo)
    return dict(sorted(grouped.items(), reverse=True))
