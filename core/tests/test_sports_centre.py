"""Known filters, provider citations, available statistics and no invented live states."""

from datetime import UTC, datetime, timedelta

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.connectors import MemorySecrets
from atlas_core.sports_centre import parse_query, sports_report

NOW = datetime(2026, 12, 17, 18, tzinfo=UTC)
ROUTE = "/v1/interests/sports-centre"
BASE = {"competition": "Test Championship", "season": "2026-27"}
MATCH = BASE | {
    "id": "m-1",
    "kind": "match",
    "home": "India",
    "away": "Australia",
    "state": "live",
    "starts_at": (NOW - timedelta(hours=2)).isoformat(),
    "observed_at": (NOW - timedelta(minutes=3)).isoformat(),
    "home_score": 301,
    "away_score": 250,
    "score_context": "First innings runs",
}
RANK = BASE | {"id": "r-1", "kind": "standing", "team": "India", "rank": 1, "played": 10, "points": 85}
STAT = BASE | {"id": "s-1", "kind": "stat", "subject": "Ravi Example", "subject_kind": "player", "metric": "runs", "value": 500}
FEED = {
    "publisher": "Fixture Federation",
    "source_url": "https://fixture.invalid/results",
    "coverage": "partial",
    "updated_at": (NOW - timedelta(minutes=2)).isoformat(),
    "records": [MATCH, RANK, STAT],
}


def report(question, data=FEED, now=NOW):
    intent = parse_query(question)
    assert intent is not None, question
    return sports_report(data, intent, now)


def test_connected_views_filter_exact_fields_and_never_raise_a_stale_live_claim():
    live = report("Live scores for Test Championship season 2026-27 team India?")
    [score] = live["rows"]
    assert (score["home_score"], score["away_score"], score["state"]) == (301, 250, "live")
    assert score["score_context"] == "First innings runs"
    assert live["source"]["publisher"] == "Fixture Federation" and live["coverage"] == "partial"
    [stale] = report("Live scores for Test Championship", now=NOW + timedelta(minutes=7))["rows"]
    assert stale["state"] == "last_reported_live"
    current_batch = FEED | {"updated_at": NOW.isoformat(), "records": [MATCH | {"observed_at": (NOW - timedelta(minutes=50)).isoformat()}]}
    [old_match] = report("Live scores for Test Championship", current_batch)["rows"]
    assert old_match["state"] == "last_reported_live"

    assert report("standings for Test Championship team Australia")["rows"] == []
    [table] = report("standings for Test Championship season 2026-27 team India")["rows"]
    assert table["points"] == 85 and table["played"] == 10
    [runs] = report("player stats for Test Championship season 2026-27 player Ravi Example")["rows"]
    assert runs["metric"] == "runs" and runs["value"] == 500
    assert report("player stats for Test Championship player Ravi")["rows"] == []
    assert parse_query("player stats for Test Championship") is None


def test_season_ambiguity_conflicting_rows_and_uncited_data_are_not_guessed():
    last = RANK | {"id": "old-1", "season": "2024-25"}
    assert report("standings for Test Championship", FEED | {"records": [RANK, last]}) == {"status": "choose_season"}
    assert report("standings for Test Championship", FEED | {"records": [RANK, RANK | {"points": 15}]}) == {"status": "unavailable"}
    assert report("standings for Test Championship", FEED | {"source_url": "https://fixture.invalid?token=hidden"}) == {"status": "unavailable"}
    scheduled = MATCH | {"state": "scheduled", "home_score": None, "away_score": None, "score_context": None}
    [match] = report("fixtures for Test Championship", FEED | {"records": [scheduled]})["rows"]
    assert match["state"] == "past_start_unconfirmed" and match["home_score"] is None


def test_sports_connector_is_owner_only_read_only_and_question_never_reaches_provider(tmp_path, monkeypatch):
    class Service:
        def __init__(self):
            self.scopes = []
            self.after = None

        def check(self, credentials):
            return "ok"

        def read(self, scope, credentials):
            self.scopes.append(scope)
            if self.after:
                self.after()
            return FEED

        def act(self, *_):
            raise AssertionError("there is no sports action")

    service = Service()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"sports_feed": service})
    world.clock.now = NOW
    try:
        core = world.build()
        call = _api(world, core)
        cmd = {"question": "standings for Test Championship team India"}
        assert call("POST", ROUTE, cmd, status=401, signed=False)["code"] == "unauthenticated"
        assert call("POST", ROUTE, cmd)["status"] == "not_connected"
        link = {"fields": {"address": "https://example.invalid", "token": "synthetic"}}
        call("POST", "/v1/connectors/sports_feed/connect", link)
        assert call("POST", ROUTE, {"question": "random unknown thing"}) == {"status": "unsupported_question"}
        assert not service.scopes
        [out] = call("POST", ROUTE, cmd)["rows"]
        assert out["rank"] == 1 and service.scopes == ["sport_snapshot"]
        service.after = lambda: call("POST", "/v1/connectors/sports_feed/disconnect", {})
        assert call("POST", ROUTE, cmd) == {"status": "not_connected"}

        service.after = None
        call("POST", "/v1/connectors/sports_feed/connect", link)
        encode = core.api._reply

        def replace_link_during_encoding(status, value, name, version="1.0"):
            reply = encode(status, value, name, version)
            if name == "SportsCentreResult" and value.get("rows"):
                call("POST", "/v1/connectors/sports_feed/disconnect", {})
                call("POST", "/v1/connectors/sports_feed/connect", link)
            return reply

        monkeypatch.setattr(core.api, "_reply", replace_link_during_encoding)
        assert call("POST", ROUTE, cmd) == {"status": "not_connected"}
        assert service.scopes == ["sport_snapshot"] * 3
    finally:
        world.close()


def test_comparison_counts_reported_outcomes_not_score_arithmetic_and_preserves_unknowns():
    final = MATCH | {"state": "final"}
    games = [
        final | {"id": "home", "outcome": "home_win", "home_score": 101, "away_score": 490},
        final | {"id": "away", "outcome": "away_win"},
        final | {"id": "draw", "outcome": "draw"},
        final | {"id": "missing"},
        final | {"id": "other", "home": "South Africa", "outcome": "away_win"},
        final | {"id": "wrong-season", "season": "2025-26", "outcome": "away_win"},
    ]
    reply = report("compare India and Australia in Test Championship season 2026-27", FEED | {"records": games})
    assert reply["comparison"] == {
        "first_team": "India",
        "second_team": "Australia",
        "recorded_matches": 4,
        "first_wins": 1,
        "second_wins": 1,
        "draws": 1,
        "ties": 0,
        "no_result": 0,
        "outcome_unknown": 1,
    }
    assert reply["coverage"] == "partial" and len(reply["rows"]) == 4


def test_selected_offline_snapshot_is_used_without_connector_and_never_reported_live(tmp_path):
    import base64
    import hashlib
    import json

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    class NoReads:
        def check(self, credentials):
            return "ok"

        def read(self, *args):
            raise AssertionError("Offline queries must not reach a provider")

    snapshot = json.dumps(FEED).encode()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"sports_feed": NoReads()})
    world.clock.now = NOW
    try:
        core = world.build()
        call = _api(world, core)
        query = {"question": "Live scores for Test Championship season 2026-27 team India", "local_snapshot": base64.b64encode(snapshot).decode()}
        reply = call("POST", ROUTE, query)
        [shown] = reply["rows"]
        assert shown["home_score"] == 301 and shown["state"] == "last_reported_live"
        assert reply["source"]["snapshot_sha256"] == hashlib.sha256(snapshot).hexdigest()
        call("POST", "/v1/connectors/sports_feed/connect", {"fields": {"address": "https://example.invalid", "token": "synthetic"}})
        assert call("POST", ROUTE, query) == reply
        assert call("POST", ROUTE, query | {"local_snapshot": "AAAA"}) == {"status": "unavailable"}
        ambiguous = snapshot.replace(b'"coverage": "partial"', b'"coverage": "complete", "coverage": "partial"')
        assert call("POST", ROUTE, query | {"local_snapshot": base64.b64encode(ambiguous).decode()}) == {"status": "unavailable"}
        payload = json.dumps(query).encode()
        headers = sign_request(world.device_key, "phone-device-0001", "POST", ROUTE, payload, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", ROUTE, headers, payload)).status == 403
        historical = FEED | {"updated_at": "2022-01-01T00:00:00Z", "records": [RANK | {"season": "2021-22"}]}
        recovered = call(
            "POST",
            ROUTE,
            {
                "question": "standings for Test Championship season 2021-22",
                "local_snapshot": base64.b64encode(json.dumps(historical).encode()).decode(),
            },
        )
        assert recovered["rows"][0]["season"] == "2021-22" and recovered["source"]["updated_at"].startswith("2022-01-01")
    finally:
        world.close()


def test_natural_exact_metric_query_does_not_mix_player_team_seasons_or_conflicting_figures():
    data = FEED | {
        "records": [
            STAT,
            STAT | {"id": "duplicated-figure"},
            STAT | {"id": "other-season", "season": "2025-26", "value": 700},
            STAT | {"id": "team-same-name", "subject_kind": "team", "value": 1500},
            STAT | {"id": "other-metric", "metric": "wickets", "value": 13},
        ]
    }
    question = "How many runs did player Ravi Example score in Test Championship season 2026-27?"
    [out] = report(question, data)["rows"]
    assert out["metric"] == "runs" and out["value"] == 500 and out["subject_kind"] == "player"
    assert report(question.replace(" season 2026-27", ""), data) == {"status": "choose_season"}
    assert report(question, data | {"records": [*data["records"], STAT | {"id": "changed-total", "value": 499}]}) == {"status": "unavailable"}
