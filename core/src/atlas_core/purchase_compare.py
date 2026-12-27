"""UC-023: compare purchase options on total cost, quality, warranty, repairability and resale, and work out the return
and warranty windows of a purchase.

Everything here is deterministic. Money is whole minor units (pence, cents) in one currency, so no rounding happens and
options in different currencies are refused rather than converted. A figure the owner or the source did not give is
reported as unknown: it is never guessed, and an option with an unknown cost part has no total and is not ranked on
cost. Dates use the exact Gregorian helpers; a warranty that ends on a day the month does not have is clamped to the
month's last day and says so. Nothing is bought, returned or claimed here: the inventory record carries `return_by`
and `warranty_until`, and the briefing reminds the owner of them."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import CoreError
from .exact import ExactError, add_days, add_months, days_between

COST_PARTS = ("price_minor", "running_minor_per_year", "resale_minor")
MAX_OPTIONS = 20
MAX_YEARS = 30
MAX_SCORE = 10


@dataclass(frozen=True)
class Option:
    """A purchase option: its name, its currency and its price in minor units when known."""

    name: str
    currency: str
    price_minor: int | None = None
    running_minor_per_year: int | None = None  # energy, consumables, subscriptions
    resale_minor: int | None = None  # expected resale value at the end of the years of use
    warranty_months: int | None = None
    repairability: int | None = None  # 0-10, from a named source such as a published repair score
    quality: int | None = None  # 0-10, from a named source such as a reviewed test
    sources: dict[str, str] = field(default_factory=dict)  # figure name -> where it came from


def _whole(value: Any, name: str, *, upper: int | None = None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or (upper is not None and value > upper):
        raise CoreError("invalid_request", f"{name} must be a whole number from 0{f' to {upper}' if upper is not None else ''}")
    return value


def _checked(option: Option) -> Option:
    if not option.name.strip():
        raise CoreError("invalid_request", "every option needs a name")
    for part in COST_PARTS:
        _whole(getattr(option, part), part)
    _whole(option.warranty_months, "warranty_months", upper=MAX_YEARS * 12)
    _whole(option.repairability, "repairability", upper=MAX_SCORE)
    _whole(option.quality, "quality", upper=MAX_SCORE)
    return option


def total_cost(option: Option, years: int) -> int | None:
    """Price plus running cost for the years of use, less the expected resale; None when any part is unknown."""
    parts = [getattr(option, p) for p in COST_PARTS]
    if any(p is None for p in parts):
        return None
    price, running, resale = parts
    return price + running * years - resale


def _validated(options: list[Option], years: int) -> list[Option]:
    """Check the option count, years of use, names and currency; return the checked options."""
    if not 2 <= len(options) <= MAX_OPTIONS:  # noqa: PLR2004  (a comparison needs two options)
        raise CoreError("invalid_request", f"compare between 2 and {MAX_OPTIONS} options")
    if isinstance(years, bool) or not isinstance(years, int) or not 1 <= years <= MAX_YEARS:
        raise CoreError("invalid_request", f"years of use must be a whole number from 1 to {MAX_YEARS}")
    checked = [_checked(o) for o in options]
    if len({o.name for o in checked}) != len(checked):
        raise CoreError("invalid_request", "two options have the same name")
    if len({o.currency for o in checked}) != 1:
        raise CoreError("invalid_request", "all options must be in one currency; nothing is converted")
    return checked


def _option_row(o: Option, years: int) -> dict[str, Any]:
    total = total_cost(o, years)
    unknown = [p for p in (*COST_PARTS, "warranty_months", "repairability", "quality") if getattr(o, p) is None]
    return {
        "name": o.name,
        "total_minor": total,
        "price_minor": o.price_minor,
        "running_minor": None if o.running_minor_per_year is None else o.running_minor_per_year * years,
        "resale_minor": o.resale_minor,
        "warranty_months": o.warranty_months,
        "repairability": o.repairability,
        "quality": o.quality,
        "unknown": unknown,
        "sources": dict(o.sources),
    }


def compare(options: list[Option], years: int) -> dict[str, Any]:
    """A side-by-side comparison. Options with a known total are ranked cheapest first; the others follow, unranked."""
    checked = _validated(options, years)
    rows = [_option_row(o, years) for o in checked]
    known = sorted((r for r in rows if r["total_minor"] is not None), key=lambda r: (r["total_minor"], r["name"]))
    unranked = [r for r in rows if r["total_minor"] is None]
    for rank, row in enumerate(known, 1):
        row["rank"] = rank
    for row in unranked:
        row["rank"] = None
    best = {
        "lowest_total": known[0]["name"] if known else None,
        "longest_warranty": _top(rows, "warranty_months"),
        "most_repairable": _top(rows, "repairability"),
        "highest_quality": _top(rows, "quality"),
    }
    return {"currency": checked[0].currency, "years": years, "options": known + unranked, "best": best}


def _top(rows: list[dict[str, Any]], key: str) -> list[str]:
    """Every option sharing the highest known value (a tie names them all); empty when no option gives the figure."""
    values = [r[key] for r in rows if r[key] is not None]
    if not values:
        return []
    return sorted(r["name"] for r in rows if r[key] == max(values))


def windows(bought_on: str, *, return_days: int | None, warranty_months: int | None) -> dict[str, Any]:
    """The last day to return and the last day of the warranty, as inventory fields `return_by` and `warranty_until`.

    The return window counts calendar days after the purchase day; the warranty runs to its anniversary day (taken as
    the last covered day, which the owner should check against the warranty's own wording)."""
    try:
        out: dict[str, Any] = {"bought_on": bought_on, "return_by": None, "warranty_until": None, "warranty_clamped": False}
        if _whole(return_days, "return_days", upper=365) is not None:
            out["return_by"] = add_days(bought_on, return_days)  # type: ignore[arg-type]
        if _whole(warranty_months, "warranty_months", upper=MAX_YEARS * 12) is not None:
            end, clamped = add_months(bought_on, warranty_months)  # type: ignore[arg-type]
            out["warranty_until"], out["warranty_clamped"] = end, clamped
    except ExactError:
        raise CoreError("invalid_request", "bought_on must be a date as YYYY-MM-DD") from None
    return out


def due(items: list[dict[str, Any]], today: str, *, within_days: int) -> list[dict[str, Any]]:
    """Return and warranty windows that end within `within_days` of today, soonest first; ended windows are not listed."""
    found = []
    try:
        for item in items:
            for key, label in (("return_by", "Return by"), ("warranty_until", "Warranty ends")):
                end = item.get(key)
                if end is None:
                    continue
                left = days_between(today, end)
                if 0 <= left <= within_days:
                    found.append({"name": item["name"], "what": label, "on": end, "days_left": left})
    except ExactError:
        raise CoreError("invalid_request", "dates must be YYYY-MM-DD") from None
    return sorted(found, key=lambda f: (f["days_left"], f["name"], f["what"]))
