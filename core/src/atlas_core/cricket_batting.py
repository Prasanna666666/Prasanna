"""Deterministic runs credited to named batters in local Cricsheet deliveries, never team extras."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

PLAYER_ID = re.compile(r"[0-9a-f]{8}")
MAX_PLAYERS = 40
MAX_NAME = 80
MAX_RUNS_PER_MATCH = 6000
MAX_CITED_MATCHES = 25
MAX_DISMISSALS_PER_MATCH = 2
DISMISSALS = frozenset(
    {
        "bowled",
        "caught",
        "caught and bowled",
        "lbw",
        "stumped",
        "run out",
        "hit wicket",
        "obstructing the field",
        "hit the ball twice",
        "handled the ball",
        "timed out",
    }
)


def normalize_name(value: Any) -> str:
    if not isinstance(value, str) or not value.isprintable() or not 1 <= len(value) <= MAX_NAME or not value.strip():
        raise ValueError("invalid player label")
    return " ".join(unicodedata.normalize("NFC", value).casefold().replace("’", "'").split())


def _player(identity: Any, label: Any, team: Any, runs: Any) -> dict[str, Any]:
    normalize_name(label)
    if not isinstance(identity, str) or not PLAYER_ID.fullmatch(identity):
        raise ValueError("invalid player ID")
    if not isinstance(team, str) or type(runs) is not int or not 0 <= runs <= MAX_RUNS_PER_MATCH:
        raise ValueError("invalid batting runs")
    return {"id": identity, "name": label, "team": team, "runs": runs}


def validate_batting(raw: Any, teams: set[str], team_key: Callable[[str], str]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_PLAYERS:
        raise ValueError("invalid player count")
    rows = []
    for item in raw:
        fields = {"id", "name", "team", "runs"}
        if not isinstance(item, dict) or not item.keys() >= fields or item.keys() - (fields | {"dismissals", "highest_innings"}):
            raise ValueError("invalid batting row")
        row = _player(item["id"], item["name"], item["team"], item["runs"])
        row["team"] = team_key(row["team"])
        if row["team"] not in teams:
            raise ValueError("invalid batting team")
        if "dismissals" in item:
            dismissals = item["dismissals"]
            if type(dismissals) is not int or not 0 <= dismissals <= MAX_DISMISSALS_PER_MATCH:
                raise ValueError("invalid dismissals")
            row["dismissals"] = dismissals
        if "highest_innings" in item:
            highest = item["highest_innings"]
            if type(highest) is not int or not 0 <= highest <= row["runs"]:
                raise ValueError("invalid innings score")
            row["highest_innings"] = highest
        rows.append(row)
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("duplicate player")
    return rows


def extract_batting(document: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Use nothing from a match with marked missing data or unresolved player identities."""
    try:
        info = document["info"]
        if info.get("missing"):
            return None
        players, people = info["players"], info["registry"]["people"]
        counted: dict[str, dict[str, Any]] = {}
        for inning in document["innings"]:
            innings_totals: dict[str, int] = {}
            team = inning["team"]
            roster = set(players[team])
            for over in inning["overs"]:
                for ball in over["deliveries"]:
                    name, runs = ball["batter"], ball["runs"]["batter"]
                    if name not in roster:
                        return None
                    batter = _player(people[name], name, team, runs)
                    identity = batter["id"]
                    innings_totals[identity] = innings_totals.get(identity, 0) + runs
                    prior = counted.get(identity)
                    if prior is not None:
                        if prior["team"] != team or prior["runs"] + runs > MAX_RUNS_PER_MATCH:
                            return None
                        prior["runs"] += runs
                    else:
                        counted[identity] = batter
            for identity, score in innings_totals.items():
                player = counted[identity]
                player["highest_innings"] = max(score, player.get("highest_innings", 0))
        if not 1 <= len(counted) <= MAX_PLAYERS:
            return None
        return _verified_rows(counted, _dismissals(document, players, people))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _verified_rows(counted: dict[str, dict[str, Any]], dismissals: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    if dismissals is not None:
        for identity, player in dismissals.items():
            target = counted.setdefault(identity, {**player, "runs": 0})
            if target["team"] != player["team"]:
                return None
        if len(counted) > MAX_PLAYERS:
            return None
        for identity, player in counted.items():
            player["dismissals"] = dismissals.get(identity, {}).get("dismissals", 0)
    return [counted[key] for key in sorted(counted)]


def _dismissals(document: dict[str, Any], players: dict[str, Any], people: dict[str, Any]) -> dict[str, Any] | None:
    """Recorded batting dismissals, including run-out of a non-striker but not retirement hurt."""
    found: dict[str, Any] = {}
    try:
        for inning in document["innings"]:
            team = inning["team"]
            seen = set()
            for over in inning["overs"]:
                for delivery in over["deliveries"]:
                    for wicket in delivery.get("wickets", ()):
                        kind, label = wicket["kind"], wicket["player_out"]
                        if kind == "retired hurt":
                            continue
                        if kind not in DISMISSALS or label not in players[team]:
                            return None
                        player = _player(people[label], label, team, 0)
                        identity = player["id"]
                        if identity in seen:
                            return None
                        seen.add(identity)
                        previous = found.setdefault(identity, {**player, "dismissals": 0})
                        previous["dismissals"] += 1
                        if previous["team"] != team or previous["dismissals"] > MAX_DISMISSALS_PER_MATCH:
                            return None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return found


def _average(rows: list[tuple[dict[str, Any], dict[str, Any]]], matches: list[dict[str, Any]]) -> dict[str, Any]:
    if any(not match.get("batting") or any("dismissals" not in p for p in match["batting"]) for match in matches):
        return {}
    dismissals = sum(player["dismissals"] for _, player in rows)
    runs = sum(player["runs"] for _, player in rows)
    average = (Decimal(runs) / dismissals).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if dismissals else None
    return {"dismissals": dismissals, "average": str(average) if average is not None else None}


def _highest_innings(rows: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
    if any("highest_innings" not in player for _, player in rows):
        return {}
    highest = max(player["highest_innings"] for _, player in rows)
    refs = [row["match"] for row, player in rows if player["highest_innings"] == highest]
    return {"highest_innings": highest, "highest_matches": len(refs), "highest_match_ids": refs[:MAX_CITED_MATCHES]}


def batting_summary(matches: list[dict[str, Any]], name: str, team: str, other: str, *, average: bool = False, highest: bool = False) -> dict[str, Any]:
    covered = [row for row in matches if "batting" in row]
    if not covered:
        return {"status": "no_batting_data"}
    ids = {player["id"] for row in covered for player in row["batting"] if player["team"] == team and normalize_name(player["name"]) == name}
    if not ids:
        return {"status": "no_matching_rows"}
    if len(ids) != 1:
        return {"status": "ambiguous_player"}
    identity = next(iter(ids))
    rows = [(row, player) for row in covered for player in row["batting"] if player["id"] == identity and player["team"] == team]
    rows.sort(key=lambda result: (result[0]["date"], int(result[0]["match"])), reverse=True)
    calculation = _average(rows, matches) if average else (_highest_innings(rows) if highest else {})
    if not calculation and (average or highest):
        return {"status": "no_batting_average" if average else "no_batting_highest"}
    return {
        "status": "snapshot_batting",
        **calculation,
        "player": rows[0][1]["name"],
        "player_id": identity,
        "team": team,
        "opponent": other,
        "matches": len(matches),
        "batting_matches": len(covered),
        "appearances": len(rows),
        "runs": sum(player["runs"] for _, player in rows),
        "first_date": rows[-1][0]["date"].isoformat(),
        "last_date": rows[0][0]["date"].isoformat(),
        "match_ids": [row["match"] for row, _ in rows[:MAX_CITED_MATCHES]],
        **({"match_ids_left_out": len(rows) - MAX_CITED_MATCHES} if len(rows) > MAX_CITED_MATCHES else {}),  # the list is capped; the count is stated
    }
