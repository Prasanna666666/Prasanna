"""HLT-02 and UC-018 on the Health page: trends and medication detail (UC-018), and the import, entry and reconciliation receipts (HLT-02). Synthetic data only.

The page renders only what the Core returns. A denied summary shows no figures, trends, medication entries or receipts.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_health_web import health_page

READY = {
    "state": "ready",
    "reading_count": 3,
    "computed_by_code": True,
    "measures": [
        {
            "measure": "Body weight",
            "unit": "kg",
            "count": 3,
            "latest": {"date": "2026-10-09", "value": "71.4", "basis": "measured", "source": "Apple Health export"},
            "trend": {
                "state": "recorded_change",
                "first": {"date": "2026-10-01", "value": "72.0", "basis": "measured", "source": "Owner CSV"},
                "change": "-0.6",
            },
            "minimum": "71.4",
            "maximum": "72.0",
            "average": "71.73",
            "average_is_rounded": True,
            "bases": {"measured": 3, "estimated": 0, "unlabelled": 0},
        }
    ],
}


def _with_trend(trend):
    measure = {**READY["measures"][0], "trend": trend}
    return {**READY, "measures": [measure]}


MEDS = {
    "entries": [
        {"id": "m-2", "recorded_at": "2026-10-09T08:00:00+00:00", "name": "Ibuprofen <b>", "note": "Owner's own words: 200 mg"},
        {"id": "m-1", "recorded_at": "2026-10-02T08:00:00+00:00", "name": "Vitamin D", "note": ""},
    ],
    "has_earlier": False,
}


def test_a_recorded_change_shows_the_first_and_latest_reading_and_the_change_in_the_unit():
    page = health_page(READY).decode()
    assert "Change since 2026-10-01 (measured, from Owner CSV): -0.6 kg; latest measured." in page
    assert "2026-10-01" in page and "72.0" in page


def test_a_trend_names_its_source_from_the_latest_reading():
    page = health_page(READY).decode()
    assert "2026-10-09: 71.4 (measured, from Apple Health export)" in page


def test_an_ambiguous_or_single_day_trend_is_stated_and_no_change_is_invented():
    ambiguous = health_page(_with_trend({"state": "ambiguous"})).decode()
    single_day = health_page(_with_trend({"state": "insufficient_dates"})).decode()
    for page in (ambiguous, single_day):
        assert "Change since" not in page
    assert "readings on an end date disagree" in ambiguous
    assert "not enough distinct dates" in single_day


def test_medication_entries_are_shown_newest_first_escaped_and_labelled_as_the_owners_words():
    page = health_page(READY, medications=MEDS).decode()
    assert "Ibuprofen &lt;b&gt;" in page and "<b>" not in page.split("Medication log", 1)[1]
    assert "Owner&#x27;s own words: 200 mg" in page or "Owner's own words: 200 mg" in page
    assert page.index("Ibuprofen") < page.index("Vitamin D")
    assert "Not a prescription, schedule or advice." in page


def test_an_empty_medication_log_says_so_and_no_entries_are_invented():
    page = health_page(READY, medications={"entries": [], "has_earlier": False}).decode()
    assert "No medication entries." in page


def test_medication_entries_are_not_shown_when_the_grant_is_denied():
    denied = {"state": "denied", "reading_count": 0, "measures": [], "computed_by_code": True}
    page = health_page(denied, medications=MEDS).decode()
    assert "Ibuprofen" not in page and "Medication log" not in page


def test_medications_are_not_shown_when_the_core_did_not_send_them():
    assert "Medication log" not in health_page(READY).decode()


def test_an_import_receipt_reconciles_imported_duplicate_and_skipped_counts_with_reasons():
    receipt = {"imported": 4, "duplicates": 2, "skipped": 5, "omitted": {"outside_period": 3, "unsupported": 1, "unreadable": 1}}
    page = health_page(READY, receipt=receipt).decode()
    assert "Imported 4. Already saved 2. Skipped 5." in page
    assert "outside the chosen dates 3; unsupported measure 1; unreadable 1." in page


def test_an_entry_receipt_says_saved_or_already_saved():
    assert "Reading saved." in health_page(READY, receipt={"id": "r1", "status": "saved"}).decode()
    assert "Reading already saved." in health_page(READY, receipt={"id": "r1", "status": "already_saved"}).decode()


def test_an_unknown_receipt_status_from_the_core_is_not_reported_as_saved():
    page = health_page(READY, receipt={"id": "r1", "status": "<script>x"}).decode()
    assert "Reading not confirmed." in page and "<script>x" not in page
    assert "already saved" not in page


def test_without_a_write_route_the_page_shows_no_import_or_entry_form():
    page = health_page(READY).decode()
    assert "action='/health/" not in page
    assert "Import and entry are not available on this site yet." in page


def test_with_a_write_route_the_page_offers_the_import_and_entry_forms_to_the_core_routes():
    page = health_page(READY, writable=True).decode()
    assert "action='/v1/health/import-csv'" not in page  # the site posts to its own route, never straight to the Core
    assert "action='/health/import-csv'" in page
    assert "action='/health/import/apple-export'" in page
    assert "action='/health/readings'" in page
    assert "action='/health/medication-log'" in page
    assert "enctype='multipart/form-data'" in page


def test_a_denied_summary_shows_no_entry_forms_with_figures_and_no_receipt():
    denied = {"state": "denied", "reading_count": 0, "measures": [], "computed_by_code": True}
    page = health_page(denied, writable=True, receipt={"imported": 1, "duplicates": 0, "skipped": 0, "omitted": {}}).decode()
    assert "Imported 1" not in page


def test_each_medication_entry_has_a_remove_control_only_when_writable():
    assert "/health/medication-log/remove" not in health_page(READY, medications=MEDS).decode()
    assert "action='/health/medication-log/remove'" in health_page(READY, medications=MEDS, writable=True).decode()
