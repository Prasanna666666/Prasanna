"""Credited Test wickets, computed from checked Cricsheet deliveries and player IDs."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .cricket_batting import MAX_CITED_MATCHES, MAX_PLAYERS, PLAYER_ID, normalize_name

CREDITED = frozenset({"bowled", "caught", "caught and bowled", "lbw", "stumped", "hit wicket"})
NOT_CREDITED = frozenset({"run out", "retired hurt", "retired out", "obstructing the field", "hit the ball twice", "handled the ball", "timed out"})
MAX_WICKETS = 20
TEST_TEAMS = 2


def validate_bowling(payload: Any, teams: set[str], team_key: Callable[[str], str]) -> list[dict[str, Any]]:
    if not isinstance(payload, list) or not 1 <= len(payload) <= MAX_PLAYERS:
        raise ValueError("invalid bowling roster")
    result = []
    for row in payload:
        if not isinstance(row, dict) or set(row) != {"id", "name", "team", "wickets"}:
            raise ValueError("invalid bowling row")
        normalize_name(row["name"])
        if not isinstance(row["id"], str) or not PLAYER_ID.fullmatch(row["id"]) or not isinstance(row["team"], str):
            raise ValueError("invalid bowler")
        if team_key(row["team"]) not in teams or type(row["wickets"]) is not int or not 0 <= row["wickets"] <= MAX_WICKETS:
            raise ValueError("invalid bowling tally")
        result.append({**row, "team": team_key(row["team"])})
    if len({row["id"] for row in result}) != len(result):
        raise ValueError("duplicate bowler")
    return result


def _credits(ball: dict[str, Any]) -> int:
    dismissals = ball.get("wickets", [])
    if not isinstance(dismissals, list):
        raise ValueError("invalid dismissal list")
    names: set[str] = set()
    score = 0
    for dismissal in dismissals:
        name, kind = normalize_name(dismissal["player_out"]), dismissal["kind"]
        if name in names or kind not in CREDITED | NOT_CREDITED:
            raise ValueError("invalid or duplicate dismissal")
        names.add(name)
        score += kind in CREDITED
    if score > 1:
        raise ValueError("multiple credited wickets on one delivery")
    return score


def extract_bowling(document: dict[str, Any]) -> list[dict[str, Any]] | None:  # noqa: PLR0911 - missing evidence always fails closed
    """Withhold a match if the bowler, delivery, or dismissal type could not be established."""
    try:
        info = document["info"]
        if info.get("missing"):
            return None
        teams = set(info["teams"])
        if len(teams) != TEST_TEAMS:
            return None
        players, people = info["players"], info["registry"]["people"]
        found: dict[str, dict[str, Any]] = {}
        for inning in document["innings"]:
            batting = inning["team"]
            if batting not in teams:
                return None
            (fielding,) = teams - {batting}
            roster = set(players[fielding])
            for over in inning["overs"]:
                for ball in over["deliveries"]:
                    bowler = ball["bowler"]
                    if bowler not in roster:
                        return None
                    identity = people[bowler]
                    prior = found.setdefault(identity, {"id": identity, "name": bowler, "team": fielding, "wickets": 0})
                    if prior["team"] != fielding:
                        return None
                    prior["wickets"] += _credits(ball)
        return validate_bowling([found[identity] for identity in sorted(found)], teams, lambda team: team)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def bowling_summary(matches: list[dict[str, Any]], player: str, team: str, other: str) -> dict[str, Any]:
    covered = [row for row in matches if "bowling" in row]
    if not covered:
        return {"status": "no_bowling_data"}
    candidates = {row["id"] for match in covered for row in match["bowling"] if row["team"] == team and normalize_name(row["name"]) == player}
    if len(candidates) > 1:
        return {"status": "ambiguous_player"}
    if not candidates:
        return {"status": "no_matching_rows"}
    identity = next(iter(candidates))
    contributions = [(match, row) for match in covered for row in match["bowling"] if row["id"] == identity and row["team"] == team]
    contributions.sort(key=lambda pair: (pair[0]["date"], int(pair[0]["match"])), reverse=True)
    return {
        "status": "snapshot_bowling",
        "player": contributions[0][1]["name"],
        "player_id": identity,
        "team": team,
        "opponent": other,
        "matches": len(matches),
        "bowling_matches": len(covered),
        "appearances": len(contributions),
        "wickets": sum(row["wickets"] for _, row in contributions),
        "first_date": contributions[-1][0]["date"].isoformat(),
        "last_date": contributions[0][0]["date"].isoformat(),
        "match_ids": [match["match"] for match, _ in contributions[:MAX_CITED_MATCHES]],
        **({"match_ids_left_out": len(contributions) - MAX_CITED_MATCHES} if len(contributions) > MAX_CITED_MATCHES else {}),
    }
