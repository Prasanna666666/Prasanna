"""Bounded Test leaderboards (atlas_core.cricket_leaders)."""

from datetime import date

from atlas_core.cricket_leaders import leaders


def match(mid, day, batting):
    return {"match": mid, "date": day, "batting": batting}


def bat(pid, name, team, runs):
    return {"id": pid, "name": name, "team": team, "runs": runs}


MATCHES = [
    match("1", date(2026, 1, 1), [bat("p1", "Alpha", "NZ", 50), bat("p2", "Beta", "NZ", 80), bat("p3", "Gamma", "AUS", 99)]),
    match("2", date(2026, 2, 1), [bat("p1", "Alpha", "NZ", 30)]),
]


def test_leaders_total_each_batter_for_the_named_team_only_and_rank_ties_equally():
    result = leaders(MATCHES, "NZ", "AUS", "runs", 10)
    assert result["status"] == "snapshot_leaders"
    rows = {row["player_id"]: row for row in result["rows"]}
    assert set(rows) == {"p1", "p2"}
    assert rows["p1"]["total"] == 80 and rows["p1"]["appearances"] == 2
    assert rows["p2"]["total"] == 80
    assert rows["p1"]["rank"] == rows["p2"]["rank"] == 1


def test_a_metric_with_no_data_says_so():
    assert leaders([{"match": "9", "date": date(2026, 3, 1)}], "NZ", "AUS", "runs", 10) == {"status": "no_batting_data"}
