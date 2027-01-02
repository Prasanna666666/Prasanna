"""Groups by meaning for the Photos and Documents pages, from what Atlas has already read. Code only: no model call and no file is opened.

Photos: what the photo agent saw in each picture (photo_look.py) gives the content groups; the dates and GPS places give the trips and the
day of the year. Documents: words of the stored text and the ledger's facts (ledger.py) give the topic, the money and what needs action.
A group holds only items the data puts in it; an empty group is left out.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from . import entries

MAX_GROUP_ITEMS = 60  # a group carries its newest items; its count says how many there are
# Apple's names for what it sees, with "_" read as a space (photo_look._plain); a photo joins a group only on one of these exact names
PHOTO_GROUPS: Sequence[tuple[str, str, frozenset[str]]] = (
    (
        "celebrations",
        "Celebrations and gatherings",
        frozenset(
            [
                "group photo",
                "cake",
                "birthday cake",
                "party",
                "celebration",
                "wedding",
                "wedding dress",
                "fireworks",
                "balloon",
                "christmas tree",
                "christmas decoration",
                "concert",
                "candle",
            ]
        ),
    ),
    (
        "food",
        "Food and drink",
        frozenset(
            [
                "food",
                "drink",
                "meal",
                "dessert",
                "fruit",
                "vegetable",
                "pizza",
                "bread",
                "salad",
                "soup",
                "sushi",
                "seafood",
                "meat",
                "pasta",
                "breakfast",
                "coffee",
                "wine",
                "beer",
                "cocktail",
            ]
        ),
    ),
    ("pets", "Pets", frozenset(["cat", "dog", "puppy", "kitten", "rabbit", "hamster", "parrot", "pet", "feline", "canine"])),
    (
        "nature",
        "Nature",
        frozenset(
            [
                "mountain",
                "beach",
                "forest",
                "lake",
                "ocean",
                "river",
                "waterfall",
                "sunset sunrise",
                "sunset",
                "sunrise",
                "flower",
                "tree",
                "garden",
                "snow",
                "hill",
                "desert",
                "island",
                "coast",
                "landscape",
                "meadow",
            ]
        ),
    ),
    ("papers", "Documents and receipts", frozenset(["document", "receipt", "screenshot or note", "qr code", "barcode"])),
)
TRIP_KM = 60.0  # farther than this from home is away
TRIP_GAP_DAYS = 2  # days without an away photo that one trip may hold
TRIP_MIN_PHOTOS = 3
MAX_TRIPS = 12


def _group(key: str, title: str, items: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    return {"key": key, "title": title, "count": len(items), "items": [dict(item) for item in items[:MAX_GROUP_ITEMS]]}


def photo_groups(seen: Iterable[tuple[str, str, Iterable[str]]]) -> list[dict[str, Any]]:
    """`seen` is (file path inside the photos folder, ISO time taken, the things the photo shows). Newest first in every group."""
    found: dict[str, list[tuple[str, str]]] = {key: [] for key, _title, _things in PHOTO_GROUPS}
    for name, taken, things in seen:
        shown = set(things)
        if not shown:
            continue
        for key, _title, wanted in PHOTO_GROUPS:
            if not wanted.isdisjoint(shown):
                found[key].append((taken, name))
    return [
        _group(key, title, [{"name": name, "note": ""} for _taken, name in sorted(found[key], reverse=True)])
        for key, title, _things in PHOTO_GROUPS
        if found[key]
    ]


# -- trips and the day of the year, from the catalogue's dates and places: these need nothing to have been looked at ---------------------------


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = (math.radians(x) for x in (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, h)))


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _home(placed: Sequence[tuple[date, Any]]) -> tuple[float, float] | None:
    """Where photos are taken on clearly the most days; None when no one place stands out, so nothing is called a trip."""
    days: dict[str, set[date]] = {}
    at: dict[str, tuple[float, float]] = {}
    for day, photo in placed:
        days.setdefault(photo.place, set()).add(day)
        at.setdefault(photo.place, (photo.lat, photo.lon))
    ranked = sorted(days, key=lambda place: -len(days[place]))
    if len(ranked) < 2 or len(days[ranked[0]]) <= len(days[ranked[1]]):  # noqa: PLR2004 - home needs somewhere else to compare with
        return None
    return at[ranked[0]]


def trips(photos: Iterable[Any]) -> list[tuple[str, date, date, list[Any]]]:
    """(place, first day, last day, photos) for each run of days away from home, newest first. A photo needs `taken`, `place`, `lat`, `lon`."""
    placed = sorted(
        ((day, p) for p in photos if p.place and p.lat is not None and p.lon is not None and (day := _day(p.taken)) is not None),
        key=lambda pair: (pair[0], pair[1].taken),
    )
    home = _home(placed)
    if home is None:
        return []
    runs: list[list[tuple[date, Any]]] = []
    away = {day for day, photo in placed if _km(home, (photo.lat, photo.lon)) > TRIP_KM}
    closed = True  # a day of photos at home only ends the run
    for day, photo in placed:
        if _km(home, (photo.lat, photo.lon)) <= TRIP_KM:
            closed = closed or day not in away
            continue
        if closed or day - runs[-1][-1][0] > timedelta(days=TRIP_GAP_DAYS):
            runs.append([])
            closed = False
        runs[-1].append((day, photo))
    found = [
        (Counter(p.place for _d, p in run).most_common(1)[0][0].rsplit(",", 1)[0], run[0][0], run[-1][0], [p for _d, p in run])
        for run in runs
        if len(run) >= TRIP_MIN_PHOTOS
    ]
    return found[::-1][:MAX_TRIPS]


def on_this_day(photos: Iterable[Any], today: date) -> list[Any]:
    """Photos taken on this day of an earlier year, newest first."""
    mark = today.isoformat()[4:10]
    return sorted((p for p in photos if p.taken[4:10] == mark and p.taken[:4] < str(today.year)), key=lambda p: p.taken, reverse=True)


# -- documents --------------------------------------------------------------------------------------------------------------------------------

# One topic each, in this order when two score the same. A name counts double; one stray word in the text is not enough.
TOPICS: Sequence[tuple[str, str, str]] = (
    (
        "identity",
        "Identity",
        r"passport|identity card|national id|driving licen[cs]e|birth certificate|marriage certificate|visa|residence permit|social security",
    ),
    ("medical", "Health", r"prescription|diagnosis|patient|doctor|clinic|hospital|blood test|lab results?|vaccination|dentist|pharmacy|medical"),
    ("travel", "Travel", r"boarding pass|flights?|itinerary|hotel|booking reference|reservation|e-?ticket|departure|check-in|train ticket"),
    ("work", "Work", r"payslip|salary|employment|employer|timesheet|meeting minutes|project plan|performance review|curriculum vitae|resume"),
    ("insurance", "Insurance and contracts", r"insurance|insured|policy number|premium|contract|agreement|terms and conditions|subscription|notice period"),
    (
        "home",
        "Home",
        r"rent|tenancy|landlord|mortgage|electricity|water bill|gas|heating|broadband|appliance|warranty|repairs?|user manual|property|council tax",
    ),
)
MONEY_WORDS = r"invoices?|receipt|amount due|total due|bank statement|payment|tax return|refund|balance due|subtotal|vat"
_TOPIC_RE = tuple((key, title, re.compile(rf"(?<![\w-])(?:{words})(?![\w-])")) for key, title, words in TOPICS)
_MONEY_RE = re.compile(rf"(?<![\w-])(?:{MONEY_WORDS})(?![\w-])")
ENOUGH = 2
SOON_DAYS, OVERDUE_DAYS = 30, 60
ACTS = ("bill", "deadline", "reply_owed", "appointment_travel")


def _score(pattern: re.Pattern[str], name: str, text: str) -> int:
    return 2 * len(set(pattern.findall(name))) + len(set(pattern.findall(text)))


def document_topics(name: str, text: str) -> tuple[str, bool]:
    """(topic key or "", whether it reads as a bill or receipt), from the file name and the text already stored."""
    named, body = re.sub(r"[_\W]+", " ", name.lower()), " ".join(text.lower().split())
    best, key = 0, ""
    for topic, _title, pattern in _TOPIC_RE:
        score = _score(pattern, named, body)
        if score >= ENOUGH and score > best:
            best, key = score, topic
    return key, _score(_MONEY_RE, named, body) >= ENOUGH


def document_groups(
    documents: Iterable[tuple[str, str, str, str, bool]], found: Sequence[entries.Entry], source_type: str, today: date
) -> list[dict[str, Any]]:
    """`documents` is (source id, file name, ISO time, topic, reads as money), as the index classified them; `found` is the ledger's entries.
    Needs action soon and Money also hold documents that have a topic."""
    held = {source_id: (name, dated, topic, money) for source_id, name, dated, topic, money in documents}
    soon: dict[str, tuple[str, str]] = {}
    paid_to: dict[str, tuple[str, str]] = {}
    for entry in found:
        party = entry.party or entry.about
        sum_said = entries.money(entry.amount, entry.currency) if entry.amount is not None else ""
        ids = [row.source_id for row in entry.rows if row.source_type == source_type and row.source_id in held]
        if entry.kind == "bill":
            for ident in ids:
                paid_to.setdefault(ident, (party.lower(), " · ".join(part for part in (party, sum_said) if part)))
        if entry.kind not in ACTS or not entry.due or entry.status(today) not in ("overdue", "upcoming"):
            continue
        due = _day(entry.due)
        if due is None or not today - timedelta(days=OVERDUE_DAYS) <= due <= today + timedelta(days=SOON_DAYS):
            continue
        said = " · ".join(part for part in (("overdue " if entry.status(today) == "overdue" else "due ") + entry.due, sum_said, party) if part)
        for ident in ids:
            if ident not in soon or entry.due < soon[ident][0]:
                soon[ident] = (entry.due, said)
    newest = sorted(held, key=lambda ident: (held[ident][1], held[ident][0]), reverse=True)
    out = []
    if soon:
        out.append(_group("soon", "Needs action soon", [{"name": held[i][0], "note": soon[i][1]} for i in sorted(soon, key=lambda i: soon[i][0])]))
    money = [i for i in newest if i in paid_to or held[i][3]]
    money.sort(key=lambda i: paid_to.get(i, ("￿", ""))[0])  # by party; those with none stay newest first, last
    if money:
        out.append(_group("money", "Bills and receipts", [{"name": held[i][0], "note": paid_to.get(i, ("", held[i][1][:10]))[1]} for i in money]))
    for key, title, _words in TOPICS:
        items = [{"name": held[i][0], "note": held[i][1][:10]} for i in newest if held[i][2] == key]
        if items:
            out.append(_group(key, title, items))
    return out
