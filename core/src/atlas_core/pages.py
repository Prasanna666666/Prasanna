"""PAGE-01: one page per screen, built by the Core for GET /v1/pages/{page}.

The api layer gathers each page's inputs under the owner's grants and the device rules (it reads only the areas the caller may see), and this module
turns those inputs into the page summary and visuals. Every number, total, count and date is computed here or in the calculation modules it reads; the
apps only draw what is returned. The insight cards and their wording come from `insights` (INS-01): the local model may reword a card, never change a
number, and a model failure keeps the computed cards with `model_unavailable`. A visual with no items is hidden. No granted source gives status
`no_source` with empty visuals.

Which areas each page reads is policy data (the `pages` section of policy-rules.json), not a list written here.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any

from . import day_glance, entries, insights, trip_weather
from .health_calc import HEALTH_DOMAIN
from .mail_attachment_facts import total_amount
from .rules import load_rules

_RULES = load_rules().raw
PAGE_AREAS: Mapping[str, tuple[str, ...]] = {page: tuple(areas) for page, areas in _RULES["pages"].items()}
PAGES = tuple(PAGE_AREAS)
VISUAL_KINDS = ("ring", "split", "timeline", "track", "grid", "list", "carousel", "map")
MAX_VISUALS = 16  # the today page holds every granted area's visuals; the contract (PageView) bounds the list at this
# PAGE-01 visual titles. A visual the Core cannot compute from its data is not sent; its name goes to `missing` with the input it needs.
TITLE_CATEGORY = "Spending by category"
TITLE_PROJECTION = "Month-end balance"
TITLE_TREND = "30-day trend"
TITLE_PLACES = "Places and events"
MISSING_NEEDS: Mapping[str, str] = {
    "spending_by_category": "Categorised transactions: give each Finance transaction a category; uncategorised ones are not counted here.",
    "month_end_projection": "A stated bank statement balance and at least one planned bill in the same currency, in the Finance records.",
    "health_trend_30_days": "At least 7 readings of one health measure in the last 30 days.",
    "places_and_events": "Photos with a place name or location, or enough dated photos to find an event.",
}
# The insight areas whose INS-01 cards a page carries; the names are the insight areas (insights.KINDS), not source type names.
DAY_KEY = "day"  # the weather, the schedule, what is due and what is coming up (day_glance.py); Today only
CARD_AREAS = ("money", "wellbeing", "papers", "inbox", "travel")
ATTACHMENT_PAGES: tuple[str, ...] = tuple(_RULES.get("page_attachment_pages", ()))  # pages that show mail attachment facts (policy data)
TRIPS_KEY = "trips"  # the input key of the weather facts at upcoming trips (grant-checked by the api); it is not a page area
TRIP_RECORDS_KEY = "trip_records"  # the input key of the Travel records as trip rows (id, title, starts, destination, journey_status), read under the Travel grant; not a page area
PHOTO_PLACE_TITLE = "Photos by place"  # the place groups of the photos with GPS (photo_timeline.place_groups); hidden when no photo has GPS
PHOTO_EVENT_TITLE = "Events"  # days in a row with clearly more photos than usual (photo_timeline.event_groups)
PHOTO_SHOWN_TITLE = "What is in them"  # the things most photos show (PHO-04)
PHOTO_DATE_TITLE = "Recent photos by date"
DOCUMENTS_TYPE_TITLE = "Documents by type"
TRIP_PAGES = ("travel",)  # the Travel page lists its trips; Today shows the next trip through its cards
MAP_KEY = "trip_map"  # the input key of the Travel map pins (trip_weather.map_pins, one per planned trip with a destination); it is not a page area
MAP_PAGE = "travel"  # the map shows on the Travel page only
MAP_ITEM_KEYS = ("id", "title", "latitude", "longitude", "detail")
ATTACHMENTS_KEY = "attachments"  # the input key the api passes the attachment facts under; it is not a page area and carries no card
PAIR = 2  # the share is taken over the last two months
MAX_ITEMS = 12  # a visual never carries more than this many items; the rest is left out, not cut silently
MAX_LABEL = 60
MAX_VALUE = 120
LEDGER_KEY = "ledger"  # the input key of the linked entries and reading counts (ledger.py); it is not a page area
TODAY_KEY, NEWS_KEY = "today", "news"  # the date Today is ranked by, and the saved news catalogue
LEDGER_PAGES: Mapping[str, tuple[str, ...]] = {page: tuple(kinds) for page, kinds in _RULES["ledger_pages"].items()}
READ_TITLE = "Read by Atlas"
LEDGER_TITLES = {
    "bill": "Bills to pay",
    "appointment_travel": "Appointments and travel",
    "delivery": "Deliveries",
    "reply_owed": "Replies owed",
    "deadline": "Deadlines",
}
# The policy source behind each area (the grant the owner gives). `papers` and `travel` read the same document index.
AREA_SOURCES: Mapping[str, str] = {
    "money": insights.SOURCES["money"],
    "wellbeing": HEALTH_DOMAIN,
    "papers": insights.SOURCES["papers"],
    "inbox": insights.SOURCES["inbox"],
    "travel": insights.SOURCES["travel"],
    "photos": _RULES["photo_timeline_source"],
    "energy": "home",  # the connected home energy bridge; its own grant is the connector's
}


def _label(text: Any) -> str:
    value = str(text)
    return value if len(value) <= MAX_LABEL else value[: MAX_LABEL - 1] + "…"


def _visual(kind: str, title: str, value: str, items: Sequence[Mapping[str, str]]) -> dict[str, Any] | None:
    """A visual, or None when it has no items (an empty visual is hidden, never sent)."""
    shown = [{"label": _label(item["label"]), "value": _label(item["value"])} for item in list(items)[:MAX_ITEMS] if item.get("label")]
    if not shown:
        return None
    return {"kind": kind, "title": title, "value": value, "items": shown}


def _keep(*visuals: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [visual for visual in visuals if visual is not None]


def money_page(summary: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Spending by month from the Finance summary's exact sums, and the latest month's share of the last two months."""
    if not summary or summary.get("state") != "ready" or not summary.get("months"):
        return {}, []
    currency = str(summary.get("currency", "EUR"))
    months = list(summary["months"])
    latest = months[-1]
    total = Decimal(str(latest["total"]))
    out: dict[str, Any] = {
        "currency": currency,
        "latest_month": latest["month"],
        "latest_total": f"{total:.2f}",
        "transaction_count": int(summary.get("transaction_count", 0)),
        "months": len(months),
    }
    timeline = _visual(
        "timeline",
        "Spending by month",
        f"{currency} {total:,.2f}",
        [{"label": m["month"], "value": f"{currency} {Decimal(str(m['total'])):,.2f}"} for m in reversed(months[-12:])],
    )
    ring = None
    if len(months) >= PAIR:
        before = Decimal(str(months[-2]["total"]))
        if total + before:
            share = (total / (total + before) * 100).quantize(Decimal("1"))
            ring = _visual(
                "ring",
                "Share of the last two months",
                f"{share}%",
                [{"label": latest["month"], "value": f"{currency} {total:,.2f}"}, {"label": months[-2]["month"], "value": f"{currency} {before:,.2f}"}],
            )
    donut = None
    categories = summary.get("categories")
    if categories and categories.get("rows"):
        donut = _visual(
            "ring",
            TITLE_CATEGORY,
            f"{currency} {Decimal(str(categories['total'])):,.2f}",
            [{"label": row["category"], "value": f"{currency} {Decimal(str(row['total'])):,.2f}"} for row in categories["rows"]],
        )
    projection = summary.get("month_end")
    if projection:
        owed = Decimal(str(projection["bills_due"]))
        ahead = _visual(
            "list",
            TITLE_PROJECTION,
            f"{currency} {Decimal(str(projection['projected'])):,.2f}",
            [
                {"label": f"Stated balance on {projection['as_of']}", "value": f"{currency} {Decimal(str(projection['balance'])):,.2f}"},
                {"label": f"Planned bills due by {projection['month_end']} ({projection['bill_count']})", "value": f"{currency} {owed:,.2f}"},
                {"label": f"Expected at {projection['month_end']}", "value": f"{currency} {Decimal(str(projection['projected'])):,.2f}"},
            ],
        )
    else:
        ahead = None
    return out, _keep(timeline, ring, donut, ahead)


def wellbeing_page(summary: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Latest reading per measure, as a grid; counts are the code's own."""
    if not summary or summary.get("state") != "ready":
        return {}, []
    readings = int(summary.get("reading_count", 0))
    measures = list(summary.get("measures", []))
    grid = _visual(
        "grid",
        "Latest readings",
        f"{readings} readings",
        [{"label": f"{m['measure']} ({m['unit']})", "value": f"{m['latest']['value']} on {m['latest']['date']}"} for m in measures if m.get("latest")],
    )
    trend = summary.get("trend")
    track = None
    if trend:
        track = _visual(
            "track",
            f"{TITLE_TREND}: {trend['measure']} ({trend['unit']})",
            f"{trend['readings']} readings",
            [
                {
                    "label": f"{block['from']} to {block['through']}",
                    "value": f"{block['mean']} from {block['count']} readings" if block["mean"] else "no readings",
                }
                for block in trend["blocks"]
            ],
        )
    return {"reading_count": readings, "measures": len(measures)}, _keep(grid, track)


def _document_type(title: Any) -> str:
    """The document's type from its file extension (the index holds names and dates only)."""
    suffix = PurePosixPath(str(title)).suffix.lower().lstrip(".")
    return suffix.upper() if suffix else "No extension"


def papers_page(documents: Sequence[Mapping[str, Any]] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The indexed documents of the Documents grant: the newest names and dates, and the count by type. Names and dates only: no text and no folder path.
    Nothing indexed gives no visual at all (an empty visual is hidden)."""
    if documents is None:
        return {}, []
    listed = list(documents)
    newest = [{"label": d["title"], "value": str(d["modified"])[:10] if d.get("modified") else "undated"} for d in listed]
    kinds = Counter(_document_type(d["title"]) for d in listed)
    by_type = [
        {"label": kind, "value": f"{count} document{'' if count == 1 else 's'}"} for kind, count in sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    out = {"document_count": len(listed), "dated": sum(1 for d in listed if d.get("modified"))}
    return out, _keep(
        _visual("list", "Documents", str(len(listed)), newest),
        _visual("list", DOCUMENTS_TYPE_TITLE, str(len(listed)), by_type),
    )


def travel_page(evidence: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Travel quotes read from the owner's travel papers, and how many papers could not be read."""
    if not evidence or evidence.get("state") not in ("ready", "partial"):
        return {}, []
    quotes, unread = list(evidence.get("quotes", [])), list(evidence.get("unread", []))
    out = {"quotes": len(quotes), "unread": len(unread)}
    rows = [{"label": f"Quote {index}", "value": str(quote.get("total", ""))} for index, quote in enumerate(quotes, 1)]
    return out, _keep(_visual("list", "Travel quotes", str(len(quotes)), rows))


def _event_days(event: Mapping[str, Any]) -> str:
    """ "14 March 2026", or "14 March 2026 to 16 March 2026"."""
    first, last = (date.fromisoformat(str(event[name])) for name in ("first", "last"))
    spoken = [f"{day.day} {day.strftime('%B %Y')}" for day in (first, last)]
    return spoken[0] if first == last else " to ".join(spoken)


def photos_page(timeline: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Photos and videos per month from the metadata snapshot, as a carousel of months; the indexed photos grouped by place (only where the index
    holds a place name or the local model's name) and by their recent dates. An empty index gives no visual."""
    if not timeline or timeline.get("state") != "metadata_snapshot":
        return {}, []
    months = list(timeline.get("months", []))
    total = int(timeline.get("total_in_snapshot", 0))
    out = {"total_in_snapshot": total, "input_capped": bool(timeline.get("input_capped", False))}
    rows = [{"label": m["month"], "value": f"{m['photos']} photos, {m['videos']} videos"} for m in months]
    latest = [dict(asset) for asset in timeline.get("latest", [])]  # newest first, as the snapshot sorts them
    places = [dict(group) for group in timeline.get("places", [])]  # the place groups the Core formed (no coordinates); the largest first
    by_place = _visual(
        "list",
        PHOTO_PLACE_TITLE,
        str(sum(int(group["photos"]) for group in places)),
        [{"label": group["label"], "value": f"{group['photos']} photos"} for group in places],
    )
    events = [dict(event) for event in timeline.get("events", [])]
    by_event = _visual(
        "list",
        PHOTO_EVENT_TITLE,
        str(len(events)),
        [{"label": " · ".join(part for part in (event["place"], _event_days(event)) if part), "value": f"{event['photos']} photos"} for event in events],
    )
    days = Counter(str(asset["taken_at"])[:10] if asset.get("taken_at") else "Date unknown" for asset in latest)
    by_date = _visual("list", PHOTO_DATE_TITLE, str(len(latest)), [{"label": day, "value": f"{count} photos"} for day, count in days.items()])
    shown = [(str(thing), int(count)) for thing, count in timeline.get("shown", [])]
    in_them = _visual("list", PHOTO_SHOWN_TITLE, str(len(shown)), [{"label": thing, "value": f"{count} photos"} for thing, count in shown])
    return out, _keep(_visual("carousel", "Photos by month", str(total), rows), by_place, by_event, in_them, by_date)


def energy_page(report: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Measured and estimated energy for the report window, as a split; no advice."""
    summary = (report or {}).get("summary")
    if not summary:
        return {}, []
    measured, estimated = int(summary.get("measured_wh", 0)), int(summary.get("estimated_wh", 0))
    out = {"measured_wh": measured, "estimated_wh": estimated, "missing_seconds": int(summary.get("missing_seconds", 0))}
    split = _visual(
        "split",
        "Energy in the window",
        f"{measured} Wh measured",
        [{"label": "Measured", "value": f"{measured} Wh"}, {"label": "Estimated", "value": f"{estimated} Wh"}],
    )
    return out, _keep(split)


def attachments_visual(page: str, attachments: Sequence[Mapping[str, Any]], _currency: str = "EUR") -> list[dict[str, Any]]:
    """Show reviewed mail attachments; Money totals are grouped only by each attachment's explicit currency."""
    if page == "money":
        groups: dict[str | None, list[Mapping[str, Any]]] = {}
        for attachment in attachments:
            if attachment.get("amount"):
                currency = attachment.get("currency")
                groups.setdefault(currency if isinstance(currency, str) else None, []).append(attachment)
        visuals: list[dict[str, Any]] = []
        for currency, priced in groups.items():
            rows = [
                {
                    "label": item["name"],
                    "value": " ".join(
                        part
                        for part in (
                            f"{currency} {item['amount']}" if currency else f"Amount {item['amount']} (currency not identified)",
                            f"due {item['due']}" if item.get("due") else "",
                        )
                        if part
                    ),
                }
                for item in priced
            ]
            if currency:
                title, value = f"Bills in mail attachments ({currency})", f"{currency} {total_amount(priced):,.2f}"
            else:
                title, value = "Bills in mail attachments", f"{len(priced)} amounts; currency not identified"
            visuals.extend(_keep(_visual("list", title, value, rows)))
        return visuals
    rows = [
        {
            "label": a["name"],
            # the amount and the due date first: a long value is cut at MAX_LABEL, and these are what must not be lost
            "value": " · ".join(
                part
                for part in (
                    f"{a['currency']} {a['amount']}"
                    if a.get("amount") and a.get("currency")
                    else f"amount {a['amount']} (currency not identified)"
                    if a.get("amount")
                    else None,
                    f"due {a['due']}" if a.get("due") else None,
                    a.get("sender"),  # last: a long row is cut at the end, never before the amount
                    str(a["date"])[:10] if a.get("date") else None,
                )
                if part
            ),
        }
        for a in attachments
    ]
    return _keep(_visual("list", "Mail attachments", str(len(attachments)), rows))


def _entry_row(entry: entries.Entry, today: date) -> dict[str, str]:
    """One entry: who or what, the sum and the day, and the sources that state it."""
    status = entry.status(today)
    day = f"{'overdue ' if status == 'overdue' else 'paid ' if status == 'paid' else ''}{(entry.paid_on if status == 'paid' else entry.due) or 'no day'}"
    sources = ", ".join(dict.fromkeys(row.source_type.replace("_", " ") for row in entry.rows))
    value = " · ".join(part for part in (entries.money(entry.amount, entry.currency) if entry.amount is not None else "", day, sources) if part)
    name = entry.party or entry.about or entries.NAMES[entry.kind][0]
    return {"label": f"{name}: {entry.rows[0].title}" if entry.rows[0].title and entry.rows[0].title != name else name, "value": value}


def _chunked(title: str, value: str, rows: Sequence[Mapping[str, str]]) -> list[dict[str, Any]]:
    """Every row, MAX_ITEMS to a visual, so nothing is cut."""
    out = []
    for start in range(0, len(rows), MAX_ITEMS):
        name = title if not start else f"{title} ({start // MAX_ITEMS + 1})"
        out.extend(_keep(_visual("list", name, value, rows[start : start + MAX_ITEMS])))
    return out


def ledger_visuals(found: Mapping[str, Any], room: int) -> list[dict[str, Any]]:
    """The linked entries: what is overdue, then what is coming by kind (past appointments and deliveries and paid bills are not listed as
    due), then how far each source has been read. What does not fit the page's visuals is counted, never cut silently."""
    today: date = found["today"]
    listed: list[entries.Entry] = list(found.get("entries", []))
    states = [(entry, entry.status(today)) for entry in listed if entry.kind in LEDGER_TITLES]
    groups = [("Overdue", [e for e, s in states if s == "overdue"])]
    groups += [(title, [e for e, s in states if e.kind == kind and s in ("upcoming", "undated")]) for kind, title in LEDGER_TITLES.items()]
    groups.append(("Paid bills", [e for e, s in states if s == "paid"]))
    visuals: list[dict[str, Any]] = []
    for title, group in groups:
        if not group:
            continue
        value = " · ".join(part for part in (str(len(group)), entries.total_text(group) if title != "Paid bills" else "") if part)
        visuals.extend(_chunked(title, _label_value(value), [_entry_row(entry, today) for entry in group]))
    coverage = found.get("coverage", {})
    rows = []
    for source, counts in coverage.items():
        if counts["total"]:
            rest = "".join(
                f", {counts[name]} {words}" for name, words in (("waiting", "waiting"), ("unreadable", "unreadable"), ("skipped", "skipped")) if counts[name]
            )
            rows.append({"label": source.replace("_", " "), "value": f"read {counts['read']} of {counts['total']}{rest}"})
    total = sum(c["total"] for c in coverage.values())
    read = _visual("list", READ_TITLE, f"read {sum(c['read'] for c in coverage.values())} of {total}", rows)
    fit = max(room - (1 if read else 0), 0)
    if len(visuals) > fit:
        visuals = visuals[: max(fit, 0)]
        if visuals:
            visuals[-1] = visuals[-1] | {"value": _label_value(f"{visuals[-1]['value']} · more in chat")}
    return visuals + _keep(read) if visuals else []  # a count of files read is not a page: with nothing else there is nothing to show


def _label_value(text: str) -> str:
    return text if len(text) <= MAX_VALUE else text[: MAX_VALUE - 1] + "…"


def trips_visual(records: Sequence[Mapping[str, Any]], facts: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any] | None:
    """The planned trip records as trip cards: destination, start date, and the weather at the destination where the weather fact exists.
    Only planned records with a destination are listed; dated trips first, nearest first. Numbers are trip_weather's."""
    by_trip = {str(fact["trip"]): fact for fact in facts}
    planned = [r for r in records if r.get("destination") and r.get("journey_status", "planned") == "planned"]
    planned.sort(key=lambda r: (not r.get("starts"), str(r.get("starts") or "")[:10], str(r.get("id"))))
    rows = []
    for record in planned:
        fact = by_trip.get(str(record.get("id")))
        undated = "no date" if fact is None else f"{int(fact['days_until'])} days to go"
        parts = [str(record["destination"]), str(record["starts"])[:10] if record.get("starts") else undated]
        if fact is not None:
            parts.append(f"{trip_weather.temperature_text(fact)}, {fact['condition']}")
        rows.append({"label": record.get("title") or record["destination"], "value": " · ".join(parts)})
    return _visual("list", "Trips", str(len(rows)), rows)


def trip_map_visual(pins: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The trip pins as a map visual. Each item is one trip: its id, title, coordinates from the geocoder and a short detail; a pin is never invented here."""
    items = [{key: pin[key] for key in MAP_ITEM_KEYS} for pin in list(pins)[:MAX_ITEMS]]
    if not items:
        return None
    return {"kind": "map", "title": "Trips on the map", "value": str(len(items)), "items": items}


MAIL_TITLE, NEWS_TITLE = "Mail needing you", "News"  # the website draws these two by their titles
ROW_TEXT = 60
LATE_DAYS = 30  # older unpaid mail stays on the Money page


def _short(text: object) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= ROW_TEXT else value[: ROW_TEXT - 1].rstrip() + "…"


def _on_a_card(found: Sequence[entries.Entry], today: date) -> set[str]:
    """The items behind the cards that cannot wait (insights.ledger_cards), so they are not listed a second time."""
    shown = [entry for entry in found if entry.kind in insights.LEDGER_KINDS and entry.status(today) == "overdue"]
    for kind in insights.LEDGER_KINDS:
        coming = next((e for e in found if e.kind == kind and e.status(today) == "upcoming"), None)
        if coming is not None and (date.fromisoformat(str(coming.due)) - today).days <= insights.URGENT_DAYS:
            shown.append(coming)
    return {row.source_id for entry in shown for row in entry.rows}


def mail_needing_you(inputs: Mapping[str, Any]) -> dict[str, Any] | None:
    """Only the mail that asks something of the owner: a reply owed, or a bill or deadline about to fall. Never the whole mailbox."""
    today: date | None = inputs.get(TODAY_KEY)
    if today is None:
        return None
    found = list((inputs.get(LEDGER_KEY) or {}).get("entries") or [])
    seen = _on_a_card(found, today)
    rows: list[dict[str, str]] = []
    mail_source = load_rules().mail_index_source
    for entry in found:
        ids = {row.source_id for row in entry.rows}
        if entry.kind != "reply_owed" or entry.status(today) not in ("upcoming", "undated") or ids & seen:
            continue
        if any(row.source_type == mail_source for row in entry.rows):
            due = f"Reply by {entry.due}" if entry.due else "Waiting for your reply"
            rows.append({"label": _short(entry.party or entry.about or "A message"), "value": due})
        seen |= ids
    for item in (inputs.get("inbox") or {}).get("items") or []:
        if item.get("source_id") in seen:
            continue
        due = str(item.get("due") or "")[:10]
        if item.get("kind") == "reply_owed":
            why = "Waiting for your reply"
        elif item.get("kind") in ("bill", "deadline") and due and -LATE_DAYS <= (date.fromisoformat(due) - today).days <= insights.URGENT_DAYS:
            why = f"Due {due}"
        else:
            continue
        rows.append({"label": _short(item.get("sender") or "A message"), "value": why})
    return _visual("list", MAIL_TITLE, str(len(rows)), rows)


def news_visual(news: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The saved catalogue's newest stories; it says how far it goes, because nothing is fetched."""
    stories = list((news or {}).get("stories") or [])
    rows = [{"label": _short(s["title"]), "value": _short(f"{s['sources'][0]['publisher']} · {s['published']}")} for s in stories]
    return _visual("list", NEWS_TITLE, f"Saved to {news['catalogue_through']}, not live", rows) if news else None


def today_page(cards: Sequence[Mapping[str, str]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The day's mixed items (insights.today_mix: a short list from every granted area, in the model's order). Each row is the item's title and its
    value with the computed detail; no per-area visual is added, so no one area fills the page."""
    rows = [{"label": card["title"], "value": " · ".join(part for part in (card["value"], card["detail"]) if part)} for card in cards]
    return {"cards": len(cards)}, _keep(_visual("list", "Today", str(len(cards)), rows))


BUILDERS: dict[str, Any] = {
    "money": money_page,
    "wellbeing": wellbeing_page,
    "papers": papers_page,  # the Documents page (PAGE_AREAS["documents"]) reads this area
    "travel": travel_page,
    "photos": photos_page,
    "energy": energy_page,
}


def missing_visuals(page: str, inputs: Mapping[str, Any], visuals: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """The visuals this page would show with the input it has, that the Core cannot compute: each with the one input it needs. Nothing is invented."""
    titles = [str(visual["title"]) for visual in visuals]
    out: list[dict[str, str]] = []

    def lack(name: str, present: bool) -> None:
        if present:
            out.append({"visual": name, "needs": MISSING_NEEDS[name]})

    shown = PAGE_AREAS.get(page, ())  # the areas the page reads (policy data)
    if "money" in inputs and "money" in shown:
        lack("spending_by_category", TITLE_CATEGORY not in titles)
        lack("month_end_projection", TITLE_PROJECTION not in titles)
    if "wellbeing" in inputs and "wellbeing" in shown:
        lack("health_trend_30_days", not any(title.startswith(TITLE_TREND) for title in titles))
    if "photos" in inputs and "photos" in shown:
        lack("places_and_events", PHOTO_PLACE_TITLE not in titles and PHOTO_EVENT_TITLE not in titles)
    return out


def build(page: str, inputs: Mapping[str, Any], cards: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    """The page body: status, summary, visuals and insights. `inputs` holds only the areas that were granted and read; an empty `inputs` gives no_source.

    `cards` are the insight cards the caller computed and worded from the same inputs (INS-01). `today` shows every granted area; any other page shows its one area.
    """
    if page not in PAGE_AREAS:
        raise ValueError("unknown page")
    if not inputs:
        return {"status": "no_source", "page": page, "summary": {}, "visuals": [], "insights": [], "missing": []}
    summary: dict[str, Any] = {}
    visuals: list[dict[str, Any]] = []
    if page == "today":
        # Today is the mixed item list only: every granted area contributes through its cards, not through its own visuals
        summary, visuals = today_page(cards)
        return {
            "status": "ok",
            "page": page,
            "summary": summary,
            "visuals": _with_ledger(
                inputs, [*visuals, *day_glance.visuals(inputs.get(DAY_KEY) or {}), *_keep(mail_needing_you(inputs)), *_keep(news_visual(inputs.get(NEWS_KEY)))]
            ),
            "insights": [dict(card) for card in cards],
            "missing": [],
        }
    else:
        for area in PAGE_AREAS[page]:
            if area in inputs:
                summary, visuals = BUILDERS[area](inputs[area])
    facts = list(inputs.get(TRIPS_KEY) or [])
    if page in TRIP_PAGES:
        # the Travel records under the Travel grant; without them, the weather facts stand for the trips they describe
        records = list(inputs.get(TRIP_RECORDS_KEY) or [{"id": f["trip"], "title": f["title"], "destination": f["destination"]} for f in facts])
        visuals.extend(_keep(trips_visual(records, facts)))
    pins = inputs.get(MAP_KEY)
    if pins and page == MAP_PAGE:
        visuals.extend(_keep(trip_map_visual(list(pins))))
    attached = _attachments_of(inputs)
    if attached and page in ATTACHMENT_PAGES:
        currency = str(summary.get("currency", "EUR")) if page == "money" else "EUR"
        visuals.extend(attachments_visual(page, attached, currency))
    return {
        "status": "ok",
        "page": page,
        "summary": summary,
        "visuals": _with_ledger(inputs, visuals),
        "insights": [dict(card) for card in cards],
        "missing": missing_visuals(page, inputs, visuals),
    }


def _with_ledger(inputs: Mapping[str, Any], visuals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The page's visuals with the ledger's after them; the contract bounds a page at MAX_VISUALS."""
    own = visuals[:MAX_VISUALS]
    found = inputs.get(LEDGER_KEY)
    return [*own, *ledger_visuals(found, MAX_VISUALS - len(own))][:MAX_VISUALS] if found else own


def _attachments_of(inputs: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The attachment facts the api passed for the pages: under their own key, or inside the mail input."""
    direct = inputs.get(ATTACHMENTS_KEY)
    if direct is not None:
        return list(direct)
    mail = inputs.get("inbox")
    return list(mail.get("attachments", [])) if isinstance(mail, Mapping) else []
