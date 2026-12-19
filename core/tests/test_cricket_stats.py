"""Exact corpus-only Test statistics over an owner-selected local export."""

import json
from datetime import UTC, datetime

from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.contracts import validate
from atlas_core.identity import sign_request

PATH = "/v1/interests/test-stats"
QUESTION = "How many men’s Tests did India win against Australia between 2020 and 2024?"
OUTCOMES = [
    {"match": "1", "date": "2021-01-19", "gender": "male", "teams": ["India", "Australia"], "result": "India"},
    {"match": "2", "date": "2023-06-11", "gender": "male", "teams": ["Australia", "India"], "result": "Australia"},
    {"match": "3", "date": "2023-03-13", "gender": "male", "teams": ["Australia", "India"], "result": "draw"},
    {"match": "4", "date": "2023-12-24", "gender": "female", "teams": ["Australia", "India"], "result": "India"},
]


def send(w, core, question, owner=True):
    data = json.dumps({"question": question}).encode()
    client, key = ("client-mac-0001", w.key) if owner else ("phone-device-0001", w.device_key)
    headers = sign_request(key, client, "POST", PATH, data, w.clock(), version="1.1")
    reply = core.api.handle(Request("POST", PATH, headers, data))
    return reply.status, json.loads(reply.body)


def test_counts_signed_owner_only_separates_gender_and_year_and_refuses_duplicate_snapshot(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    core = w.build()
    try:
        assert send(w, core, QUESTION) == (200, {"status": "snapshot_unavailable"})
        snapshot = core.config.data_dir / "cricket-results.json"
        snapshot.write_text(json.dumps({"version": 1, "matches": OUTCOMES}))
        status, result = send(w, core, QUESTION)
        assert status == 200 and result["status"] == "snapshot_only"
        validate("CricketStatsResponse", result, "1.1")
        assert result["count"] == 1 and result["matches"] == 3
        since = QUESTION.replace("between 2020 and 2024", "since 2023")
        later = send(w, core, since)[1]
        assert later["matches"] == 2 and later["count"] == 0
        assert send(w, core, since.replace("2023", "2027"))[1] == {"status": "unsupported"}
        exact = QUESTION.replace("between 2020 and 2024", "between 2023-03-13 and 2023-03-13")
        hit = send(w, core, exact)[1]
        assert hit["matches"] == 1 and hit["counts"]["drawn"] == 1 and hit["first_date"] == "2023-03-13"
        assert send(w, core, exact.replace("2023-03-13", "2023-02-29"))[1] == {"status": "unsupported"}
        assert send(w, core, exact.replace("2023-03-13", "2023-03-14"))[1] == {"status": "no_matching_rows"}
        assert result["counts"] == {"won": 1, "lost": 1, "drawn": 1, "tied": 0, "no_result": 0}
        assert send(w, core, QUESTION.replace("men’s", "women’s"))[1]["matches"] == 1
        assert send(w, core, QUESTION.replace("2020 and 2024", "2024 and 2024"))[1] == {"status": "no_matching_rows"}
        assert send(w, core, QUESTION.replace("win", "score"))[1] == {"status": "unsupported"}
        assert send(w, core, QUESTION, owner=False)[0] == 403
        duplicate_field = json.dumps({"version": 1, "matches": OUTCOMES}).replace('"result": "India"', '"result": "Australia", "result": "India"', 1)
        snapshot.write_text(duplicate_field)
        assert send(w, core, QUESTION)[1] == {"status": "snapshot_unavailable"}
        snapshot.write_text(json.dumps({"version": 1, "matches": OUTCOMES + OUTCOMES}))
        assert send(w, core, QUESTION)[1] == {"status": "snapshot_unavailable"}
    finally:
        w.close()


def test_converter_preserves_official_match_outcomes_and_will_not_overwrite(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    from zipfile import ZipFile

    archive = tmp_path / "cricket.zip"
    output = tmp_path / "cricket-results.json"
    script = Path(__file__).resolve().parents[2] / "scripts" / "import_cricket_results.py"
    match = {
        "info": {
            "match_type": "Test",
            "dates": ["2021-01-15", "2021-01-19"],
            "gender": "male",
            "teams": ["India", "Australia"],
            "outcome": {"winner": "India", "by": {"wickets": 3}},
            "city": "Synthetic City",
            "event": {"name": "Synthetic Trophy", "match_number": 2},
            "venue": "Synthetic Oval",
        },
    }
    with ZipFile(archive, "w") as data:
        data.writestr("1.json", json.dumps(match))
        data.writestr("2.json", json.dumps({"info": {"match_type": "ODI"}}))
        data.writestr("../3.json", "not read or extracted")
    command = [sys.executable, str(script), str(archive), str(output)]
    assert subprocess.run(command, capture_output=True, check=False).returncode == 0
    assert json.loads(output.read_text()) == {
        "version": 1,
        "matches": [{**OUTCOMES[0], "city": "Synthetic City", "venue": "Synthetic Oval", "series": "Synthetic Trophy"}],
    }
    assert subprocess.run(command, capture_output=True, check=False).returncode == 2
    assert not (tmp_path.parent / "3.json").exists()


def test_listing_latest_tests_is_bounded_cited_by_id_and_excludes_future_and_wrong_gender(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    core = w.build()
    try:
        extra = {"match": "5", "date": "2026-12-30", "gender": "male", "teams": ["India", "Australia"], "result": "India"}
        (core.config.data_dir / "cricket-results.json").write_text(json.dumps({"version": 1, "matches": [*OUTCOMES, extra]}))
        question = "List the last 2 men’s Tests India played against Australia between 2020 and 2026?"
        status, result = send(w, core, question)
        assert status == 200 and result == {
            "status": "snapshot_list",
            "matches": 3,
            "limit": 2,
            "rows": [
                {"match": "2", "date": "2023-06-11", "outcome": "lost"},
                {"match": "3", "date": "2023-03-13", "outcome": "drawn"},
            ],
        }
        validate("CricketStatsResponse", result, "1.1")
        assert send(w, core, question.replace("men’s", "women’s"))[1]["rows"][0]["match"] == "4"
        assert send(w, core, question.replace("last 2", "last 26"))[1] == {"status": "unsupported"}
        assert send(w, core, question, owner=False)[0] == 403
    finally:
        w.close()


def test_location_filters_are_exact_and_do_not_guess_missing_city_or_ground(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    core = w.build()
    try:
        snapshot = core.config.data_dir / "cricket-results.json"
        records = [
            {**OUTCOMES[0], "venue": "Synthetic Oval", "city": "Athénée"},
            {**OUTCOMES[1], "venue": "Synthetic Oval North", "city": "Athénée"},
            {**OUTCOMES[2], "venue": "Synthetic Oval"},
            {**OUTCOMES[3], "venue": "Synthetic Oval", "city": "Athénée"},
        ]
        snapshot.write_text(json.dumps({"version": 1, "matches": records}))
        base = QUESTION.removesuffix("?")
        assert send(w, core, base + ' at "synthetic  oval"?')[1]["matches"] == 2
        assert send(w, core, base + " in “ATHÉNÉE”?")[1]["matches"] == 2
        assert send(w, core, base + ' in "Oval"?') == (200, {"status": "no_matching_rows"})
        query = 'List men’s Tests India played against Australia between 2020 and 2024 at "Synthetic Oval"?'
        status, result = send(w, core, query)
        assert status == 200 and result["matches"] == 2
        assert result["rows"] == [
            {"match": "3", "outcome": "drawn", "date": "2023-03-13", "venue": "Synthetic Oval"},
            {"match": "1", "outcome": "won", "date": "2021-01-19", "venue": "Synthetic Oval", "city": "Athénée"},
        ]
        validate("CricketStatsResponse", result, "1.1")
        records[0]["venue"] = "Broken\nlocation"
        snapshot.write_text(json.dumps({"version": 1, "matches": records}))
        assert send(w, core, query) == (200, {"status": "snapshot_unavailable"})
    finally:
        w.close()


def test_latest_recorded_win_excludes_newer_losses_draws_wrong_gender_and_future_rows(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    core = w.build()
    try:
        extra = {**OUTCOMES[0], "match": "5", "date": "2026-12-30", "venue": "Synthetic Ground"}
        rows = [{**OUTCOMES[0], "venue": "Synthetic Ground"}, *OUTCOMES[1:], extra]
        (core.config.data_dir / "cricket-results.json").write_text(json.dumps({"version": 1, "matches": rows}))
        query = "When did IND last beat AUS in a men’s Test"
        status, result = send(w, core, query + "?")
        assert status == 200 and result == {
            "status": "snapshot_list",
            "matches": 1,
            "limit": 1,
            "rows": [{"match": "1", "date": "2021-01-19", "outcome": "won", "venue": "Synthetic Ground"}],
        }
        validate("CricketStatsResponse", result, "1.1")
        assert send(w, core, query + ' at "Synthetic Ground"?')[1] == result
        assert send(w, core, query + " between 2022 and 2024?")[1] == {"status": "no_matching_rows"}
        assert send(w, core, query.replace("men’s", "women’s") + "?")[1]["rows"][0]["match"] == "4"
        assert send(w, core, query.replace("IND last beat AUS", "AUS last beat IND") + "?")[1]["rows"][0]["match"] == "2"
        assert send(w, core, query + "?", owner=False)[0] == 403
    finally:
        w.close()


def test_outcome_filtered_lists_match_the_team_perspective_before_the_limit(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    core = w.build()
    try:
        extra = [
            {**OUTCOMES[0], "match": "5", "date": "2023-08-08", "result": "tie"},
            {**OUTCOMES[0], "match": "6", "date": "2023-08-09", "result": "no result"},
        ]
        (core.config.data_dir / "cricket-results.json").write_text(json.dumps({"version": 1, "matches": OUTCOMES + extra}))
        query = "List the last 1 men's Test {} for India against Australia between 2020 and 2024?"
        for name, match, outcome in (
            ("wins", "1", "won"),
            ("losses", "2", "lost"),
            ("draws", "3", "drawn"),
            ("ties", "5", "tied"),
            ("no-results", "6", "no_result"),
        ):
            status, result = send(w, core, query.format(name))
            assert status == 200 and result["matches"] == 1 and result["limit"] == 1
            assert len(result["rows"]) == 1 and result["rows"][0]["match"] == match and result["rows"][0]["outcome"] == outcome
            validate("CricketStatsResponse", result, "1.1")
        assert send(w, core, query.format("wins").replace("last 1", "last 26"))[1] == {"status": "unsupported"}
        assert send(w, core, query.format("ties").replace("2020 and 2024", "2020 and 2021"))[1] == {"status": "no_matching_rows"}
    finally:
        w.close()


def test_exact_series_restricts_results_without_changing_legacy_queries(tmp_path):
    from datetime import date

    from atlas_core.cricket_stats import query_stats

    records = [
        {**OUTCOMES[0], "series": "Synthetic Trophy"},
        {**OUTCOMES[1], "series": "Synthetic Trophy A"},
        OUTCOMES[2],
    ]
    snapshot = tmp_path / "results.json"
    snapshot.write_text(json.dumps({"version": 1, "matches": records}))
    base = "How many men's Tests did India play against Australia between 2020 and 2024"
    assert query_stats(snapshot, base + "?", date(2026, 12, 16))["count"] == 3
    assert query_stats(snapshot, base + ' in the series "synthetic trophy"?', date(2026, 12, 16))["count"] == 1
    assert query_stats(snapshot, base + ' in the series "Trophy"?', date(2026, 12, 16)) == {"status": "no_matching_rows"}


def test_last_losses_draws_and_ties_are_distinct(tmp_path):
    from datetime import date

    from atlas_core.cricket_stats import query_stats

    snapshot = tmp_path / "results.json"
    snapshot.write_text(json.dumps({"version": 1, "matches": [*OUTCOMES, {**OUTCOMES[2], "match": "5", "result": "tie"}]}))
    for verb, expected in (("lose to", "lost"), ("draw with", "drawn"), ("tie with", "tied")):
        result = query_stats(snapshot, f"When did India last {verb} Australia in a men's Test?", date(2026, 12, 16))
        assert result["status"] == "snapshot_list"
        assert [row["outcome"] for row in result["rows"]] == [expected]


def test_named_series_summary_reports_observed_wins_with_exact_record_references(tmp_path):
    w = OpsWorld(tmp_path)
    w.clock.now = datetime(2026, 12, 14, tzinfo=UTC)
    core = w.build()
    try:
        rows = [
            {**OUTCOMES[0], "series": "Synthetic Trophy"},
            {**OUTCOMES[0], "match": "5", "date": "2020-12-10", "series": "Synthetic Trophy", "result": "Australia"},
            {**OUTCOMES[0], "match": "6", "date": "2020-12-21", "series": "Synthetic Trophy", "result": "draw"},
            {**OUTCOMES[0], "match": "7", "date": "2020-12-23", "series": "Synthetic Trophy Extra"},
            {**OUTCOMES[1], "series": "Synthetic Trophy"},
            {**OUTCOMES[3], "series": "Synthetic Trophy", "date": "2021-01-19"},
        ]
        (core.config.data_dir / "cricket-results.json").write_text(json.dumps({"version": 1, "matches": rows}))
        question = "Summarise the men’s Test series “SYNTHETIC TROPHY” between IND and AUS from 2020 to 2021?"
        status, result = send(w, core, question)
        assert status == 200 and result["status"] == "snapshot_only"
        assert result["count"] == result["matches"] == 3
        assert result["counts"] == {"won": 1, "lost": 1, "drawn": 1, "tied": 0, "no_result": 0}
        assert result["series"] == {"label": "Synthetic Trophy", "team": "india", "opponent": "australia", "match_ids": ["1", "6", "5"]}
        assert result["first_date"] == "2020-12-10" and result["last_date"] == "2021-01-19"
        validate("CricketStatsResponse", result, "1.1")
        assert send(w, core, question.replace("IND and AUS", "AUS and IND"))[1]["series"]["team"] == "australia"
        assert send(w, core, question.replace("2020 to 2021", "2020 to 2023"))[1] == {"status": "unsupported"}
        assert send(w, core, question.replace("SYNTHETIC TROPHY", "TROPHY"))[1] == {"status": "no_matching_rows"}
        assert send(w, core, question, owner=False)[0] == 403
    finally:
        w.close()


def test_natural_team_record_applies_exact_dates_team_perspective_and_no_future_results(tmp_path):
    from datetime import date

    from atlas_core.cricket_stats import query_stats

    snapshot = tmp_path / "results.json"
    today = date(2026, 12, 18)
    fixtures = [
        {"match": "2", "date": "2020-12-19", "gender": "male", "teams": ["India", "Australia"], "result": "India", "venue": "Synthetic Oval"},
        {"match": "3", "date": "2023-02-01", "gender": "male", "teams": ["Australia", "India"], "result": "Australia", "venue": "Synthetic Oval"},
        {"match": "4", "date": "2023-03-19", "gender": "male", "teams": ["India", "Australia"], "result": "draw", "venue": "Other Oval"},
        {"match": "5", "date": "2023-03-20", "gender": "female", "teams": ["India", "Australia"], "result": "India", "venue": "Synthetic Oval"},
        {"match": "6", "date": "2026-12-19", "gender": "male", "teams": ["India", "Australia"], "result": "India", "venue": "Synthetic Oval"},
        {"match": "7", "date": "2024-12-01", "gender": "male", "teams": ["India", "England"], "result": "England"},
    ]
    snapshot.write_text(json.dumps({"version": 1, "matches": fixtures}))
    result = query_stats(snapshot, "What was India’s men’s Test record against Australia since 2020?", today)
    assert result["count"] == result["matches"] == 3
    assert result["counts"] == {"won": 1, "lost": 1, "drawn": 1, "tied": 0, "no_result": 0}
    assert result["last_date"] == "2023-03-19"
    all_opponents = query_stats(snapshot, "What's India's men's Test record against any opponent since 2020?", today)
    assert all_opponents["matches"] == 4 and all_opponents["counts"]["lost"] == 2
    dated = query_stats(snapshot, 'Show Australia’s men’s Test record versus India between 2021-01-01 and 2024-01-01 at "Synthetic Oval"?', today)
    assert dated["matches"] == 1 and dated["counts"]["won"] == 1 and dated["counts"]["lost"] == 0
    women = query_stats(snapshot, "Show India’s women’s Test record against Australia between 2020 and 2024?", today)
    assert women["matches"] == 1 and women["counts"]["won"] == 1
    assert query_stats(snapshot, "Show India's men's Test record against India since 2020?", today) == {"status": "unsupported"}
