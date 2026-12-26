"""Verify the synthetic foreground benchmark uses real, resumable index slices."""

import runpy
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1] / "bench" / "ingest.py"


def test_synthetic_foreground_lookup_hits_indexed_data_and_yields_with_work_remaining():
    measure = runpy.run_path(str(BENCH))["measure"]
    size = 12
    result = measure(size, size, 3, foreground_probe=True)
    assert result["label"]["includes_foreground_probe"]
    assert "NOT target-Mac" in result["label"]["meaning"]
    for domain in ("mail", "documents"):
        row = result[domain]
        assert row["coverage"]["searched"] == size and row["coverage"]["complete"]
        report = row["foreground_probe"]
        assert report["state"] == "measured_local_index_only"
        assert report["matches"] >= 1 and report["search_ms"] >= 0
        assert report["yielded_with_index_work_remaining"] and report["pending_after_foreground_request"] >= 1
