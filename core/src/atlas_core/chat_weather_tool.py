"""The chat's `weather_lookup` tool: the model may ask for the owner's weather, the Core runs the existing deterministic provider, and the
reading goes back to the model. Nothing here decides when to call it: the model chooses, and no keyword in code triggers a call.

The model asks with one JSON line, `{"tool": "weather_lookup", "args": {"place": "<name>"}}`, or `{"tool": "weather_lookup", "args": {}}` for the
owner's saved city. The line is parsed strictly; anything else is an ordinary answer. At most MAX_ROUNDS tool runs happen per answer. A reply that
still asks for the tool after the last round, or quotes a number the tool did not return, is replaced by a plain refusal and never shown.

The model is injected as `ask(prompt) -> text`, so this module imports no model runtime. The provider is the one in `weather.py`; a named place
goes to the provider as the location, and the provider geocodes it. Only a plain place name (letters and simple punctuation, no digits) may leave.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .chat_internet import personal_data_refusal
from .weather import COLDEST_C, CONDITIONS, HOTTEST_C, NOT_CONFIGURED, OK, PROVIDER_ERROR, WeatherProvider, WeatherReading, load_settings

TOOL_NAME = "weather_lookup"
MAX_ROUNDS = 2  # tool runs per answer; the model is asked again after each
MIN_PLACE_CHARS, MAX_PLACE_CHARS = 2, 80
MAX_TIME_CHARS = 40
PLACE_REFUSED = "place_not_plain"  # a named place with digits or symbols (an address, an id) never leaves the Core
REFUSED_TEXT = "I could not check the weather, so no answer was written."
TOOL_INSTRUCTION = (
    "To check the current weather, write one line only: "
    '{"tool": "weather_lookup", "args": {"place": "<place name>"}}, or {"tool": "weather_lookup", "args": {}} for the owner\'s saved city. '
    "Otherwise answer normally. Quote only numbers that a weather_lookup result gives you."
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass(frozen=True)
class Call:
    """One weather request: a named place, or None for the owner's saved city."""

    place: str | None


@dataclass(frozen=True)
class Outcome:
    """The final text of one answer, how many tool runs it used, and the closed status of each run (never the place or the key)."""

    text: str
    rounds: int
    statuses: tuple[str, ...]


def parse(text: str) -> Call | None:  # noqa: PLR0911 - one refusal per rule
    """The weather call in the model's reply, or None when the reply is an answer. Any other tool name or shape is None."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict) or set(data) != {"tool", "args"} or data["tool"] != TOOL_NAME:
        return None
    args = data["args"]
    if not isinstance(args, dict) or not set(args) <= {"place"}:
        return None
    place = args.get("place")
    if place is None:
        return Call(None)
    if not isinstance(place, str) or not MIN_PLACE_CHARS <= len(place.strip()) <= MAX_PLACE_CHARS or _CONTROL.search(place):
        return None
    return Call(place.strip())


def looks_like_call(text: str) -> bool:
    """Whether the reply is trying to call the tool, even if the call is malformed. Such a reply is never shown as an answer."""
    return TOOL_NAME in text and '"tool"' in text


def _reading(reading: Any) -> bool:
    return (
        isinstance(reading, WeatherReading)
        and isinstance(reading.temperature_c, float)
        and COLDEST_C <= reading.temperature_c <= HOTTEST_C
        and reading.condition in CONDITIONS
        and isinstance(reading.observed_at, str)
        and 0 < len(reading.observed_at) <= MAX_TIME_CHARS
    )


def lookup(call: Call, settings_path: Path, provider: WeatherProvider | None) -> dict[str, Any]:
    """Run the provider once. The place is the named place, else the saved city. No place and no saved city is not_configured, with no call."""
    settings = load_settings(settings_path)
    place = call.place if call.place is not None else (settings.location if settings is not None else None)
    if place is None or provider is None:
        return {"status": NOT_CONFIGURED}
    if call.place is not None and personal_data_refusal(call.place) is not None:
        return {"status": PLACE_REFUSED}  # nothing is sent to the provider
    try:
        # The key is the owner's saved key; the Open-Meteo provider never sends it. A named place without saved settings uses an empty key.
        reading = provider.current(place, settings.key if settings is not None else "")
    except Exception:  # noqa: BLE001 - a provider failure is one closed status; its text may hold the key or the place
        return {"status": PROVIDER_ERROR}
    if not _reading(reading):
        return {"status": PROVIDER_ERROR}
    return {
        "status": OK,
        "place": place,
        "temperature_c": reading.temperature_c,
        "condition": reading.condition,
        "observed_at": reading.observed_at,
    }


def result_line(result: dict[str, Any]) -> str:
    """The tool result as exactly one line for the model. No provider text is included; only the closed fields."""
    if result["status"] != OK:
        return f"weather_lookup: {result['status']}"
    return (
        f"weather_lookup: place={result['place']}; temperature_c={result['temperature_c']}; "
        f"condition={result['condition']}; observed_at={result['observed_at']}"
    )


def _numbers(text: str) -> set[float]:
    return {float(token) for token in _NUMBER.findall(text)}


def _quotes_only_tool_numbers(text: str, lines: list[str]) -> bool:
    allowed = set().union(*(_numbers(line) for line in lines)) if lines else set()
    return _numbers(text) <= allowed


def answer(prompt: str, ask: Callable[[str], str], settings_path: Path, provider: WeatherProvider | None) -> Outcome:
    """Ask the model; while it requests weather_lookup (at most MAX_ROUNDS times), run the lookup and ask again with its result."""
    text = ask(prompt)
    results: list[dict[str, Any]] = []
    lines: list[str] = []
    while len(results) < MAX_ROUNDS:
        call = parse(text)
        if call is None:
            break
        result = lookup(call, settings_path, provider)
        results.append(result)
        lines.append(result_line(result))
        text = ask(f"{prompt}\n\n{lines[-1]}\nAnswer the question now, quoting only numbers from the weather_lookup line above.")
    statuses = tuple(str(result["status"]) for result in results)
    if looks_like_call(text) or (results and not _quotes_only_tool_numbers(text, lines)):
        return Outcome(REFUSED_TEXT, len(results), statuses)
    return Outcome(text, len(results), statuses)


__all__ = ["MAX_ROUNDS", "TOOL_INSTRUCTION", "TOOL_NAME", "Call", "Outcome", "answer", "lookup", "parse", "result_line"]
