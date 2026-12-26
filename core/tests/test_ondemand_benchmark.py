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
        assert row["unread"] == 0 and row["searches"] <= bench.gmail.MAIL_SEARCHES and row["read"] <= 8 * row["searches"]  # never the mailbox
        if row["query"] == "Q25999":
            assert (row["searches"], row["read"], row["partial"], row["target_found"]) == (1, 1, False, True)
        elif row["query"] == "invoice OR Q10":  # an old message holding all the words is found by the narrower search
            assert row["target_found"] and row["partial"]
        else:
            assert row["searches"] == bench.gmail.MAIL_SEARCHES and row["read"] == 8 + 4 * 7 and row["partial"]  # each older page repeats one
            assert row["target_found"] is (row["wanted"] == "m25800")  # the 21st newest is reached; the oldest is not, and it says partial
    for row in result["documents"]:
        assert row["read"] == bench.DOCUMENTS and row["not_read"] == 0 and row["target_found"] and row["state"] == "results"
