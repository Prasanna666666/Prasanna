"""Deterministic, bounded Test leaderboards over local delivery coverage."""

from __future__ import annotations

from typing import Any

from .cricket_batting import MAX_CITED_MATCHES


def leaders(matches: list[dict[str, Any]], team: str, opponent: str, metric: str, limit: int, *, selected: frozenset[str] | None = None) -> dict[str, Any]:
    field = "batting" if metric == "runs" else "bowling"
    covered = [match for match in matches if field in match]
    if not covered:
        return {"status": "no_batting_data" if metric == "runs" else "no_bowling_data"}
    result: dict[str, dict[str, Any]] = {}
    ordered = sorted(covered, key=lambda match: (match["date"], int(match["match"])), reverse=True)
    for match in ordered:
        for player in match[field]:
            if player["team"] != team or (selected is not None and player["id"] not in selected):
                continue
            ident = player["id"]
            row = result.setdefault(ident, {"player_id": ident, "player": player["name"], "total": 0, "appearances": 0, "match_ids": []})
            row["total"] += player[metric]
            row["appearances"] += 1
            if len(row["match_ids"]) < MAX_CITED_MATCHES:  # the full contribution count is still reported
                row["match_ids"].append(match["match"])
    if not result:
        return {"status": "no_matching_rows"}
    scores = sorted(result.values(), key=lambda row: (-row["total"], row["player"].casefold(), row["player_id"]))
    previous = None
    rank = 0
    for index, row in enumerate(scores):
        if row["total"] != previous:
            rank = index + 1
            previous = row["total"]
        row["rank"] = rank
    shown = scores[:limit]
    return {
        "status": "snapshot_leaders",
        "metric": metric,
        "team": team,
        "opponent": opponent,
        "matches": len(matches),
        "covered": len(covered),
        "players": len(scores),
        "tied_cutoff": len(scores) > limit and scores[limit - 1]["total"] == scores[limit]["total"],
        "first_date": ordered[-1]["date"].isoformat(),
        "last_date": ordered[0]["date"].isoformat(),
        "rows": shown,
    }
