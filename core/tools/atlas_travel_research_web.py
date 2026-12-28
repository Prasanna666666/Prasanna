"""Selected travel evidence and reviewed provider quote comparison; never performs a booking."""

from __future__ import annotations

from html import escape
from typing import Any
from urllib.parse import urlsplit

import atlas_travel_web as travel
from atlas_shell import close_shell, open_shell
from atlas_style import CSS

RESEARCH = "/travel/research"
QUOTE_COMPARE = "/travel/quote-compare"
POSTS = frozenset({RESEARCH, QUOTE_COMPARE})
CORE_PATH = "/v1/travel/research"
CATEGORIES = {
    "route": "Transport / route",
    "lodging": "Lodging",
    "entry_rules": "Entry rules",
    "vegetarian": "Vegetarian food",
    "accessibility": "Accessibility",
}
MAX = 5
MIN_QUOTES = 2


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _link(url: str) -> str:
    try:
        parsed = urlsplit(url)
        if parsed.scheme == "https" and parsed.netloc == parsed.hostname and not parsed.query and not parsed.fragment:
            return f"<a href='{_e(url)}' rel='noopener noreferrer' target='_blank'>Original source</a>"
    except ValueError:
        pass
    return "Original source unavailable"


def form() -> str:
    """Render the research form with one row per allowed source category."""
    rows = []
    for number in range(1, MAX + 1):
        options = "".join(
            f"<option value='{key}'{' selected' if i == number else ''}>{_e(name)}</option>" for i, (key, name) in enumerate(CATEGORIES.items(), 1)
        )
        rows.append(
            f"<label>Source {number} <select name='kind{number}'>{options}</select> <input type='url' name='url{number}' maxlength='500' placeholder='https://publisher.example/page'></label>"
        )
    return (
        "<details class='card'><summary>Research routes, stays and travel requirements</summary><p>Choose exact public pages from already approved websites. Atlas reads each once; no trip data or personal context is sent. The local model only selects exact source text. No rules, food or access are assumed current or guaranteed.</p>"
        f"<form method='post' action='{RESEARCH}'>{''.join(rows)}<button>Compare selected evidence</button></form></details>"
        "<details class='card'><summary>Compare provider booking quotes</summary><p>Enter two or three exact received quote IDs. Atlas reads them only; nothing is booked or paid.</p>"
        f"<form method='post' action='{QUOTE_COMPARE}'><label>Quote 1 <input name='quote1' required></label><label>Quote 2 <input name='quote2' required></label><label>Quote 3 <input name='quote3'></label><button>Compare reviewed quotes</button></form></details>"
    )


def _page(body: str) -> bytes:
    return (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Travel evidence</title><style>{CSS}</style></head><body>{open_shell('travel')}<h1>Travel evidence</h1>{body}<p><a href='/pages/travel'>Back to trip</a></p>{close_shell()}</body></html>"
    ).encode()


def research(link: Any, entered: dict[str, str]) -> bytes:
    """Read the chosen source pages and return the research page."""
    sources = [{"category": entered.get(f"kind{i}", ""), "url": entered[f"url{i}"].strip()} for i in range(1, MAX + 1) if entered.get(f"url{i}", "").strip()]
    if link is None or not sources or any(row["category"] not in CATEGORIES for row in sources):
        return _page("<p>Choose at least one approved exact source page; no reading occurred.</p>")
    result = link.post(CORE_PATH, {"sources": sources})
    if not isinstance(result, dict):
        return _page("<p>Selected evidence unavailable. Nothing is claimed about costs or travel requirements.</p>")
    returned = result.get("sources") or []
    extracts = result.get("extracts") or []
    read = [row for row in returned if row.get("state") == "read"]
    groups = []
    for kind, label in CATEGORIES.items():
        cards = []
        for row in [item for item in returned if item.get("category") == kind]:
            if row.get("state") != "read":
                cards.append("<article class='card'><p>Source unavailable or not usable; no claim made.</p></article>")
                continue
            quotes = [item["quote"] for item in extracts if item.get("id") == row.get("id") and item.get("quote") and item["quote"] in row.get("excerpt", "")]
            quote = (
                "".join(f"<blockquote>{_e(item)}</blockquote>" for item in quotes)
                if quotes and result.get("status") == "verified_quotes"
                else "<p>No verified model extract; inspect source text.</p>"
            )
            cards.append(
                f"<article class='card'><p>Retrieved {_e(row.get('retrieved_at'))} · publication: {_e(row.get('published_at') or 'not supplied')}</p>{quote}"
                f"<details><summary>Exact source excerpt {'(partial)' if row.get('partial') else ''}</summary><pre>{_e(row.get('excerpt'))}</pre></details>"
                f"<p>{_link(row['url'])} · version {_e(row.get('content_hash'))}</p></article>"
            )
        groups.append(f"<section><h2>{_e(label)}</h2><div class='panels'>{''.join(cards) or '<p>No source selected; unknown.</p>'}</div></section>")
    return _page(
        f"<p>{len(read)} of {len(sources)} selected sources read. Model status: {_e(result.get('status'))}. Publisher text is not independent verification. Contradictions or missing terms remain unresolved.</p>"
        + "".join(groups)
    )


def compare_quotes(link: Any, entered: dict[str, str]) -> bytes:
    """Compare two or three quotes by their exact IDs and return the comparison page."""
    ids = [entered.get(f"quote{i}", "").strip() for i in range(1, 4) if entered.get(f"quote{i}", "").strip()]
    if link is None or len(ids) < MIN_QUOTES or len(set(ids)) != len(ids) or any(not travel.QUOTE_ID.fullmatch(ident) for ident in ids):
        return _page("<p>Choose two or three distinct exact quote IDs.</p>")
    offers = []
    for ident in ids:
        result = link.post(travel.CORE_BOOKING_PATH, {"quote_id": ident})
        offers.append(result.get("offer") if isinstance(result, dict) and result.get("status") == "reported_offer" else None)
    actual = [offer for offer in offers if isinstance(offer, dict)]
    equivalent = (
        len(actual) == len(ids)
        and len({(offer.get("currency"), offer.get("travellers")) for offer in actual}) == 1
        and all(type(offer.get("total_minor")) is int for offer in actual)
    )
    lowest = min((offer["total_minor"] for offer in actual), default=None) if equivalent else None
    winner = ", ".join(_e(offer["id"]) for offer in actual if lowest is not None and offer["total_minor"] == lowest)
    cards = "".join(
        f"<section class='card'><h2>{_e(ident)}</h2>{travel._offer(offer) if isinstance(offer, dict) else '<p>Provider quote unavailable or expired.</p>'}</section>"
        for ident, offer in zip(ids, offers, strict=True)
    )
    return _page(
        f"<p>{len(actual)} of {len(ids)} quotes available. {'Lowest total: ' + winner if winner else 'No comparable complete lowest total.'} Different itineraries may not be equivalent; review terms and expiry.</p>{cards}"
    )
