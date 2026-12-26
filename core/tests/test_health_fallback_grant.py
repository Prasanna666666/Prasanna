"""R8-HLT-01: the explicit export fallback must not show Health data without a Core grant (G-021, HLT-01 in docs/REQUIREMENTS.md).

The signed path (core/src/atlas_core/api.py _restricted_summary, service.health_summary) answers `denied` when no grant is current.
The website's export fallback (core/tools/atlas_local_records.py) has no grant source, so it must refuse Health rather than show steps.
Synthetic data only; the export folder is a pytest temporary folder.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_local_records import ExportedRecords, open_exports

from atlas_core.records import Record

STEPS_ROW = {
    "record_id": "h-steps-1",
    "domain": "health",
    "date": "2026-12-02T08:00:00+00:00",
    "title": "Synthetic steps reading",
    "fields": {"measure": "steps", "value": "1200", "unit": "count", "basis": "measured"},
}
MONEY_ROW = {
    "record_id": "m-1",
    "domain": "finance",
    "date": "2026-12-01",
    "title": "Synthetic groceries",
    "fields": {"amount": "10.00", "currency": "EUR", "kind": "expense"},
}


def write_export(folder: Path, name: str, rows: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(rows), encoding="utf-8")


def test_the_export_fallback_does_not_return_steps_without_a_core_grant(tmp_path):
    write_export(tmp_path, "health.json", [STEPS_ROW])
    site = open_exports(tmp_path)
    assert site.fetch("/v1/health/summary") is None


def test_the_export_fallback_refuses_health_even_when_the_export_is_built_directly(tmp_path):
    steps = Record(STEPS_ROW["record_id"], "health", STEPS_ROW["date"], STEPS_ROW["title"], STEPS_ROW["fields"])
    site = ExportedRecords([steps], None)
    assert site.fetch("/v1/health/summary") is None


def test_finance_from_the_export_is_refused_because_a_withdrawn_grant_cannot_be_seen(tmp_path):
    # R10 finding: the export is a copy that cannot see a Core withdrawal, so Finance is refused like Health.
    write_export(tmp_path, "money.json", [MONEY_ROW])
    site = open_exports(tmp_path)
    assert site.fetch("/v1/finance/summary") is None
