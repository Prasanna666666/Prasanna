"""Photos in a folder, for the local website: list and search by name, date and kind. No picture content is read or searched
(that needs a model). The date is the EXIF capture date when present, else the file's modification date. Nothing is stored.

Requirements (this module): supported files .jpg .jpeg .png .gif .webp; hidden files and symlinks ignored; files over 50 MB skipped and reported;
a file that cannot be opened as an image is reported as unreadable; results are ordered newest first, then by name.
"""

from __future__ import annotations

import functools
import hashlib
import html
import json
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import atlas_cache_box as cache_box  # SEC-06: sealed cache
from atlas_query import matches, parse
from PIL import Image, UnidentifiedImageError

ALLOWED = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_PHOTO_BYTES = 50 * 1024 * 1024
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


def search(folder: Path, query: str = "", since: str = "", until: str = "", kind: str = "", place_query: str = "") -> PhotoResult:
    """Photos whose name contains every word of `query`, dated between `since` and `until` (ISO dates, inclusive), of file type `kind`."""
    if query.strip():
        parse(query)  # raises QueryError with the reason for a malformed search
    result = PhotoResult("no_results", [], [], [])
    for path in _files(folder):
        rel = path.relative_to(folder).as_posix()
        if path.stat().st_size > MAX_PHOTO_BYTES:
            result.skipped.append(rel)
            continue
        try:
            taken, source, file_kind = _taken(path)
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError):
            result.unreadable.append(rel)
            continue
        if query and not matches(query, rel):
            continue
        if (since and taken[:10] < since) or (until and taken[:10] > until) or (kind and file_kind != kind.casefold()):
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
    link = folder / relative
    target = link.resolve()  # a link is refused before it is followed: checked on the path as given, not after resolution
    if link.is_symlink() or not target.is_relative_to(folder.resolve()) or target.suffix.lower() not in ALLOWED:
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
    """Saved per-photo data keyed by SHA-256: {"clip": [floats], "ocr": [lines]}. Sealed (SEC-06). Missing, locked or damaged = empty (rebuilt as needed)."""
    data = cache_box.load_json(_cache_path(folder), "photos")
    return data if isinstance(data, dict) else {}


def save_cache(folder: Path, cache: dict, present: set[str]) -> None:
    """Write the cache sealed, keeping only photos that are still in the folder. With no key active nothing is written (fails closed; the photos are read again)."""
    kept = {digest: value for digest, value in cache.items() if digest in present}
    try:
        cache_box.save_json(_cache_path(folder), "photos", kept)
    except cache_box.CacheLocked:
        return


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
    """Photos whose written text matches `text` (full query syntax, across the whole picture), using saved OCR results (each photo is read once)."""
    photos = search(folder, **filters).photos
    cache = load_cache(folder) if save else {}
    hits = [p for p in photos if matches(text, " ".join(_ocr_for(folder, p, cache)))]
    if save:
        save_cache(folder, cache, {p.digest for p in search(folder).photos})
    return hits


def events(photos: list[Photo]) -> dict[str, list[Photo]]:
    """Photos grouped into events: same calendar day and same place (place "" = no place). Newest first."""
    grouped: dict[str, list[Photo]] = {}
    for photo in photos:
        grouped.setdefault(f"{photo.taken[:10]} · {photo.place or 'no place'}", []).append(photo)
    return dict(sorted(grouped.items(), reverse=True))


# ---- The photo workspace: virtual albums, rename, exact-duplicate compare and a reversible trash. Nothing here ever deletes a photo. ----
ALBUMS_FILE = "albums.json"  # in CACHE_DIR: album name -> photo digests; an album never moves or copies a file
TRASH_DIR = ".atlas-trash"  # inside the chosen photos folder; hidden, so no search lists it; there is no purge
MANIFEST = "manifest.json"
MAX_NAME = 40
MAX_SHOWN = 500
KEPT_REVIEWS = 8


class WorkspaceError(ValueError):
    """A plain sentence for the owner; nothing was changed."""


def _read_map(path: Path) -> dict:
    if path.is_symlink() or path.parent.is_symlink():
        raise WorkspaceError("Atlas's own photo data folder is a link, so nothing was read or written.")
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:  # never overwrite a record that cannot be read: it may be the only way to restore
        raise WorkspaceError("Atlas's saved photo data could not be read. Nothing was changed.") from error
    return data if isinstance(data, dict) else {}


def _write_map(path: Path, data: dict) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise WorkspaceError("Atlas's own photo data folder is a link, so nothing was read or written.")
    path.parent.mkdir(exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(json.dumps(data, indent=1), "utf-8")
    os.replace(temporary, path)


def photo_albums(folder: Path) -> dict[str, list[str]]:
    data = cache_box.load_json(folder / CACHE_DIR / ALBUMS_FILE, "albums")  # SEC-06: sealed like the labels; empty when no key is active
    return data if isinstance(data, dict) else {}


def set_album(folder: Path, name: str, digests: list[str], add: bool) -> None:
    name = name.strip()
    if not 0 < len(name) <= MAX_NAME or not name.isprintable():
        raise WorkspaceError(f"Give an album name of 1 to {MAX_NAME} characters.")
    saved = photo_albums(folder)
    members = set(saved.get(name, []))
    members = members | set(digests) if add else members - set(digests)
    if members:
        saved[name] = sorted(members)
    else:
        saved.pop(name, None)
    try:
        cache_box.save_json(folder / CACHE_DIR / ALBUMS_FILE, "albums", saved)
    except cache_box.CacheLocked:
        raise WorkspaceError("Albums cannot be saved: the website's Keychain key is not available.") from None


def _move(source: Path, target: Path) -> None:
    """Move one file without ever replacing another: the hard link fails if the target exists."""
    try:
        os.link(source, target, follow_symlinks=False)
    except FileExistsError as error:
        raise WorkspaceError(f"A file named {target.name} is already there. Nothing was replaced.") from error
    source.unlink()


def _inside(folder: Path, relative: str) -> Path:
    path = folder / relative
    if Path(relative).is_absolute() or ".." in Path(relative).parts or path.is_symlink() or not path.parent.resolve().is_relative_to(folder.resolve()):
        raise WorkspaceError("That is not a file in your photos folder.")
    return path


def _unchanged(folder: Path, relative: str, digest: str) -> Path:
    path = _inside(folder, relative)
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise WorkspaceError(f"{relative} changed since you reviewed it. Nothing was changed.")
    return path


def _new_name(source: Path, name: str) -> Path:
    name = name.strip()
    if not name or Path(name).name != name or name.startswith(".") or not name.isprintable() or len(name) > 120:  # noqa: PLR2004
        raise WorkspaceError("Give a plain file name, without folders.")
    if Path(name).suffix.lower() != source.suffix.lower():
        name += source.suffix  # the file type is never changed by a rename
    return source.with_name(name)


def trash_entries(folder: Path) -> dict[str, dict]:
    if (folder / TRASH_DIR).is_symlink():
        raise WorkspaceError("The photo trash is a link, so nothing was read or written.")
    return _read_map(folder / TRASH_DIR / MANIFEST)


def move_to_trash(folder: Path, items: list[tuple[str, str]]) -> int:
    """Every file is checked against what was reviewed before any one moves. The record is written before each move."""
    entries = trash_entries(folder)
    paths = [_unchanged(folder, relative, digest) for relative, digest in items]
    (folder / TRASH_DIR).mkdir(exist_ok=True)
    for (relative, digest), path in zip(items, paths, strict=True):
        ident = secrets.token_hex(8)
        entries[ident] = {"file": relative, "digest": digest, "at": datetime.now(UTC).isoformat(timespec="seconds")}
        _write_map(folder / TRASH_DIR / MANIFEST, entries)
        _move(path, folder / TRASH_DIR / (ident + path.suffix))
    return len(paths)


def restore(folder: Path, ident: str) -> str:
    entries = trash_entries(folder)
    entry = entries.get(ident)
    if entry is None:
        raise WorkspaceError("That item is not in the trash.")
    target = _inside(folder, entry["file"])
    target.parent.mkdir(parents=True, exist_ok=True)
    _move(folder / TRASH_DIR / (ident + target.suffix), target)
    del entries[ident]
    _write_map(folder / TRASH_DIR / MANIFEST, entries)
    return entry["file"]


def _e(value: object) -> str:
    return html.escape(str(value))


def _card(photo: Photo, labels: dict, *, pick: bool = True) -> str:
    box = f"<input type='checkbox' name='f' value='{_e(photo.file)}' aria-label='Select {_e(photo.file)}'> " if pick else ""
    label = f"<br>label: {_e(', '.join(labels[photo.digest]))}" if labels.get(photo.digest) else ""
    return (
        f"<label class='card'>{box}<img src='/thumb?f={quote(photo.file)}' alt='{_e(photo.file)}' loading='lazy' style='max-width:100%'>"
        f"<br><span style='overflow-wrap:anywhere'>{_e(photo.file)}</span><br><small>{_e(photo.taken[:10])}{label}</small></label>"
    )


def grid(folder: Path, photos: list[Photo], labels: dict, album: str = "") -> str:
    """The thumbnail grid with multi-select and the actions on the selection."""
    saved = photo_albums(folder)
    shown = [p for p in photos if not album or p.digest in saved.get(album, [])]
    chips = "".join(f"<a href='/photos/index?album={quote(n)}'>{_e(n)}</a> " for n in sorted(saved))
    nav = f"<p class='pill-row'><a href='/photos/index'>All photos</a> {chips}<a href='/photos/duplicates'>Compare duplicates</a> <a href='/photos/trash'>Trash</a></p>"
    if not shown:
        return f"<h2>Your photos</h2>{nav}<p>No photos to show.</p>"
    more = f"<p>Showing the newest {MAX_SHOWN} of {len(shown)}.</p>" if len(shown) > MAX_SHOWN else ""
    return (
        f"<h2>{_e(album or 'Your photos')}</h2>{nav}{more}<form method='post' action='/photos/act'>"
        f"<div class='grid'>{''.join(_card(p, labels) for p in shown[:MAX_SHOWN])}</div>"
        "<details class='quiet-tools' open><summary>With the ticked photos</summary>"
        f"<p><label>Album <input name='album' maxlength='{MAX_NAME}' value='{_e(album)}'></label> "
        "<button name='action' value='album-add'>Add to album</button> <button name='action' value='album-remove'>Remove from album</button></p>"
        "<p><label>Label <input name='label' maxlength='40'></label> <button name='action' value='label-add'>Label selected</button> "
        "<button name='action' value='label-remove'>Remove label</button></p>"
        "<p><label>New file name <input name='name' maxlength='120'></label> <button name='action' value='rename-review'>Review rename</button></p>"
        "<p><button name='action' value='trash-review'>Review moving to trash</button></p></details></form>"
    )


def duplicates_view(folder: Path, photos: list[Photo], labels: dict) -> str:
    groups = duplicates(photos)
    if not groups:
        return "<p>No exact duplicates (files with identical bytes).</p>"
    by_name = {p.file: p for p in photos}
    out = []
    for files in groups:
        cards = []
        for number, name in enumerate(files):
            photo = by_name[name]
            with Image.open(folder / name) as image:
                size = f"{image.width} x {image.height} pixels, {photo.size_bytes} bytes"
            cards.append(
                f"<div>{_card(photo, labels, pick=False)}<p><small>{_e(size)}<br>date from {_e(photo.source)}<br>{_e(photo.place or 'no place')}</small></p>"
                f"<label><input type='radio' name='keep' value='{_e(name)}'{' checked' if not number else ''}> Keep this one</label></div>"
            )
        out.append(
            f"<form method='post' action='/photos/act'><h2>Exact duplicates: {len(files)} identical files</h2><div class='grid'>{''.join(cards)}</div>"
            f"<input type='hidden' name='group' value='{_e(by_name[files[0]].digest)}'>"
            "<p><button name='action' value='duplicates-review'>Review moving the others to trash</button></p></form>"
        )
    return "".join(out)


def trash_view(folder: Path) -> str:
    rows = "".join(
        f"<li>{_e(entry['file'])} <small>({_e(entry['at'])})</small><form method='post' action='/photos/act'>"
        f"<input type='hidden' name='id' value='{_e(ident)}'><button name='action' value='restore'>Restore</button></form></li>"
        for ident, entry in trash_entries(folder).items()
    )
    return f"<p>Atlas never empties this trash. The files stay in the {TRASH_DIR} folder inside your photos folder.</p><ul>{rows or '<li>The trash is empty.</li>'}</ul>"


def _review(reviews: dict, action: str, items: list[tuple[str, str]], name: str = "") -> str:
    """The exact files, held in memory under a single-use token: confirming acts on this list and nothing else."""
    token = secrets.token_urlsafe(16)
    reviews[token] = (action, items, name)
    for old in list(reviews)[:-KEPT_REVIEWS]:
        reviews.pop(old, None)
    rows = "".join(f"<li><img src='/thumb?f={quote(f)}' alt='' loading='lazy' style='max-width:120px'> {_e(f)}</li>" for f, _ in items)
    what = f"Rename to {_e(name)}" if action == "rename" else f"Move {len(items)} file(s) to the trash (you can restore them)"
    return (
        f"<h2>Review: {what}</h2><ul>{rows}</ul><form method='post' action='/photos/act'><input type='hidden' name='token' value='{token}'>"
        "<button name='action' value='confirm'>Confirm</button></form><p><a href='/photos/index'>Cancel</a></p>"
    )


def act(folder: Path, photos: list[Photo], reviews: dict, form: dict[str, list[str]]) -> tuple[str, str]:
    """One workspace action. Returns (notice, review html); only one is non-empty. Only files now listed in the folder can be chosen."""

    def one(key: str) -> str:
        return form.get(key, [""])[0]

    action = one("action")
    if action == "confirm":
        kept = reviews.pop(one("token"), None)
        if kept is None:
            raise WorkspaceError("That review was already used or is gone. Nothing was changed.")
        kind, items, name = kept
        if kind == "rename":
            source = _unchanged(folder, *items[0])
            _move(source, _new_name(source, name))
            return f"Renamed to {name}.", ""
        return f"Moved {move_to_trash(folder, items)} file(s) to the trash.", ""
    if action == "restore":
        return f"Restored {restore(folder, one('id'))}.", ""
    return _act_on_photos(folder, photos, reviews, form)


def _act_on_photos(folder: Path, photos: list[Photo], reviews: dict, form: dict[str, list[str]]) -> tuple[str, str]:
    """The actions that start from photos now listed in the folder: a duplicate review or a multi-selection."""

    def one(key: str) -> str:
        return form.get(key, [""])[0]

    action = one("action")
    by_name = {p.file: p for p in photos}
    if action == "duplicates-review":
        keep = by_name.get(one("keep"))
        if keep is None or keep.digest != one("group"):
            raise WorkspaceError("Choose which copy to keep.")
        return "", _review(reviews, "trash", [(p.file, p.digest) for p in photos if p.digest == keep.digest and p.file != keep.file])
    chosen = [by_name[f] for f in dict.fromkeys(form.get("f", [])) if f in by_name]
    if not chosen:
        raise WorkspaceError("Select at least one photo first.")
    if action in ("album-add", "album-remove"):
        set_album(folder, one("album"), [p.digest for p in chosen], action == "album-add")
        return f"Album updated for {len(chosen)} photo(s). No file was moved.", ""
    if action in ("label-add", "label-remove"):
        from atlas_index import change_label

        for photo in chosen:
            change_label(folder, photo.file, one("label"), action == "label-add")
        return f"Label updated for {len(chosen)} photo(s).", ""
    if action == "rename-review":
        if len(chosen) != 1:
            raise WorkspaceError("Select exactly one photo to rename.")
        target = _new_name(folder / chosen[0].file, one("name"))
        if target.exists():
            raise WorkspaceError(f"A file named {target.name} is already there. Nothing was replaced.")
        return "", _review(reviews, "rename", [(chosen[0].file, chosen[0].digest)], target.name)
    if action == "trash-review":
        return "", _review(reviews, "trash", [(p.file, p.digest) for p in chosen])
    raise WorkspaceError("That action is not available.")
