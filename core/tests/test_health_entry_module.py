"""Owner-entered Health readings (atlas_core.health_entry): saved as entered, never estimated or advised on."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from atlas_core.errors import CoreError
from atlas_core.health_entry import save_owner_health_reading

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


@dataclass
class FakeStore:
    domain: str = "health"
    saved: list = field(default_factory=list)

    def import_owner_health(self, records, commit_if_permitted, origin):
        commit_if_permitted(lambda: None)
        self.saved.extend(records)
        return True


def body(**over):
    item = {"id": "reading-1", "observed_at": "2026-12-19T08:00:00Z", "measure": "weight", "unit": "kg", "value": "72.5", "basis": "measured"}
    item.update(over)
    return item


def test_an_owner_reading_is_saved_with_its_exact_value_and_source_label():
    store = FakeStore()
    result = save_owner_health_reading(store, body(), c_now=NOW, permitted=lambda: True, commit_if_permitted=lambda write: write() or True)
    assert result == {"id": "reading-1", "status": "saved"}
    [saved] = store.saved
    assert saved.fields["value"] == "72.5" and saved.fields["source"] == "Owner entry"


def test_a_reading_when_the_source_is_not_permitted_is_refused():
    with pytest.raises(CoreError) as refused:
        save_owner_health_reading(FakeStore(), body(), c_now=NOW, permitted=lambda: False, commit_if_permitted=lambda write: True)
    assert refused.value.code == "source_denied"


def test_a_reading_dated_in_the_future_is_refused_as_invalid_request():
    with pytest.raises(CoreError) as refused:
        save_owner_health_reading(FakeStore(), body(observed_at="2026-12-21T08:00:00Z"), c_now=NOW, permitted=lambda: True, commit_if_permitted=lambda w: True)
    assert refused.value.code == "invalid_request"
