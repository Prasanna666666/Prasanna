"""The website's local read of Health, Finance and Travel (SCR-03, SCR-04, SCR-05 in docs/REQUIREMENTS.md): it calls the summaries by path, returns their JSON, and refuses anything else. Synthetic values only; nothing is opened on disk."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_local_records import LocalRecords, open_service


class FakeService:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def health_summary(self, days):
        self.calls.append(("health", days))
        if self.fail:
            raise OSError("store unavailable")
        return {"summary": "synthetic health"}

    def finance_summary(self):
        self.calls.append(("finance",))
        return {"summary": "synthetic finance"}

    def compare_trips(self, body):
        self.calls.append(("travel", body))
        return {"total": "synthetic"}


def test_each_summary_path_returns_the_service_json():
    service = FakeService()
    local = LocalRecords(service)
    assert local.fetch("/v1/health/summary") == {"summary": "synthetic health"}
    assert local.fetch("/v1/finance/summary") == {"summary": "synthetic finance"}
    assert local.post("/v1/travel/compare", {"budget": "100"}) == {"total": "synthetic"}
    assert service.calls[0] == ("health", None)


def test_an_unknown_path_is_refused_and_nothing_is_called():
    service = FakeService()
    local = LocalRecords(service)
    assert local.fetch("/v1/anything/else") is None
    assert local.post("/v1/health/summary", {}) is None
    assert service.calls == []


def test_a_store_failure_shows_not_connected_not_an_error():
    local = LocalRecords(FakeService(fail=True))
    assert local.fetch("/v1/health/summary") is None


def test_no_open_service_is_available_here():
    """Until the owner's store can be opened on the Mac, the website has no service and stays not connected."""
    assert open_service(Path("/nonexistent-synthetic")) is None
