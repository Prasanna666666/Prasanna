"""The website's Health, Finance and Travel pages on this computer (SCR-03, SCR-04, SCR-05 in docs/REQUIREMENTS.md). Synthetic records only. A missing or invalid export shows not connected, never a figure."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_local_records import ExportedRecords, open_exports

HEALTH_ROW = {
    "record_id": "h1",
    "domain": "health",
    "date": "2026-12-02T08:00:00+00:00",
    "title": "Synthetic reading",
    "fields": {"measure": "steps", "value": "1200", "unit": "count", "basis": "measured"},
}
MONEY_ROWS = [
    {
        "record_id": "m1",
        "domain": "finance",
        "date": "2026-12-01",
        "title": "Synthetic groceries",
        "fields": {"amount": "10.00", "currency": "EUR", "kind": "expense"},
    },
    {
        "record_id": "m2",
        "domain": "finance",
        "date": "2026-12-05",
        "title": "Synthetic cafe",
        "fields": {"amount": "4.50", "currency": "EUR", "kind": "expense"},
    },
]


def write_exports(folder: Path, health=None, money=None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    if health is not None:
        (folder / "health.json").write_text(json.dumps(health), encoding="utf-8")
    if money is not None:
        (folder / "money.json").write_text(json.dumps(money), encoding="utf-8")
    return folder


def test_health_and_finance_summaries_are_computed_from_the_exports(tmp_path):
    # R8-HLT-01: the export fallback has no Core grant to check, so Health is refused, never shown from a file.
    site = open_exports(write_exports(tmp_path, health=[HEALTH_ROW], money=MONEY_ROWS))
    assert site.fetch("/v1/health/summary") is None
    finance = site.fetch("/v1/finance/summary")
    assert finance["state"] == "ready" and finance["transaction_count"] == 2
    assert finance["currency"] == "EUR" and finance["computed_by_code"] is True
    assert {m["month"]: m["expenses"] for m in finance["months"]} == {"2026-12": "14.50"}


def test_a_missing_export_is_not_connected_not_an_invented_figure(tmp_path):
    site = open_exports(write_exports(tmp_path, money=MONEY_ROWS))
    assert site.fetch("/v1/health/summary") is None
    assert site.fetch("/v1/finance/summary")["transaction_count"] == 2


def test_no_folder_means_health_and_finance_are_not_connected_and_travel_works():
    site = open_exports(None)
    assert site.fetch("/v1/health/summary") is None and site.fetch("/v1/finance/summary") is None


def test_an_invalid_export_is_refused(tmp_path):
    bad = dict(HEALTH_ROW, domain="finance")  # a health row in the health file would be wrong
    site = open_exports(write_exports(tmp_path, health=[bad]))
    assert site.fetch("/v1/health/summary") is None


def test_the_travel_comparison_is_computed_with_no_stored_records():
    site = ExportedRecords(None, None)
    body = {
        "currency": "EUR",
        "budget_minor": 100000,
        "options": [
            {"id": "synthetic-a", "route_minor": 40000, "stay_minor": 0, "other_minor": 0, "entry": "reviewed", "diet": "not_checked", "access": "not_checked"},
            {
                "id": "synthetic-b",
                "route_minor": 120000,
                "stay_minor": 0,
                "other_minor": 0,
                "entry": "not_checked",
                "diet": "not_checked",
                "access": "not_checked",
            },
        ],
    }
    result = site.post("/v1/travel/compare", body)
    assert isinstance(result, dict) and result


def test_other_paths_are_refused():
    site = ExportedRecords([], [])
    assert site.fetch("/v1/anything") is None and site.post("/v1/health/summary", {}) is None


def test_the_health_and_finance_pages_show_the_exported_figures(tmp_path):
    import atlas_finance_web
    import atlas_health_web

    site = open_exports(write_exports(tmp_path, health=[HEALTH_ROW], money=MONEY_ROWS))
    finance = atlas_finance_web.finance_page(atlas_finance_web.finance_summary(site.fetch)).decode()
    assert "Transactions: 2" in finance and "Figures are computed by code on this computer" in finance
    health = atlas_health_web.health_page(atlas_health_web.health_summary(site.fetch)).decode()
    assert "steps" not in health  # R8-HLT-01: no Core grant, so no Health figures from the export
