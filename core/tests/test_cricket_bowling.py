"""Historical credits from explicit Cricsheet delivery fields; no live or inferred wickets."""

import json
from datetime import date
from zipfile import ZipFile

from atlas_core.contracts import validate
from atlas_core.cricket_bowling import extract_bowling
from atlas_core.cricket_import import export_snapshot
from atlas_core.cricket_stats import query_stats

QUESTION = 'How many wickets did "A Bowler" take for India against Australia in men\'s Tests between 2020 and 2024?'
TODAY = date(2026, 12, 17)


def archive_match():
    return {
        "info": {"match_type": "Test", "teams": ["India", "Australia"], "dates": ["2024-01-01"],
                 "gender": "male", "outcome": {"winner": "India"},
                 "players": {"India": ["A Bowler", "B Bowler"], "Australia": ["A Batter", "B Batter"]},
                 "registry": {"people": {"A Bowler": "aa000001", "B Bowler": "aa000002", "A Batter": "ab000001", "B Batter": "ab000002"}}},
        "innings": [{"team": "Australia", "overs": [{"deliveries": [
            {"batter": "A Batter", "bowler": "A Bowler", "runs": {"batter": 0},
             "wickets": [{"kind": "caught and bowled", "player_out": "A Batter"}]},
            {"batter": "B Batter", "bowler": "A Bowler", "runs": {"batter": 0},
             "wickets": [{"kind": "run out", "player_out": "B Batter"}]},
            {"batter": "B Batter", "bowler": "B Bowler", "runs": {"batter": 1}},
        ]}]}],
    }  # fmt: skip


def test_exact_wickets_from_import_ignore_run_outs_and_show_distinct_coverage(tmp_path):
    archive = tmp_path / "tests.zip"
    result = tmp_path / "stats.json"
    with ZipFile(archive, "w") as packed:
        match = archive_match()
        packed.writestr("9001.json", json.dumps(match))
        match["info"]["dates"] = ["2024-02-01"]
        match.pop("innings")
        packed.writestr("9002.json", json.dumps(match))
    assert export_snapshot(archive, result)["matches"] == 2
    answer = query_stats(result, QUESTION, TODAY)
    validate("CricketStatsResponse", answer, "1.1")
    assert answer["status"] == "snapshot_bowling"
    assert (answer["wickets"], answer["appearances"], answer["bowling_matches"], answer["matches"]) == (1, 1, 1, 2)
    assert answer["match_ids"] == ["9001"]
    zero = query_stats(result, QUESTION.replace("A Bowler", "B Bowler"), TODAY)
    assert zero["status"] == "snapshot_bowling" and zero["wickets"] == 0


def test_bad_wicket_data_yields_no_bowling_subset_not_a_guessed_tally():
    document = archive_match()
    delivery = document["innings"][0]["overs"][0]["deliveries"][0]
    delivery["wickets"][0]["kind"] = "unknown"
    assert extract_bowling(document) is None
    delivery["wickets"][0]["kind"] = "stumped"
    delivery["bowler"] = "Not on roster"
    assert extract_bowling(document) is None


def test_leader_ranks_preserve_ties_and_make_a_truncated_tie_visible(tmp_path):
    one = archive_match()
    balls = one["innings"][0]["overs"][0]["deliveries"]
    balls[-1]["wickets"] = [{"kind": "bowled", "player_out": "B Batter"}]
    archive = tmp_path / "local.zip"
    result = tmp_path / "snapshot.json"
    with ZipFile(archive, "w") as packed:
        packed.writestr("9001.json", json.dumps(one))
    export_snapshot(archive, result)
    query = "Top {} wicket takers for India against Australia in men's Tests between 2020 and 2024?"
    first = query_stats(result, query.format(1), TODAY)
    validate("CricketStatsResponse", first, "1.1")
    assert first["tied_cutoff"] and first["players"] == 2
    all_ = query_stats(result, query.format(5), TODAY)
    assert [row["rank"] for row in all_["rows"]] == [1, 1]
    assert [row["total"] for row in all_["rows"]] == [1, 1]
    assert all(row["match_ids"] == ["9001"] for row in all_["rows"])
