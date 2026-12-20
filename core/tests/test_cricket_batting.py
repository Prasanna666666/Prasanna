"""Player statistics from local Cricsheet deliveries, with stable identities and explicit coverage."""

import json
from zipfile import ZipFile

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.cricket_batting import extract_batting

QUERY = 'How many runs did "V Kohli" score for India against Australia in men\'s Tests between 2020 and 2024?'
IMPORT = "/v1/interests/test-stats/import"
STATS = "/v1/interests/test-stats"


def match(name, player_id, day, *, missing=False, gender="male", runs=(4, 0)):
    return {
        "info": {
            "match_type": "Test",
            "dates": [day],
            "gender": gender,
            "teams": ["India", "Australia"],
            "outcome": {"result": "draw"},
            "players": {"India": [name], "Australia": ["Fixture Bowler"]},
            "registry": {"people": {name: player_id}},
            **({"missing": ["delivery-data"]} if missing else {}),
        },
        "innings": [
            {
                "team": "India",
                "overs": [
                    {"over": 0, "deliveries": [{"batter": name, "runs": {"batter": score, "extras": 3, "total": score + 3}} for score in runs]},
                ],
            }
        ],
    }


def write_archive(root, name, matches):
    path = root / name
    with ZipFile(path, "w") as archive:
        for key, row in matches.items():
            archive.writestr(f"{key}.json", json.dumps(row))
    return path


def test_signed_cricket_import_aggregates_batter_runs_by_stable_id_and_does_not_count_extras(tmp_path):
    world = OpsWorld(tmp_path)
    rows = {
        "43": match("V Kohli", "abcdef43", "2021-01-19"),
        "44": match("Virat Kohli", "abcdef43", "2021-12-01", runs=(6, 2)),
        "45": match("V Kohli", "abcdef43", "2022-01-19", missing=True, runs=(50,)),
        "46": match("V Kohli", "abcdef43", "2022-02-19", gender="female", runs=(80,)),
    }
    core = world.build()
    try:
        signed = _api(world, core)
        receipt = signed("POST", IMPORT, {"path": str(write_archive(tmp_path, "tests.zip", rows))})
        assert receipt["matches"] == 4
        result = signed("POST", STATS, {"question": QUERY})
        assert result == {
            "status": "snapshot_batting",
            "player": "Virat Kohli",
            "player_id": "abcdef43",
            "team": "india",
            "opponent": "australia",
            "matches": 3,
            "batting_matches": 2,
            "appearances": 2,
            "runs": 12,
            "first_date": "2021-01-19",
            "last_date": "2021-12-01",
            "match_ids": ["44", "43"],
        }
        rows["47"] = match("V Kohli", "abcdef44", "2023-03-19", runs=(1,))
        signed("POST", IMPORT, {"path": str(write_archive(tmp_path, "ambiguous.zip", rows))})
        assert signed("POST", STATS, {"question": QUERY}) == {"status": "ambiguous_player"}
        signed("POST", IMPORT, {"path": str(write_archive(tmp_path, "results-only.zip", {"45": rows["45"]}))})
        assert signed("POST", STATS, {"question": QUERY}) == {"status": "no_batting_data"}
    finally:
        world.close()


def test_malformed_or_cross_team_player_registrations_cannot_make_partial_batting_look_complete():
    row = match("V Kohli", "abcdef43", "2021-01-19")
    row["innings"][0]["overs"][0]["deliveries"][1]["batter"] = "Unrecorded player"
    assert extract_batting(row) is None
    row = match("V Kohli", "not-an-id", "2021-01-19")
    assert extract_batting(row) is None
    row = match("V Kohli", "abcdef43", "2021-01-19", runs=(True,))
    assert extract_batting(row) is None


def test_snapshot_batting_average_uses_dismissals_not_innings_or_extras_and_refuses_gaps(tmp_path):
    world = OpsWorld(tmp_path)
    query = 'What was the batting average of "V Kohli" for India against Australia in men\'s Tests between 2020 and 2024?'
    score = match("V Kohli", "abcdef43", "2021-01-19", runs=(4, 1))
    score["innings"][0]["overs"][0]["deliveries"][-1]["wickets"] = [{"kind": "caught", "player_out": "V Kohli"}]
    alias = match("Virat Kohli", "abcdef43", "2021-12-01", runs=(6, 2))
    alias["innings"][0]["overs"][0]["deliveries"][-1]["wickets"] = [{"kind": "retired hurt", "player_out": "Virat Kohli"}]
    third = match("V Kohli", "abcdef43", "2022-01-20", runs=(1,))
    third["innings"][0]["overs"][0]["deliveries"][0]["wickets"] = [{"kind": "run out", "player_out": "V Kohli"}]
    matches = {"43": score, "44": alias, "45": third}
    core = world.build()
    try:
        signed = _api(world, core)
        signed("POST", IMPORT, {"path": str(write_archive(tmp_path, "average.zip", matches))})
        answer = signed("POST", STATS, {"question": query})
        assert (answer["status"], answer["runs"], answer["dismissals"], answer["average"]) == ("snapshot_batting", 14, 2, "7.00")
        assert answer["match_ids"] == ["45", "44", "43"] and answer["batting_matches"] == 3
        signed("POST", IMPORT, {"path": str(write_archive(tmp_path, "not-out.zip", {"44": alias}))})
        result = signed("POST", STATS, {"question": query.replace('"V Kohli"', '"Virat Kohli"')})
        assert result["dismissals"] == 0 and result["average"] is None
        third["innings"][0]["overs"][0]["deliveries"][0]["wickets"][0]["kind"] = "not-a-supported-dismissal"
        signed("POST", IMPORT, {"path": str(write_archive(tmp_path, "unknown.zip", matches))})
        assert signed("POST", STATS, {"question": query}) == {"status": "no_batting_average"}
        assert signed("POST", STATS, {"question": QUERY})["runs"] == 14  # known runs are not lost
    finally:
        world.close()


def test_non_striker_run_out_without_facing_a_ball_is_a_zero_run_dismissal():
    row = match("V Kohli", "abcdef43", "2021-01-19", runs=(4,))
    row["info"]["players"]["India"].append("Fixture Non-Striker")
    row["info"]["registry"]["people"]["Fixture Non-Striker"] = "1234abcd"
    row["innings"][0]["overs"][0]["deliveries"][0]["wickets"] = [{"kind": "run out", "player_out": "Fixture Non-Striker"}]
    counts = {p["id"]: p for p in extract_batting(row)}
    assert counts["1234abcd"]["runs"] == 0 and counts["1234abcd"]["dismissals"] == 1
    assert counts["abcdef43"]["runs"] == 4 and counts["abcdef43"]["dismissals"] == 0


def test_highest_individual_innings_does_not_add_both_innings_of_one_test(tmp_path):
    from atlas_core.cricket_import import export_snapshot
    from atlas_core.cricket_stats import query_stats

    world = OpsWorld(tmp_path)
    core = world.build()
    first = match("V Kohli", "abcdef43", "2021-01-19", runs=(4,))
    first["innings"] += match("V Kohli", "abcdef43", "2021-01-19", runs=(5,))["innings"]
    best = match("V Kohli", "abcdef43", "2021-02-19", runs=(6,))
    later = match("V Kohli", "abcdef43", "2021-03-19", runs=(6,))
    source = write_archive(tmp_path, "highest.zip", {"43": first, "44": best, "45": later})
    query = 'What was the highest innings score of "V Kohli" for India against any opponent in men\'s Tests between 2020 and 2024 in draws only?'
    try:
        call = _api(world, core)
        call("POST", IMPORT, {"path": str(source)})
        result = call("POST", STATS, {"question": query})
        assert result["runs"] == 21 and result["highest_innings"] == 6 and result["highest_matches"] == 2
        assert result["highest_match_ids"] == ["45", "44"] and result["outcome_filter"] == "draws"
        target = tmp_path / "legacy.json"
        export_snapshot(source, target)
        legacy = json.loads(target.read_text())
        legacy["matches"][0]["batting"][0].pop("highest_innings")
        target.write_text(json.dumps(legacy))
        assert query_stats(target, query, world.clock().date()) == {"status": "no_batting_highest"}
        assert query_stats(target, QUERY, world.clock().date())["runs"] == 21
    finally:
        world.close()


def test_a_batting_match_list_over_the_limit_states_how_many_were_left_out(tmp_path):
    world = OpsWorld(tmp_path)
    query = 'What was the batting average of "V Kohli" for India against Australia in men\'s Tests between 2020 and 2024?'
    matches = {}
    for n in range(1, 28):  # 27 matches; the answer lists 25 of them and says so
        matches[str(n)] = match("V Kohli", "abcdef43", f"2021-{1 + (n - 1) // 28:02d}-{(n - 1) % 28 + 1:02d}", runs=(4, 0))  # one player id
    core = world.build()
    try:
        signed = _api(world, core)
        signed("POST", IMPORT, {"path": str(write_archive(tmp_path, "many.zip", matches))})
        answer = signed("POST", STATS, {"question": query})
        assert answer.get("status") == "snapshot_batting", answer
        assert answer["batting_matches"] == 27 and len(answer["match_ids"]) == 25
        assert answer["match_ids_left_out"] == 2
    finally:
        core.close() if hasattr(core, "close") else None
