"""Visual, local photo curation from saved evidence; no new model, scan or network.

A bounded grouping of existing local image embeddings is explicitly a
suggestion, not a finding of identical images or an inferred event. Metadata
and model results are kept distinct. The owner's reviewed album action is the
only persistent operation initiated by this view.
"""

from __future__ import annotations

import math
from collections import defaultdict
from urllib.parse import quote

from atlas_photos import MAX_LAT, MAX_LON, Photo, _e, _link, in_view, load_cache

MAX_SAMPLE = 100
MAX_SUGGESTIONS = 8
MAX_GROUP = 8
CLIP_SIZE = 512  # existing local clip-ViT-B-32 image vectors
SIMILARITY = 0.88  # suggestion threshold, not a calibrated probability


def _vector(value: object) -> tuple[float, ...] | None:
    if not isinstance(value, list) or len(value) != CLIP_SIZE or any(type(v) not in (int, float) or not math.isfinite(v) for v in value):
        return None
    norm = math.sqrt(sum(v * v for v in value))
    return tuple(v / norm for v in value) if norm > 0 and math.isfinite(norm) else None


def suggestions(photos: list[Photo], cache: dict) -> tuple[list[list[tuple[Photo, float]]], int]:
    """Group similar photos into suggestion sets and count how many were eligible."""
    entries = []
    seen = set()
    for p in photos[:MAX_SAMPLE]:
        if p.digest in seen:
            continue
        seen.add(p.digest)
        entry = cache.get(p.digest)
        vector = _vector(entry.get("clip")) if isinstance(entry, dict) else None
        if vector is not None:
            entries.append((p, vector))
    groups = []
    used: set[str] = set()
    for anchor, vector in entries:
        if anchor.digest in used:
            continue
        ranked = sorted(
            ((sum(a * b for a, b in zip(vector, other, strict=True)), p) for p, other in entries if p.digest != anchor.digest and p.digest not in used),
            key=lambda item: (-item[0], item[1].file),
        )
        similar = [(p, score) for score, p in ranked if score >= SIMILARITY][: MAX_GROUP - 1]
        if similar:
            groups.append([(anchor, 1.0), *similar])
            used.update(p.digest for p, _ in groups[-1])
        if len(groups) >= MAX_SUGGESTIONS:
            break
    return groups, len(entries)


def curator(folder, photos: list[Photo], view: dict[str, str]) -> str:
    """Render the photo curator panel for the current view."""
    selected = in_view(folder, photos, view)
    groups, eligible = suggestions(selected, load_cache(folder))
    head = (
        f"<p>First {min(len(selected), MAX_SAMPLE)} saved photos in this filter; {eligible} distinct photos have usable existing local image embeddings. "
        "Model-generated saved features only, no fresh inference or downloads; scores are similarities, not certainty. No location, identity, event or deletion recommendation is inferred.</p>"
    )
    if not groups:
        return (
            head + "<p>No supported visual suggestions in this selection. If embeddings are unavailable, ordinary albums and duplicate review still work.</p>"
        )
    out = []
    for index, group in enumerate(groups, 1):
        cards = "".join(
            f"<article class='card'><a href='{_link('/photos/view', view, f=p.file)}'><img src='/thumb?f={quote(p.file)}' alt='{_e(p.file)}' loading='lazy'></a>"
            f"<label><input type='checkbox' name='f' value='{_e(p.file)}'> Include {_e(p.file)}</label>"
            f"<input type='hidden' name='basis' value='{_e(p.digest + ':' + p.file)}'><p>Saved image vector: {'reference' if score == 1 else f'{score:.3f} similarity'} · SHA-256 {_e(p.digest[:12])}</p></article>"
            for p, score in group
        )
        out.append(
            f"<form method='post' action='/photos/act'><h2>Possible visual album {index}</h2><div class='grid'>{cards}</div>"
            "<label>Album name <input name='album' maxlength='40' required></label> <button name='action' value='curator-album'>Save chosen photos to album</button></form>"
        )
    return head + "".join(out)


def places(photos: list[Photo]) -> str:
    """Offline coordinate map with selectable pins and complete list, no tiles or inferred location."""
    grouped: dict[str, list[Photo]] = defaultdict(list)
    for photo in photos:
        if photo.place:
            grouped[photo.place].append(photo)
    dots, listing = [], []
    for name, group in sorted(grouped.items()):
        link = _link("/photos/index", {}, place=name)
        measured = next(
            (p for p in group if type(p.lat) in (float, int) and type(p.lon) in (float, int) and -MAX_LAT <= p.lat <= MAX_LAT and -MAX_LON <= p.lon <= MAX_LON),
            None,
        )
        if measured is not None:
            # Nearest degree only; no exact home/visit location on the map.
            x, y = round(measured.lon) + 180, 90 - round(measured.lat)
            dots.append(
                f"<a href='{link}' aria-label='{_e(name)}'><circle cx='{x}' cy='{y}' r='3' fill='#187768'><title>{_e(name)}: {len(group)} saved photos</title></circle></a>"
            )
        listing.append(
            f"<li><a href='{link}'>{_e(name)} · {len(group)} photos</a> {'(measured GPS pin, rounded)' if measured else '(saved place, no current GPS pin)'}</li>"
        )
    grid = "".join(f"<path d='M {x} 0 V 180' stroke='#9bb5b0' stroke-width='.35'/>" for x in range(0, 361, 30)) + "".join(
        f"<path d='M 0 {y} H 360' stroke='#9bb5b0' stroke-width='.35'/>" for y in range(0, 181, 30)
    )
    svg = (
        "<svg viewBox='0 0 360 180' role='img' aria-label='Offline approximate GPS map' style='width:100%;max-width:780px;background:#d9ebe7;border-radius:12px'>"
        + grid
        + "".join(dots)
        + "</svg>"
    )
    return (
        f"<p>Approximate GPS coordinate map, no internet or location guesses. Pin links open that place's photo wall. {sum(not p.place for p in photos)} photos have no saved place.</p>{svg}<h2>All saved places</h2>"
        + ("<ul>" + "".join(listing) + "</ul>" if listing else "<p>No saved places in this catalogue.</p>")
    )
