"""The local owner-selected portfolio preview does not retain or infer inputs."""

import json
from datetime import date
from io import BytesIO, StringIO

import pytest

from atlas_core.investment_preview import MAX_BYTES, run

NOW = date(2026, 12, 13)
RAW = {
    "version": 1,
    "priced_on": "2026-12-12",
    "positions": [{"position_id": "p1", "account_id": "fixture", "pie_id": "one", "instrument_id": "fund-a", "currency": "EUR", "value_minor": 1234}],
    "target_bps": {"fund-a": 10000},
}


def _run(data):
    out, err = StringIO(), StringIO()
    status = run(BytesIO(data), out, err, NOW)
    return status, out.getvalue(), err.getvalue()


def test_explicit_input_yields_a_dated_read_only_preview():
    status, stdout, stderr = _run(json.dumps(RAW).encode())
    assert status == 0 and stderr == ""
    result = json.loads(stdout)
    assert result["priced_on"] == "2026-12-12" and result["total_minor"] == 1234
    assert result["reporting_currency"] == "EUR" and result["exposures"][0]["actual_bps"] == 10000
    assert result["exposures"][0]["sources"] == [["fixture", "one", "p1"]]


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (b"\xff", "invalid_json"),
        (b"x" * (MAX_BYTES + 1), "input_too_large"),
        (b'{"version":1,"version":2}', "duplicate_field"),
        (json.dumps({**RAW, "owner_label": "SECRET"}).encode(), "invalid_snapshot"),
        (json.dumps({**RAW, "version": True}).encode(), "unsupported_version"),
        (json.dumps({**RAW, "priced_on": "2026-12-14"}).encode(), "invalid_date"),
        (json.dumps({**RAW, "positions": [{**RAW["positions"][0], "value_minor": 12.34}]}).encode(), "invalid_position"),
    ],
)
def test_invalid_snapshots_refuse_without_echoing_content(payload, reason):
    assert _run(payload) == (1, "", f"portfolio-preview: refused {reason}\n")


def test_fee_scenario_uses_same_gross_return_and_rounds_once():
    settings = {"years": 2, "gross_return_bps": 1000, "current_fee_bps": 100, "alternative_fee_bps": 50}
    fixture = {**RAW, "positions": [{**RAW["positions"][0], "value_minor": 100_000}], "fee_scenario": settings}
    status, stdout, stderr = _run(json.dumps(fixture).encode())
    assert status == 0 and stderr == ""
    assert json.loads(stdout)["fee_scenario"] == {
        **settings,
        "currency": "EUR",
        "starting_minor": 100_000,
        "no_fee_minor": 121_000,
        "current_minor": 118_592,
        "alternative_minor": 119_793,
        "alternative_delta_minor": 1_201,
    }


@pytest.mark.parametrize("change", [{"years": True}, {"current_fee_bps": -1}, {"alternative_fee_bps": 2001}, {"gross_return_bps": 10001}, {"fee": 100}])
def test_fee_scenario_refuses_ambiguous_fee_inputs(change):
    settings = {"years": 2, "gross_return_bps": 1000, "current_fee_bps": 100, "alternative_fee_bps": 50, **change}
    status, stdout, stderr = _run(json.dumps({**RAW, "fee_scenario": settings}).encode())
    assert (status, stdout, stderr) == (1, "", "portfolio-preview: refused invalid_fee_scenario\n")
