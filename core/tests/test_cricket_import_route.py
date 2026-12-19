"""Import an owner-selected local ZIP through the shipping signed path, without touching the source."""

import json
from zipfile import ZipFile

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.identity import sign_request

ROUTE = "/v1/interests/test-stats/import"


def test_signed_owner_archive_import_is_atomic_and_serves_historical_results(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    archive = tmp_path / "matches.zip"
    payload = {
        "info": {
            "match_type": "Test",
            "dates": ["2021-01-15", "2021-01-19"],
            "gender": "male",
            "teams": ["India", "Australia"],
            "outcome": {"winner": "India"},
        },
    }
    with ZipFile(archive, "w") as output:
        output.writestr("43.json", json.dumps(payload))
        output.writestr("../outside.json", "must not be extracted")
    original = archive.read_bytes()
    try:
        signed = _api(world, core)
        data = json.dumps({"path": str(archive)}).encode()
        member = sign_request(world.device_key, "phone-device-0001", "POST", ROUTE, data, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", ROUTE, member, data)).status == 403
        question = {"question": "How many men's Tests did India win against Australia between 2020 and 2024?"}
        stats = "/v1/interests/test-stats"
        assert signed("POST", stats, question)["status"] == "snapshot_unavailable"
        receipt = signed("POST", ROUTE, {"path": str(archive)})
        assert receipt == {"status": "imported", "matches": 1, "first_date": "2021-01-19", "last_date": "2021-01-19"}
        assert signed("POST", stats, question)["count"] == 1
        assert archive.read_bytes() == original
        assert not (tmp_path / "outside.json").exists()
        suspect = tmp_path / "link.zip"
        suspect.symlink_to(archive)
        signed("POST", ROUTE, {"path": str(suspect)}, status=400)
        broken = tmp_path / "broken.zip"
        broken.write_bytes(b"not a zip")
        signed("POST", ROUTE, {"path": str(broken)}, status=400)
        assert signed("POST", stats, question)["count"] == 1
        conflicting = tmp_path / "conflicting.zip"
        with ZipFile(conflicting, "w") as output:
            output.writestr("43.json", json.dumps(payload).replace('"winner": "India"', '"winner": "Australia", "winner": "India"'))
        signed("POST", ROUTE, {"path": str(conflicting)}, status=400)
        assert signed("POST", stats, question)["count"] == 1
        assert str(tmp_path) not in repr(receipt)
    finally:
        world.close()


def test_signed_stats_filters_player_metrics_and_rankings_before_aggregation(tmp_path):
    from test_cricket_bowling import archive_match

    world = OpsWorld(tmp_path)
    core = world.build()
    archive = tmp_path / "filtered-tests.zip"
    cases = (
        ("9001", "2024-01-02", "Example Oval", "Example City", "Example Trophy"),
        ("9002", "2024-02-02", "Other Park", "Other City", "Other Trophy"),
        ("9003", "2024-03-02", None, None, None),
    )
    try:
        with ZipFile(archive, "w") as packed:
            for code, stamp, venue, city, event in cases:
                doc = archive_match()
                doc["info"]["dates"] = [stamp]
                if venue:
                    doc["info"].update(venue=venue, city=city, event={"name": event})
                packed.writestr(f"{code}.json", json.dumps(doc))
        signed = _api(world, core)
        assert signed("POST", ROUTE, {"path": str(archive)})["matches"] == 3
        base = 'How many wickets did "A Bowler" take for India against Australia in men\'s Tests between 2020 and 2024'
        leader = "Top 1 wicket takers for India against Australia in men's Tests between 2020 and 2024"
        bats = 'How many runs did "B Batter" score for Australia against India in men\'s Tests between 2020 and 2024'

        def stats(question):
            return signed("POST", "/v1/interests/test-stats", {"question": question})

        assert stats(f"{base}?")["wickets"] == 3
        dated = leader.replace("between 2020 and 2024", "between 2024-02-01 and 2024-02-02")
        exact = stats(f'{dated} at "Other Park"?')
        assert exact["matches"] == exact["covered"] == 1 and exact["rows"][0]["match_ids"] == ["9002"]
        assert stats(f'{dated} at "Example Oval"?') == {"status": "no_matching_rows"}
        answer = stats(f'{base} at "example oval"?')
        assert (answer["wickets"], answer["matches"], answer["match_ids"]) == (1, 1, ["9001"])
        answer = stats(f'{leader} in the series "Other Trophy"?')
        assert answer["matches"] == answer["covered"] == 1
        assert answer["rows"][0]["match_ids"] == ["9002"] and answer["rows"][0]["total"] == 1
        result = stats(f'{bats} in "Other City"?')
        assert (result["runs"], result["matches"], result["match_ids"]) == (1, 1, ["9002"])
        assert stats(f'{base} at "Not recorded"?') == {"status": "no_matching_rows"}
        assert stats(f'{base} at "Example Oval" in "Example City"?') == {"status": "unsupported"}
    finally:
        world.close()


def test_signed_player_stats_scope_can_combine_all_opponents_venue_and_result(tmp_path):
    from test_cricket_bowling import archive_match

    world = OpsWorld(tmp_path)
    core = world.build()
    archive = tmp_path / "combined-scope.zip"
    cases = (
        ("9101", "Australia", {"winner": "India"}, "Example Oval", "male"),
        ("9102", "England", {"winner": "India"}, "Example Oval", "male"),
        ("9103", "England", {"winner": "England"}, "Example Oval", "male"),
        ("9104", "South Africa", {"result": "draw"}, "Example Oval", "male"),
        ("9105", "England", {"winner": "India"}, "Other Oval", "male"),
        ("9106", "England", {"winner": "India"}, "Example Oval", "female"),
    )
    try:
        with ZipFile(archive, "w") as packed:
            for index, (code, opponent, outcome, venue, gender) in enumerate(cases, 1):
                doc = archive_match()
                info = doc["info"]
                info.update(dates=[f"2024-01-{index:02}"], teams=["India", opponent], outcome=outcome, venue=venue, gender=gender)
                info["players"][opponent] = info["players"].pop("Australia")
                doc["innings"][0]["team"] = opponent
                packed.writestr(f"{code}.json", json.dumps(doc))
        signed = _api(world, core)
        assert signed("POST", ROUTE, {"path": str(archive)})["matches"] == len(cases)

        def stats(question):
            return signed("POST", "/v1/interests/test-stats", {"question": question})

        base = 'How many wickets did "A Bowler" take for India against any opponent in men\'s Tests between 2020 and 2024'
        all_men = stats(base)
        assert (all_men["wickets"], all_men["matches"], all_men["opponent"]) == (5, 5, "any opponent")
        wins = stats(base + ' at "Example Oval" in wins only?')
        assert (wins["wickets"], wins["matches"], wins["match_ids"], wins["outcome_filter"]) == (2, 2, ["9102", "9101"], "wins")
        losses = stats(base + " in losses only?")
        assert losses["match_ids"] == ["9103"] and losses["outcome_filter"] == "losses"
        assert stats(base + " in draws only?")["match_ids"] == ["9104"]
        assert stats(base + " in ties only?") == {"status": "no_matching_rows"}
        lead = stats("Top 1 wicket takers for India against any opponent in men's Tests between 2020 and 2024 in wins only?")
        assert lead["rows"][0]["total"] == 3 and lead["outcome_filter"] == "wins"
        comparison = 'Compare wickets for "A Bowler" and "B Bowler" for India against any opponent in men\'s Tests between 2020 and 2024 in wins only?'
        match = stats(comparison)
        from atlas_core.contracts import validate

        validate("CricketStatsResponse", match, "1.1")
        assert match["comparison"] is True and match["players"] == 2 and match["outcome_filter"] == "wins"
        assert [(row["player"], row["total"], row["appearances"]) for row in match["rows"]] == [("A Bowler", 3, 3), ("B Bowler", 0, 3)]
        assert all(row["match_ids"] == ["9105", "9102", "9101"] for row in match["rows"])
        assert stats(comparison.replace("B Bowler", "C Bowler")) == {"status": "no_matching_rows"}
        assert stats(comparison.replace("B Bowler", "A Bowler")) == {"status": "unsupported"}
    finally:
        world.close()


def test_archive_cannot_replace_the_previous_snapshot_if_owner_revoked_after_conversion(tmp_path, monkeypatch):
    from atlas_core import cricket_import

    archive = tmp_path / "test.zip"
    payload = {"info": {"match_type": "Test", "dates": ["2021-01-19"], "gender": "male", "teams": ["India", "Australia"], "outcome": {"winner": "India"}}}
    with ZipFile(archive, "w") as output:
        output.writestr("43.json", json.dumps(payload))
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        signed = _api(world, core)
        signed("POST", ROUTE, {"path": str(archive)})
        target = core.config.data_dir / "cricket-results.json"
        previous = target.read_bytes()
        original = cricket_import._snapshot

        def revoke_after_conversion(source):
            result = original(source)
            world.clients.revoke("client-mac-0001")
            return result

        with ZipFile(archive, "w") as output:
            output.writestr("44.json", json.dumps(payload))
        monkeypatch.setattr(cricket_import, "_snapshot", revoke_after_conversion)
        assert signed("POST", ROUTE, {"path": str(archive)}, status=403)["code"] == "forbidden"
        assert target.read_bytes() == previous
    finally:
        world.close()
