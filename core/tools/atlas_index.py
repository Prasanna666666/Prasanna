"""Photo index for the local website: one saved record per photo, a full scan with progress and stop, owner labels,
library summaries and proposed albums.

Saved data lives only in <photos folder>/.atlas-cache/ (photos.json for computed data keyed by SHA-256, labels.json for
owner labels keyed by SHA-256). Nothing leaves the machine. Deleting the folder rebuilds computed data; labels are kept
until their photo is removed from the folder.

Sharpness is a heuristic "detail score": the Laplacian edge energy of the grey image divided by the same energy after a
light blur. Fine detail loses much more energy under blur than a soft image does, so the score is high for crisp images
and near 1 for soft ones. It is calibrated only on synthetic images (detailed grid about 10, sharp rectangle about 1.5,
blurred about 1.0). A plain area such as a wall or sky also scores near 1 and is flagged "low detail": the flag is not a
quality judgement and should not delete or hide anything.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import atlas_cache_box as cache_box
from atlas_photos import (
    ALLOWED,
    CACHE_DIR,
    MAX_PHOTO_BYTES,
    Photo,
    WorkspaceError,
    _clip_vectors,
    _inside,
    _ocr_for,
    _sha,
    _taken,
    add_to_cache,
    cache_is_plain,
    catalogued,
    duplicates,
    events,
    load_cache,
    save_cache,
)
from PIL import Image, ImageFilter, ImageStat

CHUNK = 32  # photos per checkpoint: a stopped or crashed scan keeps every finished chunk
SOFT_SHARPNESS = 1.2  # below this detail score a photo is flagged "low detail" (soft or plain)
MAX_LABEL_CHARS = 40
LABELS_FILE = "labels.json"
MIN_EVENT_PHOTOS = 3
MIN_PLACE_PHOTOS = 3
MIN_LABEL_PHOTOS = 2
ETA_AFTER_PHOTOS = CHUNK  # no time estimate until a full chunk has been measured: an earlier one is a guess
ETA_AFTER_SECONDS = 2.0


# ---------- owner labels ----------


def _labels_path(folder: Path) -> Path:
    return folder / CACHE_DIR / LABELS_FILE


def load_labels(folder: Path) -> dict[str, list[str]]:
    """Load the sealed photo labels from the folder, or an empty mapping when none can be read."""
    data = cache_box.load_json(_labels_path(folder), "labels")  # SEC-06: sealed; empty when no key is active
    return {k: [str(x) for x in v] for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}


def _save_labels(folder: Path, labels: dict[str, list[str]]) -> None:
    try:
        cache_box.save_json(_labels_path(folder), "labels", {k: v for k, v in labels.items() if v})
    except cache_box.CacheLocked:
        raise LabelError(
            "Owner labels cannot be saved: the website's Keychain key is not available. Start the website on the Mac that holds the key."
        ) from None


class LabelError(ValueError):
    """The label cannot be saved; the message says why and is shown to the owner."""


def _photo_for(folder: Path, file: str) -> str:
    """Digest of only the explicitly selected readable photo, never a library traversal."""
    try:
        path = _inside(folder, file)
        if path.suffix.lower() in ALLOWED and path.is_file() and path.stat().st_size <= MAX_PHOTO_BYTES:
            _taken(path)  # check it is a supported image
            return _sha(path)
    except (OSError, WorkspaceError, ValueError):
        pass
    raise LabelError("That photo is not in the folder any more. Check the file name.")


def change_label(folder: Path, file: str, text: str, add: bool) -> None:
    """Add or remove one owner label on a photo. Labels are stored by photo digest, so a renamed file keeps them."""
    label = " ".join(text.split())
    if add and not label:
        raise LabelError("A label needs some text.")
    if len(label) > MAX_LABEL_CHARS:
        raise LabelError(f"A label can be at most {MAX_LABEL_CHARS} characters.")
    digest = _photo_for(folder, file)
    labels = load_labels(folder)
    current = labels.get(digest, [])
    if add and label not in current:
        current.append(label)
    if not add:
        current = [x for x in current if x != label]
    labels[digest] = current
    _save_labels(folder, labels)


# ---------- scan ----------


@dataclass
class ScanJob:
    """State of the scan, read by the page. Thread-safe."""

    status: str = "idle"  # idle | running | done | partial | stopped | failed
    phase: str = "indexing"
    visited: int = 0
    metadata_done: int = 0
    metadata_total: int = 0
    remaining_known: int = 0
    coverage_complete: bool = True
    total: int = 0
    done: int = 0
    computed: int = 0  # photos that needed new work
    reused: int = 0  # photos already fully saved
    unreadable: int = 0
    skipped: int = 0
    started: str = ""
    finished: str = ""
    error: str = ""
    clock: Callable[[], float] = time.monotonic
    began_at: float = 0.0
    stop_requested: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def snapshot(self) -> dict:
        """Return a copy of the index status as a dictionary."""
        with self.lock:
            return {
                "status": self.status,
                "phase": self.phase,
                "visited": self.visited,
                "metadata_done": self.metadata_done,
                "metadata_total": self.metadata_total,
                "remaining_known": self.remaining_known,
                "coverage_complete": self.coverage_complete,
                "total": self.total,
                "done": self.done,
                "computed": self.computed,
                "reused": self.reused,
                "unreadable": self.unreadable,
                "skipped": self.skipped,
                "started": self.started,
                "finished": self.finished,
                "error": self.error,
                "eta_seconds": self._eta(),
            }

    def _eta(self) -> int | None:
        """Seconds left, from the rate measured so far in this run; None until enough of the run has been measured."""
        if self.status != "running" or self.phase != "indexing" or self.done < min(ETA_AFTER_PHOTOS, self.total) or self.done == 0:
            return None
        elapsed = self.clock() - self.began_at
        if elapsed < ETA_AFTER_SECONDS:
            return None
        return round((self.total - self.done) * elapsed / self.done)

    def update(self, **values) -> None:
        """Set the given status values on the index."""
        with self.lock:
            for key, value in values.items():
                setattr(self, key, value)

    def begin(self) -> bool:
        """Start a new index run; return False when one is already running."""
        with self.lock:
            if self.status == "running":
                return False
            self.status, self.done, self.computed, self.reused, self.error = "running", 0, 0, 0, ""
            self.finished = ""
            self.phase, self.visited, self.remaining_known, self.coverage_complete = "indexing", 0, 0, True
            self.total, self.unreadable, self.skipped = 0, 0, 0
            self.metadata_done, self.metadata_total = 0, 0
            self.started = datetime.now(UTC).isoformat(timespec="seconds")
            self.began_at = self.clock()
            self.stop_requested.clear()
            return True


def _entry_complete(entry: dict, use_clip: bool) -> bool:
    return "ocr" in entry and "meta" in entry and (not use_clip or "clip" in entry)


LAPLACIAN = ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1, offset=0)


def _edge_energy(grey: Image.Image) -> float:
    return float(ImageStat.Stat(grey.filter(LAPLACIAN)).var[0])


def _meta(path: Path) -> dict:
    with Image.open(path) as image:
        width, height = image.size
        grey = image.convert("L")
    detail = _edge_energy(grey) / (_edge_energy(grey.filter(ImageFilter.GaussianBlur(2))) + 1e-9)
    return {"width": width, "height": height, "sharpness": round(detail, 3)}


def run_scan(folder: Path, job: ScanJob, use_clip: bool) -> None:
    """Scan every photo in the folder: fill in what is missing, save in chunks, stop when asked. Blocking; run in a thread."""
    try:
        job.update(phase="catalogue")
        result = catalogued(
            folder,
            budget=None,
            cancel=job.stop_requested,
            progress=lambda count: job.update(visited=count),
            reading=lambda done, total: job.update(phase="metadata", metadata_done=done, metadata_total=total),
        )
        photos = result.photos
        job.update(
            total=len(photos),
            unreadable=len(result.unreadable),
            skipped=len(result.skipped),
            remaining_known=result.waiting,
            coverage_complete=result.coverage_complete,
        )
        if result.cancelled:  # stopped while the catalogue was being read: what was read is kept, nothing more is read
            job.update(status="stopped", finished=datetime.now(UTC).isoformat(timespec="seconds"))
            return
        if cache_box.locked() or not result.coverage_complete or result.waiting or result.state == "unavailable":
            job.update(status="partial", finished=datetime.now(UTC).isoformat(timespec="seconds"))
            return
        job.update(phase="indexing", began_at=job.clock())
        cache = load_cache(folder)
        present = {p.digest for p in photos}
        for start in range(0, len(photos), CHUNK):
            if job.stop_requested.is_set():
                break
            chunk = photos[start : start + CHUNK]
            missing = [p for p in chunk if not _entry_complete(cache.get(p.digest, {}), use_clip)]
            if use_clip and any("clip" not in cache.get(p.digest, {}) for p in chunk):
                _clip_vectors(folder, chunk, cache)
            for photo in chunk:
                entry = cache.setdefault(photo.digest, {})
                _ocr_for(folder, photo, cache)
                if "meta" not in entry:
                    entry["meta"] = _meta(folder / photo.file)
            if missing:
                add_to_cache(folder, {p.digest: cache[p.digest] for p in chunk})
            computed = len(missing)
            with job.lock:
                job.done += len(chunk)
                job.computed += computed
                job.reused += len(chunk) - computed
        if cache_is_plain(folder) or any(digest not in present for digest in cache):  # a removed photo's data goes, once, at the end
            save_cache(folder, cache, present)
        status = "stopped" if job.stop_requested.is_set() and job.done < len(photos) else "done"
        job.update(status=status, finished=datetime.now(UTC).isoformat(timespec="seconds"))
    except Exception as error:  # noqa: BLE001 - shown to the owner; the scan stops and can be run again
        job.update(status="failed", error=f"{type(error).__name__}: {error}", finished=datetime.now(UTC).isoformat(timespec="seconds"))


def start_scan(folder: Path, job: ScanJob, use_clip: bool) -> bool:
    """Start a scan in the background. False if one is already running."""
    if not job.begin():
        return False
    threading.Thread(target=run_scan, args=(folder, job, use_clip), daemon=True).start()
    return True


# ---------- records, summaries, proposals ----------


@dataclass
class Record:
    """A photo record: file name, date taken and kind."""

    file: str
    taken: str
    kind: str
    place: str
    text: list[str]
    labels: list[str]
    width: int
    height: int
    sharpness: float | None  # None until a scan has measured the photo
    duplicate: bool

    @property
    def soft(self) -> bool:  # low detail: soft or plain; an unmeasured photo is not counted as low detail
        """Return True when the photo is soft or plain in detail, not counting unmeasured photos."""
        return self.sharpness is not None and self.sharpness < SOFT_SHARPNESS


def build_records(folder: Path, photos: list[Photo]) -> list[Record]:
    """One record per photo, from the saved index. Photos without saved data get empty fields (run a scan to fill them)."""
    cache = load_cache(folder)
    labels = load_labels(folder)
    dupes = {name for group in duplicates(photos) for name in group}
    records = []
    for photo in photos:
        entry = cache.get(photo.digest, {})
        meta = entry.get("meta", {})
        records.append(
            Record(
                file=photo.file,
                taken=photo.taken,
                kind=photo.kind,
                place=photo.place,
                text=list(entry.get("ocr", [])),
                labels=list(labels.get(photo.digest, [])),
                width=int(meta.get("width", 0)),
                height=int(meta.get("height", 0)),
                sharpness=float(meta["sharpness"]) if "sharpness" in meta else None,
                duplicate=photo.file in dupes,
            )
        )
    return records


def summarize(records: list[Record], photos: list[Photo], unreadable: int, skipped: int) -> dict:
    """Counts for the library page. Every number is computed from the saved records."""
    years: dict[str, int] = {}
    kinds: dict[str, int] = {}
    places: dict[str, int] = {}
    for r in records:
        years[r.taken[:4]] = years.get(r.taken[:4], 0) + 1
        kinds[r.kind] = kinds.get(r.kind, 0) + 1
        if r.place:
            places[r.place] = places.get(r.place, 0) + 1
    return {
        "photos": len(records),
        "unreadable": unreadable,
        "skipped": skipped,
        "with_text": sum(1 for r in records if r.text),
        "labelled": sum(1 for r in records if r.labels),
        "duplicates": sum(1 for r in records if r.duplicate),
        "soft": sum(1 for r in records if r.soft),
        "with_place": sum(1 for r in records if r.place),
        "events": sum(1 for when in events(photos) if not when.endswith("no place")),
        "years": dict(sorted(years.items())),
        "kinds": dict(sorted(kinds.items())),
        "places": dict(sorted(places.items(), key=lambda kv: (-kv[1], kv[0]))[:10]),
    }


def propose_albums(photos: list[Photo], records: list[Record]) -> list[dict]:
    """Albums the owner could create. Proposals only: nothing is moved, copied or saved."""
    proposals = []
    for when, group in events(photos).items():
        if len(group) >= MIN_EVENT_PHOTOS and not when.endswith("no place"):
            proposals.append({"title": f"Event: {when}", "files": [p.file for p in group], "reason": "Same day and place, three or more photos"})
    places: dict[str, list[str]] = {}
    for r in records:
        if r.place:
            places.setdefault(r.place, []).append(r.file)
    for place, files in sorted(places.items()):
        if len(files) >= MIN_PLACE_PHOTOS:
            proposals.append({"title": f"Place: {place}", "files": files, "reason": "Taken in the same city, three or more photos"})
    labelled: dict[str, list[str]] = {}
    for r in records:
        for label in r.labels:
            labelled.setdefault(label, []).append(r.file)
    for label, files in sorted(labelled.items()):
        if len(files) >= MIN_LABEL_PHOTOS:
            proposals.append({"title": f"Label: {label}", "files": files, "reason": "Carries the same owner label, two or more photos"})
    return proposals
