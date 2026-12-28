"""The owner's connected home, asked live when a question is about it (UC-052, CHAT-01).

Nothing is copied: the connection is asked at that moment, code adds the readings up and writes one page of plain statements, and the chat reads it with the
owner's other home records under the notes source. Only the few latest pages are held in memory, so that a sentence an answer quotes can be checked."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any, Protocol

from .documents import terms
from .errors import CoreError
from .evidence import StoredSource, sha256_text

SOURCE = "notes"  # the source the owner's home records already stand under
IDENTITY = "live-home-energy"
TITLE = "Home energy now: electricity, power, kWh, consumption, usage, meter and indoor temperature at home"
MAX_PAGES = 4
MAX_DAYS = 31


class Access(Protocol):
    """The owner's grant."""

    def permitted(self, source_type: str) -> bool:
        """Whether this source may be read now."""


def _kwh(wh: int) -> str:
    return f"{wh / 1000:,.1f} kWh"


def _day(text: str) -> str:
    day = date.fromisoformat(text[:10])
    return f"{day:%A} {day.day} {day:%B %Y}"


def _days(rows: list[Mapping[str, Any]]) -> list[str]:
    if not rows:
        return []
    kept = sorted(rows, key=lambda row: str(row["day"]))[-MAX_DAYS:]
    total, most, least = sum(row["energy_wh"] for row in kept), max(kept, key=lambda r: r["energy_wh"]), min(kept, key=lambda r: r["energy_wh"])
    return [
        f"In the latest {len(kept)} full days the home used {_kwh(total)}, on average {_kwh(round(total / len(kept)))} a day.",
        f"The most was {_kwh(most['energy_wh'])} on {_day(most['day'])}; the least was {_kwh(least['energy_wh'])} on {_day(least['day'])}.",
        "Used per day: " + "; ".join(f"{_day(row['day'])} {_kwh(row['energy_wh'])}" for row in reversed(kept)) + ".",
    ]


def page(report: Mapping[str, Any]) -> str | None:
    """What the home reports now, as plain statements with exact sums; None when it reports nothing."""
    summary = report.get("summary")
    if report.get("status") != "available" or not isinstance(summary, Mapping):
        return None
    measured, estimated = int(summary["measured_wh"]), int(summary["estimated_wh"])
    lines = [f"From {_day(summary['starts_at'])} to {_day(summary['ends_at'])} the home used {_kwh(measured)} measured by the meter."]
    if estimated:
        lines.append(f"Another {_kwh(estimated)} is an estimate, not a reading.")
    if summary.get("missing_seconds"):
        lines.append(f"Readings are missing for {summary['missing_seconds'] / 3600:,.1f} hours.")
    lines += _days(list(summary.get("measured_days", [])))
    devices = sorted(summary.get("devices", []), key=lambda row: -int(row["measured_wh"]))
    if devices:
        lines.append("Measured per device: " + "; ".join(f"{row['id']} {_kwh(int(row['measured_wh']))}" for row in devices) + ".")
    if comfort := summary.get("comfort"):
        last = comfort[-1]
        how = "measured" if last["quality"] == "measured" else "estimated"
        temperature, humidity = last["temperature_tenths_c"] / 10, last["humidity_tenths_percent"] / 10
        lines.append(f"Indoors it was {temperature:.1f} °C with {humidity:.0f} % humidity at {last['observed_at'][:16].replace('T', ' ')} ({how}).")
    return "\n".join([TITLE, *lines])


class LiveHome:
    """The connected home as something a question can look into."""

    def __init__(self, energy: Callable[[], Mapping[str, Any]], access: Access) -> None:
        self._energy, self._access = energy, access
        self._words = set(terms(TITLE))
        self._pages: OrderedDict[str, str] = OrderedDict()

    def search(self, source_type: str, query: str) -> list[dict[str, Any]]:
        """The home's page when the question is about it, else nothing and the home is not asked."""
        if source_type != SOURCE or not self._words.intersection(terms(query)) or not self._access.permitted(SOURCE):
            return []
        try:
            text = page(self._energy())
        except (CoreError, OSError, KeyError, TypeError, ValueError):
            return []  # a home that does not answer leaves the other records to answer from
        if text is None:
            return []
        version = sha256_text(text)
        identity = f"{IDENTITY}-{version[:16]}"
        self._pages[identity] = text
        self._pages.move_to_end(identity)
        while len(self._pages) > MAX_PAGES:
            self._pages.popitem(last=False)
        evidence = {
            "source_id": identity,
            "source_type": SOURCE,
            "version_sha256": version,
            "locator": {"kind": "message_part", "message_part": "body"},
            "span": {"start": 0, "end": len(text)},
        }
        return [{"evidence": evidence, "text": text, "derived": True}]

    def get(self, source_id: str) -> StoredSource | None:
        """One of the latest pages, while the owner's grant stands."""
        text = self._pages.get(source_id) if source_id.startswith(IDENTITY) else None
        if text is None or not self._access.permitted(SOURCE):
            return None
        return StoredSource(source_id, SOURCE, text, parts={"body": (0, len(text))}, title="Home energy")
