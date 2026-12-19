"""Exact Test head-to-head counts from an owner-selected Cricsheet results snapshot.

No fetches, no live-result claims, no score extrapolation. Snapshot schema and importer are documented in TEST_CRICKET_STATS.md.
"""

from __future__ import annotations

import json
import os
import re
import stat
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from .cricket_batting import batting_summary, normalize_name, validate_batting
from .cricket_bowling import bowling_summary, validate_bowling
from .cricket_leaders import leaders

MAX_SNAPSHOT_BYTES = 12_000_000
MAX_MATCHES = 6_000
TEAM_COUNT = 2
FIRST_TEST_YEAR = 1877
TEAM = re.compile(r"[A-Za-z][A-Za-z .'-]{0,47}")
QUESTION = re.compile(
    r"how many (?P<gender>men's|women's) tests did (?P<team>[A-Za-z .'-]{1,48}?) "
    r"(?P<verb>win|lose|draw|play) against (?P<other>[A-Za-z .'-]{1,48}?) "
    r"between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})\??",
    re.IGNORECASE,
)
RECORD_QUESTION = re.compile(
    r"(?:what was|what is|what's|show|summari[sz]e) (?:the )?(?P<team>[A-Za-z .'-]{1,48}?)(?:'s|') "
    r"(?P<gender>men's|women's) test record (?:against|versus) (?P<other>[A-Za-z .'-]{1,48}?) "
    r"between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
LIST_QUESTION = re.compile(
    r"(?:list|show) (?:(?:the )?last (?P<limit>[1-9][0-9]?) )?(?P<gender>men's|women's) tests "
    r"(?P<team>[A-Za-z .'-]{1,48}?) (?:played )?against (?P<other>[A-Za-z .'-]{1,48}?) "
    r"between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
OUTCOME_LIST_QUESTION = re.compile(
    r"(?:list|show) (?:(?:the )?last (?P<limit>[1-9][0-9]?) )?(?P<gender>men's|women's) test "
    r"(?P<outcome>wins|losses|draws|ties|no-results) for (?P<team>[A-Za-z .'-]{1,48}?) against "
    r"(?P<other>[A-Za-z .'-]{1,48}?) between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
LAST_RESULT_QUESTION = re.compile(
    r"when did (?P<team>[A-Za-z .'-]{1,48}?) last (?P<last_outcome>beat|lose to|draw with|tie with) (?P<other>[A-Za-z .'-]{1,48}?) "
    r"in a (?P<gender>men's|women's) test(?: between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4}))?[?.]?",
    re.IGNORECASE,
)
SERIES_QUESTION = re.compile(
    r"""(?:summarise|summarize|show) the (?P<gender>men's|women's) test series ["“](?P<series>[^"“”]{1,120})["”] """
    r"between (?P<team>[A-Za-z .'-]{1,48}?) and (?P<other>[A-Za-z .'-]{1,48}?) "
    r"from (?P<start>[0-9]{4}) to (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
BATTING_QUESTION = re.compile(
    r"""how many runs did ["“](?P<player>[^"“”]{1,80})["”] score for (?P<team>[A-Za-z .'-]{1,48}?) """
    r"against (?P<other>[A-Za-z .'-]{1,48}?) in (?P<gender>men's|women's) tests "
    r"between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
BATTING_AVERAGE_QUESTION = re.compile(
    r"""what was the batting average of ["“](?P<player>[^"“”]{1,80})["”] for (?P<team>[A-Za-z .'-]{1,48}?) """
    r"against (?P<other>[A-Za-z .'-]{1,48}?) in (?P<gender>men's|women's) tests "
    r"between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
BATTING_HIGHEST_QUESTION = re.compile(
    r"""what was the highest innings score of ["“](?P<player>[^"“”]{1,80})["”] for (?P<team>[A-Za-z .'-]{1,48}?) """
    r"against (?P<other>[A-Za-z .'-]{1,48}?) in (?P<gender>men's|women's) tests "
    r"between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
BOWLING_QUESTION = re.compile(
    r"""how many wickets did ["“](?P<player>[^"“”]{1,80})["”] take for (?P<team>[A-Za-z .'-]{1,48}?) """
    r"against (?P<other>[A-Za-z .'-]{1,48}?) in (?P<gender>men's|women's) tests "
    r"between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
LEADERS_QUESTION = re.compile(
    r"top (?P<limit>[1-9]|10) (?P<metric>run scorers|wicket takers) for (?P<team>[A-Za-z .'-]{1,48}?) "
    r"against (?P<other>[A-Za-z .'-]{1,48}?) in (?P<gender>men's|women's) tests "
    r"between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
MAX_VISIBLE_RESULTS = 25
MAX_PLACE_LENGTH = 120
PLACE_SUFFIX = re.compile(r'(?P<base>.+) (?P<kind>at|in the series|in the event|in) ["“](?P<place>[^"“”]{1,120})["”][?.]?', re.IGNORECASE)
_PLACE_FIELDS = {"venue", "city"}
_FILTER_FIELDS = _PLACE_FIELDS | {"series"}
_ANY_OPPONENT = "any opponent"
_PLAYER_COMPARE = re.compile(
    r"""compare (?P<metric>runs|wickets) for ["“](?P<first>[^"“”]{1,80})["”] and ["“](?P<second>[^"“”]{1,80})["”] """
    r"for (?P<team>[A-Za-z .'-]{1,48}?) against (?P<other>[A-Za-z .'-]{1,48}?) in "
    r"(?P<gender>men's|women's) tests between (?P<start>[0-9]{4}) and (?P<end>[0-9]{4})[?.]?",
    re.IGNORECASE,
)
_BETWEEN_DAYS = re.compile(
    r"(?P<base>.+) between (?P<start>[0-9]{4}-[0-9]{2}-[0-9]{2}) and (?P<end>[0-9]{4}-[0-9]{2}-[0-9]{2})[?.]?",
    re.IGNORECASE,
)
_SINCE_YEAR_SUFFIX = re.compile(r"(?P<base>.+) since (?P<start>[0-9]{4})[?.]?", re.IGNORECASE)
_PLAYER_RESULT_SUFFIX = re.compile(r"(?P<base>.+) in (?P<result>wins|losses|draws|ties|no-results) only[?.]?", re.IGNORECASE)
_ROW_FIELDS = {"match", "date", "gender", "teams", "result"}
CODE = re.compile(r"[1-9][0-9]{0,9}")
ALIASES = {"aus": "australia", "nz": "new zealand", "ind": "india", "eng": "england", "sa": "south africa", "wi": "west indies"}
RESULTS = frozenset({"draw", "tie", "no result"})


def team_name(value: str) -> str:
    name = " ".join(value.casefold().split())
    return ALIASES.get(name, name)


def _place(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_PLACE_LENGTH or not value.isprintable() or not value.strip():
        raise ValueError("invalid place")
    return " ".join(unicodedata.normalize("NFC", value).casefold().replace("’", "'").split())


def _row(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not raw.keys() >= _ROW_FIELDS or raw.keys() - (_ROW_FIELDS | _FILTER_FIELDS | {"batting", "bowling"}):
        raise ValueError("invalid row")
    match, stamp, gender, teams, result = (raw[name] for name in ("match", "date", "gender", "teams", "result"))
    if not isinstance(match, str) or not CODE.fullmatch(match) or not isinstance(stamp, str):
        raise ValueError("invalid id or date")
    seen = date.fromisoformat(stamp)
    if stamp != seen.isoformat():
        raise ValueError("invalid date")
    if gender not in ("male", "female") or not isinstance(teams, list) or len(teams) != TEAM_COUNT:
        raise ValueError("invalid teams")
    if not all(isinstance(team, str) and TEAM.fullmatch(team) for team in teams) or not isinstance(result, str):
        raise ValueError("invalid team or result")
    normalized = [team_name(team) for team in teams]
    label = result if result in RESULTS else team_name(result)
    if len(set(normalized)) != TEAM_COUNT or label not in {*normalized, *RESULTS}:
        raise ValueError("invalid result")
    locations = {key: raw[key] for key in _FILTER_FIELDS if key in raw}
    for value in locations.values():
        _place(value)
    if "batting" in raw:
        locations["batting"] = validate_batting(raw["batting"], set(normalized), team_name)
    if "bowling" in raw:
        locations["bowling"] = validate_bowling(raw["bowling"], set(normalized), team_name)
    return {"match": match, "date": seen, "gender": gender, "teams": normalized, "result": label, **locations}


def _rows(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, dict) or set(raw) != {"version", "matches"} or type(raw.get("version")) is not int or raw["version"] != 1:
        raise ValueError("invalid snapshot")
    matches = raw["matches"]
    if not isinstance(matches, list) or not 1 <= len(matches) <= MAX_MATCHES:
        raise ValueError("invalid matches")
    rows = [_row(item) for item in matches]
    if len({row["match"] for row in rows}) != len(rows):
        raise ValueError("duplicate match")
    return rows


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, entry in pairs:
        if key in value:
            raise ValueError("duplicate snapshot field")
        value[key] = entry
    return value


def file_revision(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _load(path: Path) -> list[dict[str, Any]]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as handle:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_SNAPSHOT_BYTES:
                raise ValueError("missing or oversized snapshot")
            data = handle.read(before.st_size)
            if len(data) != before.st_size or file_revision(os.fstat(fd)) != file_revision(before) or file_revision(path.lstat()) != file_revision(before):
                raise ValueError("snapshot changed")
        return _rows(json.loads(data, object_pairs_hook=_unique_pairs))
    except (OSError, ValueError, RecursionError):
        return []


def _select(rows: list[dict[str, Any]], team: str, other: str, gender: str, start: int, end: int) -> list[dict[str, Any]]:
    return [row for row in rows if row["gender"] == gender and start <= row["date"].year <= end and set(row["teams"]) == {team, other}]


def _summarize(matches: list[dict[str, Any]], team: str, other: str, verb: str) -> dict[str, Any]:
    counts = Counter(row["result"] for row in matches)
    losses = counts[other] if other != _ANY_OPPONENT else sum(value for result, value in counts.items() if result != team and result not in RESULTS)
    values = {"won": counts[team], "lost": losses, "drawn": counts["draw"], "tied": counts["tie"], "no_result": counts["no result"]}
    count = {"win": values["won"], "lose": values["lost"], "draw": values["drawn"], "play": len(matches)}[verb]
    return {
        "status": "snapshot_only",
        "count": count,
        "matches": len(matches),
        "counts": values,
        "first_date": min(row["date"] for row in matches).isoformat(),
        "last_date": max(row["date"] for row in matches).isoformat(),
    }


def _listed(matches: list[dict[str, Any]], team: str, limit: int) -> dict[str, Any]:
    keys = sorted(matches, key=lambda row: (row["date"], int(row["match"])), reverse=True)[:limit]
    codes = {"draw": "drawn", "tie": "tied", "no result": "no_result"}
    rows = [
        {
            "match": row["match"],
            "date": row["date"].isoformat(),
            "outcome": codes.get(row["result"], "won" if row["result"] == team else "lost"),
            **{field: row[field] for field in sorted(_PLACE_FIELDS) if field in row},
        }
        for row in keys
    ]
    return {"status": "snapshot_list", "matches": len(matches), "limit": limit, "rows": rows}


def _location_suffix(text: str) -> tuple[str, str, str]:
    match = PLACE_SUFFIX.fullmatch(text)
    if match is None:
        return text, "", ""
    kind = {"at": "venue", "in": "city", "in the series": "series", "in the event": "series"}[match["kind"].casefold()]
    return match["base"], kind, _place(match["place"])


Location = tuple[str, str]
DateWindow = tuple[date, date] | None


def query_stats(path: Path, question: str, today: date) -> dict[str, Any]:
    question = question.strip().replace("’", "'")
    selected_result = _PLAYER_RESULT_SUFFIX.fullmatch(question)
    base = selected_result["base"] if selected_result else question
    result = selected_result["result"].casefold() if selected_result else ""
    try:
        text, kind, place = _location_suffix(base)
        text, window = _normalize_date_scope(text, today)
    except ValueError:
        return {"status": "unsupported"}
    location = (kind, place)
    for pattern, mode in (
        (BATTING_QUESTION, "runs"),
        (BATTING_AVERAGE_QUESTION, "average"),
        (BATTING_HIGHEST_QUESTION, "highest"),
        (BOWLING_QUESTION, "wickets"),
    ):
        if found := pattern.fullmatch(text):
            return _query_batting(path, found, today, (location, result, window), mode)
    leaderboard = LEADERS_QUESTION.fullmatch(text)
    comparison = _PLAYER_COMPARE.fullmatch(text)
    if stats := leaderboard or comparison:
        return _query_leaders(path, stats, today, (location, result, window), compare=comparison is not None)
    if result:
        return {"status": "unsupported"}
    series = SERIES_QUESTION.fullmatch(question)
    if series is not None:
        return _series_summary(path, series, today)
    return _query_head_to_head(path, text, today, location, window)


def _normalize_date_scope(text: str, today: date) -> tuple[str, DateWindow]:
    if match := _BETWEEN_DAYS.fullmatch(text):
        start, end = date.fromisoformat(match["start"]), date.fromisoformat(match["end"])
        if start > end or start.year < FIRST_TEST_YEAR or end > today:
            raise ValueError("invalid historical dates")
        return f"{match['base']} between {start.year} and {end.year}", (start, end)
    if match := _SINCE_YEAR_SUFFIX.fullmatch(text):
        return f"{match['base']} between {match['start']} and {today.year}", None
    return text, None


def _windowed(rows: list[dict[str, Any]], window: DateWindow) -> list[dict[str, Any]]:
    if window is None:
        return rows
    return [row for row in rows if window[0] <= row["date"] <= window[1]]


def _records_in_scope(rows: list[dict[str, Any]], query: re.Match[str], today: date, location: Location) -> list[dict[str, Any]]:
    team, other = (team_name(query[name]) for name in ("team", "other"))
    start, end = int(query["start"] or FIRST_TEST_YEAR), int(query["end"] or today.year)
    gender = "male" if query["gender"].casefold() == "men's" else "female"
    found = _select([row for row in rows if row["date"] <= today], team, other, gender, start, end)
    field, exact = location
    return [row for row in found if field in row and _place(row[field]) == exact] if field else found


PlayerScope = tuple[Location, str, DateWindow]


def _player_matches(rows: list[dict[str, Any]], query: re.Match[str], today: date, scope: PlayerScope) -> list[dict[str, Any]]:
    location, outcome, window = scope
    team, other = (team_name(query[name]) for name in ("team", "other"))
    if other == _ANY_OPPONENT:
        start, end = int(query["start"]), int(query["end"])
        gender = "male" if query["gender"].casefold() == "men's" else "female"
        field, value = location
        found = [
            row
            for row in rows
            if row["date"] <= today
            and start <= row["date"].year <= end
            and row["gender"] == gender
            and team in row["teams"]
            and (not field or (field in row and _place(row[field]) == value))
        ]
    else:
        found = _records_in_scope(rows, query, today, location)
    return [row for row in _windowed(found, window) if _matches_player_result(row["result"], team, outcome)]


def _matches_player_result(recorded: str, team: str, outcome: str) -> bool:
    if outcome == "wins":
        return recorded == team
    if outcome == "losses":
        return recorded != team and recorded not in RESULTS
    return not outcome or recorded == {"draws": "draw", "ties": "tie", "no-results": "no result"}[outcome]


def _query_leaders(path: Path, query: re.Match[str], today: date, filters: PlayerScope, *, compare: bool = False) -> dict[str, Any]:
    team, other = (team_name(query[field]) for field in ("team", "other"))
    start, end = int(query["start"]), int(query["end"])
    if team == other or not FIRST_TEST_YEAR <= start <= end <= today.year:
        return {"status": "unsupported"}
    rows = _load(path)
    if not rows:
        return {"status": "snapshot_unavailable"}
    scope = _player_matches(rows, query, today, filters)
    metric = "runs" if query["metric"].casefold() in ("runs", "run scorers") else "wickets"
    if not scope:
        return {"status": "no_matching_rows"}
    result = _compare_players(scope, team, other, metric, query) if compare else leaders(scope, team, other, metric, int(query["limit"]))
    return _annotate_player_scope(result, filters)


def _compare_players(scope: list[dict[str, Any]], team: str, other: str, metric: str, query: re.Match[str]) -> dict[str, Any]:
    field = "batting" if metric == "runs" else "bowling"
    if not any(field in row for row in scope):
        return {"status": "no_batting_data" if metric == "runs" else "no_bowling_data"}
    try:
        labels = (normalize_name(query["first"]), normalize_name(query["second"]))
    except ValueError:
        return {"status": "unsupported"}
    identities = [{p["id"] for row in scope for p in row.get(field, ()) if p["team"] == team and normalize_name(p["name"]) == label} for label in labels]
    if any(len(ids) > 1 for ids in identities):
        return {"status": "ambiguous_player"}
    if any(not ids for ids in identities):
        return {"status": "no_matching_rows"}
    selection = frozenset().union(*identities)
    if len(selection) != len(labels):
        return {"status": "unsupported"}  # different aliases of one actual player are not a comparison
    return leaders(scope, team, other, metric, len(labels), selected=selection) | {"comparison": True}


def _query_batting(path: Path, query: re.Match[str], today: date, filters: PlayerScope, metric: str) -> dict[str, Any]:
    team, other = (team_name(query[field]) for field in ("team", "other"))
    start, end = int(query["start"]), int(query["end"])
    if team == other or not FIRST_TEST_YEAR <= start <= end <= today.year:
        return {"status": "unsupported"}
    try:
        player = normalize_name(query["player"])
    except ValueError:
        return {"status": "unsupported"}
    rows = _load(path)
    if not rows:
        return {"status": "snapshot_unavailable"}
    selected = _player_matches(rows, query, today, filters)
    if not selected:
        return {"status": "no_matching_rows"}
    result = (
        bowling_summary(selected, player, team, other)
        if metric == "wickets"
        else batting_summary(selected, player, team, other, average=metric == "average", highest=metric == "highest")
    )
    return _annotate_player_scope(result, filters)


def _annotate_player_scope(result: dict[str, Any], filters: PlayerScope) -> dict[str, Any]:
    outcome = filters[1]
    return result | {"outcome_filter": outcome} if outcome and result["status"].startswith("snapshot_") else result


def _query_head_to_head(path: Path, text: str, today: date, location: Location, window: DateWindow) -> dict[str, Any]:
    outcome_query = OUTCOME_LIST_QUESTION.fullmatch(text)
    listed = outcome_query or LIST_QUESTION.fullmatch(text)
    last_result = LAST_RESULT_QUESTION.fullmatch(text)
    record = RECORD_QUESTION.fullmatch(text)
    query = last_result or listed or record or QUESTION.fullmatch(text)
    if query is None:
        return {"status": "unsupported"}
    limit = 1 if last_result else int(listed["limit"] or MAX_VISIBLE_RESULTS) if listed else 0
    if limit > MAX_VISIBLE_RESULTS:
        return {"status": "unsupported"}
    team, other = (team_name(query[name]) for name in ("team", "other"))
    start, end = int(query["start"] or FIRST_TEST_YEAR), int(query["end"] or today.year)
    if team == other or not FIRST_TEST_YEAR <= start <= end <= today.year:
        return {"status": "unsupported"}
    rows = _load(path)
    if not rows:
        return {"status": "snapshot_unavailable"}
    matches = (
        _player_matches(rows, query, today, (location, "", window))
        if record is not None and other == _ANY_OPPONENT
        else _windowed(_records_in_scope(rows, query, today, location), window)
    )
    required = None
    if last_result is not None:
        labels = {"beat": team, "lose to": other, "draw with": "draw", "tie with": "tie"}
        required = labels[last_result["last_outcome"].casefold()]
    elif outcome_query is not None:
        labels = {"wins": team, "losses": other, "draws": "draw", "ties": "tie", "no-results": "no result"}
        required = labels[outcome_query["outcome"].casefold()]
    if required is not None:
        matches = [row for row in matches if row["result"] == required]
    if not matches:
        return {"status": "no_matching_rows"}
    return _listed(matches, team, limit) if listed or last_result else _summarize(matches, team, other, "play" if record else query["verb"].lower())


def _series_summary(path: Path, query: re.Match[str], today: date) -> dict[str, Any]:
    team, other = (team_name(query[name]) for name in ("team", "other"))
    start, end = int(query["start"]), int(query["end"])
    if team == other or not FIRST_TEST_YEAR <= start <= end <= today.year or end - start > 1:
        return {"status": "unsupported"}
    try:
        label = _place(query["series"])
    except ValueError:
        return {"status": "unsupported"}
    rows = _load(path)
    if not rows:
        return {"status": "snapshot_unavailable"}
    gender = "male" if query["gender"].casefold() == "men's" else "female"
    matches = [row for row in _select(rows, team, other, gender, start, end) if row["date"] <= today and "series" in row and _place(row["series"]) == label]
    if not matches:
        return {"status": "no_matching_rows"}
    latest = sorted(matches, key=lambda row: (row["date"], int(row["match"])), reverse=True)
    return {
        **_summarize(matches, team, other, "play"),
        "series": {"label": latest[0]["series"], "team": team, "opponent": other, "match_ids": [row["match"] for row in latest[:MAX_VISIBLE_RESULTS]]},
    }
