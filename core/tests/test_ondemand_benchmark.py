"""PRD-Q14: on-demand lookup coverage at the design size. Synthetic data only."""

from __future__ import annotations

import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1] / "evals"
if str(EVALS) not in sys.path:
    sys.path.insert(0, str(EVALS))

import ondemand_benchmark as bench  # noqa: E402


def test_live_provider_search_is_bounded_and_reports_partial_coverage():
    result = bench.run()
    for row in result["mail"]:
        assert row["unread"] == 0
        assert row["searches"] == 1 and row["read"] <= 8
        if row["query"] in {"Q25999", "Q10"}:
            assert row["read"] == 1 and not row["partial"] and row["target_found"]
        else:
            assert row["read"] == 8 and row["partial"] and not row["target_found"]
    for row in result["documents"]:
        assert row["read"] == bench.DOCUMENTS and row["not_read"] == 0 and row["target_found"] and row["state"] == "results"
