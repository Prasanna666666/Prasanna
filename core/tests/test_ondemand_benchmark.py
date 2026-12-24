"""PRD-Q14: what an on-demand lookup at the design size actually covers. SYNTHETIC data; times are printed by the benchmark, not asserted."""

from __future__ import annotations

import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1] / "evals"
if str(EVALS) not in sys.path:
    sys.path.insert(0, str(EVALS))

import ondemand_benchmark as bench  # noqa: E402


def test_coverage_of_on_demand_lookups_is_reported_as_it_is():
    result = bench.run()
    for row in result["mail"]:
        expected = 1 if row["query"] == "Q25999" else bench.MAILS // 10
        assert row["matching"] == expected and row["unread"] == 0
        assert row["read"] == min(expected, 8) and row["partial"] is (expected > 8)  # one provider page is read, never the mailbox
    for row in result["documents"]:
        if row["path"] == "search only":
            assert row["read"] == bench.DOCUMENTS and row["target_found"] and row["state"] == "results"
            continue
        assert row["read"] == bench.SHORTLIST_FILES and row["not_read"] == bench.DOCUMENTS - bench.SHORTLIST_FILES
        assert row["state"].startswith("partial")  # never reported as a search of everything
        assert row["target_found"] is (row["query"] != "D7-12")  # an old file nothing in the question points at is not read
