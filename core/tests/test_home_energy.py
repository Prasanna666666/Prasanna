"""Meter evidence and elapsed-time coverage; no hardware readings are invented."""

from datetime import UTC, datetime

from atlas_core.home_energy import EnergyReportError, aggregate_energy


def interval(start, end, wh, quality="measured"):
    return {"starts_at": start, "ends_at": end, "energy_wh": wh, "quality": quality}


def report(*rows):
    # The fall-back day in Eindhoven lasts 25 hours.
    return {"starts_at": "2026-10-25T00:00:00+02:00", "ends_at": "2026-10-26T00:00:00+01:00", "intervals": list(rows)}


def test_mixed_quality_and_missing_hour_across_daylight_saving():
    estimated = interval("2026-10-25T03:00:00+01:00", "2026-10-26T00:00:00+01:00", 1_003, "estimated")
    measured = interval("2026-10-25T00:00:00+02:00", "2026-10-25T02:00:00+01:00", 605)
    result = aggregate_energy(report(estimated, measured))
    assert result.starts_at == datetime(2026, 10, 24, 22, tzinfo=UTC)
    assert (result.measured_wh, result.estimated_wh) == (605, 1_003)
    assert (result.measured_seconds, result.estimated_seconds, result.missing_seconds) == (10_800, 75_600, 3_600)


def test_empty_is_missing_not_zero_usage():
    result = aggregate_energy(report())
    assert result.measured_seconds == result.estimated_seconds == 0
    assert result.missing_seconds == 90_000


def test_rejects_repeated_intervals_naive_clocks_and_non_integer_energy():
    start, end = "2026-10-25T00:00:00+02:00", "2026-10-25T01:00:00+02:00"
    sample = interval(start, end, 100)
    for malformed in (report(sample, sample), report(interval(start[:19], end, 100)), report(interval(start, end, True)), report(interval(start, end, -1))):
        try:
            aggregate_energy(malformed)
        except EnergyReportError:
            pass
        else:
            raise AssertionError("Invalid energy report was accepted")


def test_only_connected_home_bridge_is_read_and_disconnect_removes_access():
    import json

    from atlas_core.connectors import ConnectorHub, MemorySecrets, RestProfileAdapter
    from atlas_core.contracts import validate

    class Gateway:
        def register(self, spec):
            pass

        def revoke_connector(self, id):
            pass

        def allow_connector(self, id, withheld=frozenset()):
            pass

    calls = []
    data = report(interval("2026-10-25T00:00:00+02:00", "2026-10-25T02:00:00+01:00", 605))

    def transport(method, url, headers, body):
        calls.append(url)
        assert method == "GET" and body is None and headers["Authorization"] == "Bearer synthetic"
        return 200, json.dumps(data if url.endswith("/energy") else {"ok": True}).encode()

    bridge = "https://bridge.example.invalid"
    hub = ConnectorHub(Gateway(), MemorySecrets(), {"home": RestProfileAdapter(transport)})
    assert hub.home_energy() == {"status": "not_connected", "summary": None}
    assert not calls
    hub.link("home", {"address": bridge, "token": "synthetic"})
    result = hub.home_energy()
    validate("HomeEnergyResponse", result, "1.1")
    assert result["summary"]["measured_wh"] == 605 and result["summary"]["missing_seconds"] == 79_200
    assert calls == [bridge + "/atlas/v1/ping", bridge + "/atlas/v1/read/energy"]
    hub.unlink("home")
    assert hub.home_energy() == {"status": "not_connected", "summary": None}
    assert len(calls) == 2


def test_measured_meter_hours_do_not_turn_power_or_comfort_into_energy():
    starts = "2026-12-12T06:00:00+01:00"
    middle = "2026-12-12T07:00:00+01:00"
    last_known = "2026-12-12T08:00:00+01:00"
    payload = {"starts_at": starts, "ends_at": "2026-12-12T09:00:00+01:00", "intervals": [
        interval(starts, middle, 400), interval(middle, last_known, 600),
    ]}  # fmt: skip
    summary = aggregate_energy(payload)
    assert (summary.measured_wh, summary.estimated_wh) == (1_000, 0)
    assert (summary.measured_seconds, summary.estimated_seconds, summary.missing_seconds) == (7_200, 0, 3_600)
    for extra in ({"instantaneous_w": 650}, {"temperature_c": 19}, {"thermostat_schedule": "warm"}, {"cumulative_kwh": 42}):
        try:
            aggregate_energy({**payload, "intervals": [payload["intervals"][0] | extra]})
        except EnergyReportError:
            pass
        else:
            raise AssertionError("Non-interval evidence was accepted as energy")


def test_equal_elapsed_periods_are_compared_only_with_complete_real_measurements():
    start, boundary, end = "2026-10-25T00:00:00+02:00", "2026-10-25T11:30:00+01:00", "2026-10-26T00:00:00+01:00"
    a, b = interval(start, boundary, 1000), interval(boundary, end, 1500)
    result = aggregate_energy(report(a, b))
    assert result.comparison is not None
    assert (result.comparison.earlier_wh, result.comparison.later_wh) == (1000, 1500)
    assert result.comparison.split_at == datetime(2026, 10, 25, 10, 30, tzinfo=UTC)
    for incomplete in (report(a), report(a, {**b, "quality": "estimated"}), report(interval(start, end, 2500))):
        assert aggregate_energy(incomplete).comparison is None


def test_reconnecting_the_same_home_bridge_does_not_restore_an_inflight_old_report():
    from atlas_core.connectors import ConnectorHub, MemorySecrets

    class Gateway:
        def register(self, spec):
            pass

        def revoke_connector(self, id):
            pass

        def allow_connector(self, id, withheld=frozenset()):
            pass

    class Bridge:
        reconnect = True

        def check(self, credentials):
            return "ok"

        def read(self, scope, credentials):
            if self.reconnect:
                self.reconnect = False
                hub.unlink("home")
                hub.link("home", fields)
            return report(interval("2026-10-25T00:00:00+02:00", "2026-10-25T02:00:00+01:00", 605))

    fields = {"address": "https://bridge.example.invalid", "token": "synthetic"}
    hub = ConnectorHub(Gateway(), MemorySecrets(), {"home": Bridge()})
    hub.link("home", fields)
    assert hub.home_energy() == {"status": "unavailable", "summary": None}
    assert hub.home_energy()["summary"]["measured_wh"] == 605


def test_heating_change_uses_only_symmetric_measured_boundaries_even_if_rest_has_gaps():
    start = "2026-10-25T02:00:00+02:00"
    change = "2026-10-25T02:00:00+01:00"  # second occurrence of 02:00
    end = "2026-10-25T03:00:00+01:00"
    first, second = interval(start, change, 620), interval(change, end, 450)
    exact = datetime.fromisoformat(change)
    result = aggregate_energy(report(first, second), exact)
    assert result.comparison is None
    comparison, seconds = result.change_comparison
    assert (comparison.earlier_wh, comparison.later_wh, seconds) == (620, 450, 3_600)
    assert aggregate_energy(report(first, {**second, "quality": "estimated"}), exact).change_comparison is None
    assert aggregate_energy(report(first, second), datetime.fromisoformat("2026-10-25T02:30:00+02:00")).change_comparison is None


def test_daily_history_shows_only_complete_measured_days_without_prorating():
    data = {
        "starts_at": "2026-12-10T00:00:00Z",
        "ends_at": "2026-12-15T00:00:00Z",
        "intervals": [
            interval("2026-12-10T00:00:00Z", "2026-12-10T12:00:00Z", 1200),
            interval("2026-12-10T12:00:00Z", "2026-12-11T00:00:00Z", 1300),
            interval("2026-12-11T00:00:00Z", "2026-12-12T00:00:00Z", 3000, "estimated"),
            interval("2026-12-12T01:00:00Z", "2026-12-13T01:00:00Z", 1900),
            interval("2026-12-14T00:00:00Z", "2026-12-15T00:00:00Z", 0),
        ],
    }
    rows = aggregate_energy(data).measured_days
    assert [(day.isoformat(), amount) for day, amount in rows] == [("2026-12-10", 2500), ("2026-12-14", 0)]


def test_optional_device_meters_and_indoor_observations_never_change_the_total():
    from atlas_core.home_energy import bridge_energy

    initial = "2026-10-25T00:00:00+02:00"
    mid = "2026-10-25T01:00:00+02:00"
    raw = report(interval(initial, mid, 710))
    response = {
        **raw,
        "devices": [
            {"id": "heater", "intervals": [interval(initial, mid, 220)]},
            {"id": "fan", "intervals": [interval(initial, mid, 61, "estimated")]},
        ],
        "comfort": [
            {"observed_at": mid, "temperature_tenths_c": 195, "humidity_tenths_percent": 574, "quality": "measured"},
            {"observed_at": initial, "temperature_tenths_c": 180, "humidity_tenths_percent": 612, "quality": "estimated"},
        ],
    }
    total, details = bridge_energy(response, None)
    assert total.measured_wh == 710
    assert [row["measured_wh"] for row in details["devices"]] == [220, 0]
    assert [row["estimated_wh"] for row in details["devices"]] == [0, 61]
    assert [row["missing_seconds"] for row in details["devices"]] == [86_400, 86_400]
    assert [row["quality"] for row in details["comfort"]] == ["estimated", "measured"]
    assert [row["humidity_tenths_percent"] for row in details["comfort"]] == [612, 574]


def test_duplicate_devices_and_impossible_readings_fail_closed():
    import pytest

    from atlas_core.home_energy import bridge_energy

    raw = report()
    device = {"id": "heater", "intervals": []}
    sample = {"observed_at": raw["starts_at"], "temperature_tenths_c": 190, "humidity_tenths_percent": 1001, "quality": "measured"}
    with pytest.raises(EnergyReportError, match="invalid_devices"):
        bridge_energy({**raw, "devices": [device, device]}, None)
    with pytest.raises(EnergyReportError, match="invalid_comfort"):
        bridge_energy({**raw, "comfort": [sample]}, None)


def test_home_energy_response_is_withheld_after_bridge_replacement_during_encoding(tmp_path, monkeypatch):
    from test_first_use_workflow import _api
    from test_operations_api import OpsWorld

    from atlas_core.connectors import MemorySecrets

    class Bridge:
        def check(self, credentials):
            return "ok"

        def read(self, scope, credentials):
            assert scope == "energy"
            return report(interval("2026-10-25T00:00:00+02:00", "2026-10-25T02:00:00+01:00", 605))

    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": Bridge()})
    link = {"fields": {"address": "https://example.invalid", "token": "synthetic"}}
    try:
        core = world.build()
        own = _api(world, core)
        own("POST", "/v1/connectors/home/connect", link)
        route = "/v1/home/energy"
        assert own("GET", route)["summary"]["measured_wh"] == 605
        encode = core.api._reply

        def replace_before_reply(status, value, contract, version="1.0"):
            reply = encode(status, value, contract, version)
            if contract == "HomeEnergyResponse" and value["status"] == "available":
                own("POST", "/v1/connectors/home/disconnect", {})
                own("POST", "/v1/connectors/home/connect", link)
            return reply

        monkeypatch.setattr(core.api, "_reply", replace_before_reply)
        assert own("GET", route) == {"status": "unavailable", "summary": None}
    finally:
        world.close()
