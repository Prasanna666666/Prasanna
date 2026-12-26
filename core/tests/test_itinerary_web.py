"""SCR-05: an itinerary stop may carry a source label (the text of the owner's supplied quote). SYNTHETIC data only.

The label is text. It is saved in the owner's trip with the stop, shown escaped, and never turned into a link, opened or fetched:
the edit path calls only the Core's travel_edit route, and a value with an address or a control character is refused.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_trip_workspace as workspace  # noqa: E402

from atlas_core.travel_itinerary import validate_wire  # noqa: E402

START, END = "2027-01-03T08:00+01:00", "2027-01-05T20:00+01:00"
NONCE = "a" * 32


class FakeLink:
    """Records every call. The only route an itinerary edit may use is travel_edit."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, str]] = []

    def travel_edit(self, payload: dict, key: str) -> dict:
        self.calls.append(("travel_edit", payload, key))
        return {"status": "done"}


def trip(rows: list[dict] | None = None) -> dict:
    plan = json.dumps(rows or [], separators=(",", ":"))
    return {"id": "trip-1", "version": 3, "fields": {"title": "Synthetic trip", "starts": START, "ends": END, "itinerary_plan": plan}}


def stop(**changes) -> dict:
    form = {
        "version": "3",
        "entry": "",
        "nonce": NONCE,
        "operation": "save",
        "title": "Synthetic museum visit",
        "place": "Synthetic square 1",
        "starts": "2027-01-03T10:00+01:00",
        "ends": "2027-01-03T12:00+01:00",
        "buffer_minutes": "15",
    }
    form.update(changes)
    return form


def row(**changes) -> dict:
    base = {
        "id": "museum",
        "title": "Synthetic museum visit",
        "place": "Synthetic square 1",
        "starts": "2027-01-03T10:00+01:00",
        "ends": "2027-01-03T12:00+01:00",
        "buffer_minutes": 15,
    }
    base.update(changes)
    return base


def test_a_stop_saved_with_a_source_label_keeps_that_label_in_the_trip(monkeypatch):
    link = FakeLink()
    answer = workspace.edit(link, trip(), stop(source="Synthetic guide, page 4"))
    assert answer == "Trip stop saved. Undo from Actions."
    ((name, payload, key),) = link.calls
    assert name == "travel_edit" and key == "travel-stop-" + NONCE
    saved = validate_wire(payload["fields"]["itinerary_plan"], START, END)
    assert saved[0]["source"] == "Synthetic guide, page 4"


def test_a_stop_without_a_source_label_is_saved_exactly_as_before():
    link = FakeLink()
    workspace.edit(link, trip(), stop())
    saved = json.loads(link.calls[0][1]["fields"]["itinerary_plan"])
    assert "source" not in saved[0]
    assert set(saved[0]) == {"id", "title", "place", "starts", "ends", "buffer_minutes"}


def test_an_entry_saved_before_the_label_existed_still_validates():
    old = [row()]
    assert validate_wire(json.dumps(old), START, END)[0]["id"] == "museum"


@pytest.mark.parametrize(
    "label",
    [
        "https://example.invalid/quote",  # an address is not a label: nothing is opened
        "www.example.invalid/quote",
        "  ",
        "line\nbreak",
        "x" * 121,
        12,
    ],
)
def test_a_source_that_is_an_address_empty_or_too_long_is_refused(label):
    with pytest.raises(ValueError):
        validate_wire(json.dumps([row(source=label)]), START, END)


def test_an_address_typed_as_a_source_is_refused_by_the_edit_and_nothing_is_saved():
    link = FakeLink()
    answer = workspace.edit(link, trip(), stop(source="https://example.invalid/quote"))
    assert answer.startswith("Stop not changed")
    assert link.calls == []


def test_the_stop_page_shows_the_label_escaped_and_offers_the_field():
    html = workspace.panel(trip([row(source="<b>Synthetic</b> quote")]))
    assert "source: &lt;b&gt;Synthetic&lt;/b&gt; quote" in html
    assert "<b>Synthetic</b>" not in html
    assert "name='source'" in html


def test_a_stop_without_a_label_shows_no_source_text():
    html = workspace.panel(trip([row()]))
    assert "source:" not in html


def test_the_workspace_keeps_no_fetch_path():
    source = (TOOLS / "atlas_trip_workspace.py").read_text(encoding="utf-8")
    assert "urllib" not in source and "requests" not in source and "http.client" not in source
