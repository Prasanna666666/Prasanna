"""Finite, exact sports questions over one owner-selected publisher feed."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

_MATCH_STATES = frozenset({"scheduled", "live", "final", "postponed", "cancelled"})
_METRICS = frozenset({"matches", "runs", "wickets", "goals", "assists", "points", "wins", "losses", "draws"})
_MAX_ROWS = 800
SNAPSHOT_MAX_BYTES = 48_000
_MAX_SHOWN = 100
_MAX_VALUE = 10**8
_LIVE_FRESHNESS = timedelta(minutes=5)
_ROW_ID = re.compile(r"[A-Za-z0-9._:-]{1,100}\Z")
_SEASON = r"[0-9]{4}(?:-[0-9]{2,4})?"
_QUERY = re.compile(
    r"(?P<mode>fixtures|live scores|results|standings|player stats|team stats) for "
    r"(?P<competition>.+?)(?: season (?P<season>" + _SEASON + r"))?"
    r"(?: (?P<filter_kind>team|player) (?P<filter>.+))?\Z"
)
_COMPARE = re.compile(r"compare (?P<team_a>.+?) and (?P<team_b>.+?) in (?P<competition>.+?)(?: season (?P<season>" + _SEASON + r"))?\Z")
_ASK_METRIC = re.compile(
    r"how many (?P<metric>" + "|".join(sorted(_METRICS)) + r") did (?P<subject_kind>player|team) "
    r"(?P<subject>.+?) (?:score|take|record|earn|play|have) in "
    r"(?P<competition>.+?)(?: season (?P<season>" + _SEASON + r"))?\Z"
)
_RESULTS = frozenset({"home_win", "away_win", "draw", "tie", "no_result"})

_REQUIRED = frozenset({"publisher", "source_url", "updated_at", "coverage", "records"})
_BASE = frozenset({"id", "kind", "competition", "season"})


def _key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def parse_query(question: str) -> dict[str, str | None] | None:
    text = _key(question).rstrip("?").strip()
    metric = _ASK_METRIC.fullmatch(text)
    if metric is not None:
        return (
            None
            if " season " in metric["competition"]
            else {
                "mode": metric["subject_kind"] + " stats",
                "filter": metric["subject"],
                "metric": metric["metric"],
                "competition": metric["competition"],
                "season": metric["season"],
            }
        )
    comparison = _COMPARE.fullmatch(text)
    if comparison is not None:
        if comparison["team_a"] == comparison["team_b"] or " season " in comparison["competition"]:
            return None
        return {**comparison.groupdict(), "mode": "compare"}
    match = _QUERY.fullmatch(text)
    if match is None:
        return None
    kind, mode = match["filter_kind"], match["mode"]
    if (kind == "player") != (mode == "player stats") or any(token in match["competition"] for token in (" season ", " team ", " player ")):
        return None
    return match.groupdict()


def _text(raw: object, maximum: int = 100) -> str:
    if not isinstance(raw, str) or not raw.strip() or not raw.isprintable() or len(raw) > maximum:
        raise ValueError
    return raw.strip()


def _time(raw: object) -> datetime:
    when = datetime.fromisoformat(_text(raw, 40))
    if when.utcoffset() is None:
        raise ValueError
    return when.astimezone(UTC)


def _source_url(raw: object) -> str:
    value = _text(raw, 220)
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or "." not in url.hostname
        or url.username
        or url.password
        or url.port is not None
        or url.query
        or url.fragment
    ):
        raise ValueError
    return value


def _count(value: object, low: int = 0) -> int:
    if type(value) is not int or not low <= value <= _MAX_VALUE:
        raise ValueError
    return value


def _match(raw: dict[str, Any], updated: datetime, now: datetime, *, offline: bool) -> dict[str, Any]:
    state = raw["state"]
    when = _time(raw["starts_at"])
    score: dict[str, Any] = {"home_score": None, "away_score": None, "score_context": None}
    if not isinstance(state, str) or state not in _MATCH_STATES or (state in ("live", "final") and when > updated):
        raise ValueError
    home, away = raw["home_score"], raw["away_score"]
    if (home is None) != (away is None) or (state not in ("live", "final") and home is not None):
        raise ValueError
    if home is not None:
        score = {"home_score": _count(home), "away_score": _count(away), "score_context": _text(raw["score_context"], 80)}
    elif raw["score_context"] is not None:
        raise ValueError
    observed = _time(raw["observed_at"]) if raw["observed_at"] is not None else None
    if state in ("live", "final") and (observed is None or not when <= observed <= updated):
        raise ValueError
    outcome = raw.get("outcome")
    if outcome is not None and (not isinstance(outcome, str) or outcome not in _RESULTS or state != "final"):
        raise ValueError
    if state == "live" and observed is not None and (offline or now - observed > _LIVE_FRESHNESS):
        state = "last_reported_live"
    if state == "scheduled" and when <= now:
        state = "past_start_unconfirmed"
    return {
        "home": _text(raw["home"]),
        "away": _text(raw["away"]),
        "state": state,
        "starts_at": when.isoformat(),
        "observed_at": None if observed is None else observed.isoformat(),
        "outcome": outcome,
        **score,
    }


def _row(raw: object, updated: datetime, now: datetime, *, offline: bool) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError
    kind = raw.get("kind")
    if not isinstance(kind, str):
        raise ValueError
    common = {"id": _text(raw["id"]), "competition": _text(raw["competition"]), "season": _text(raw["season"]), "kind": kind}
    if not _ROW_ID.fullmatch(common["id"]) or not re.fullmatch(_SEASON, common["season"]):
        raise ValueError
    match_fields = _BASE | {"home", "away", "state", "starts_at", "observed_at", "home_score", "away_score", "score_context"}
    if kind == "match" and set(raw) in (match_fields, match_fields | {"outcome"}):
        return common | _match(raw, updated, now, offline=offline)
    if kind == "standing" and raw.keys() == _BASE | {"team", "rank", "played", "points"}:
        return common | {
            "team": _text(raw["team"]),
            "rank": _count(raw["rank"], 1),
            "played": _count(raw["played"]),
            "points": _count(raw["points"], -_MAX_VALUE),
        }
    if kind == "stat" and raw.keys() == _BASE | {"subject", "subject_kind", "metric", "value"}:
        entity, metric = raw["subject_kind"], raw["metric"]
        if entity in ("player", "team") and isinstance(metric, str) and metric in _METRICS:
            return common | {"subject": _text(raw["subject"]), "subject_kind": entity, "metric": metric, "value": _count(raw["value"])}
    raise ValueError


def _wanted(row: dict[str, Any], question: dict[str, str | None]) -> bool:
    if _key(row["competition"]) != question["competition"] or (question["season"] and row["season"] != question["season"]):
        return False
    mode, needle = question["mode"], question.get("filter")
    if mode == "compare":
        return (
            row["kind"] == "match"
            and row["state"] == "final"
            and {
                _key(row["home"]),
                _key(row["away"]),
            }
            == {question["team_a"], question["team_b"]}
        )
    if mode in ("fixtures", "live scores", "results"):
        states = {
            "fixtures": {"scheduled", "past_start_unconfirmed", "postponed", "cancelled"},
            "live scores": {"live", "last_reported_live"},
            "results": {"final"},
        }[mode]
        return row["kind"] == "match" and row["state"] in states and (needle is None or needle in (_key(row["home"]), _key(row["away"])))
    if mode == "standings":
        return row["kind"] == "standing" and (needle is None or _key(row["team"]) == needle)
    requested_metric = question.get("metric")
    return (
        mode is not None
        and row["kind"] == "stat"
        and row["subject_kind"] == mode.split()[0]
        and (needle is None or _key(row["subject"]) == needle)
        and (requested_metric is None or row["metric"] == requested_metric)
    )


def _key_for(row: dict[str, Any]) -> tuple[str, str, int, str]:
    return row["season"], row.get("starts_at", ""), row.get("rank", 0), row["id"]


def _comparison(rows: list[dict[str, Any]], question: dict[str, str | None]) -> dict[str, Any]:
    a, b = question["team_a"] or "", question["team_b"] or ""
    names = {a: a, b: b}
    count = {"first_wins": 0, "second_wins": 0, "draws": 0, "ties": 0, "no_result": 0, "outcome_unknown": 0}
    for row in rows:
        names.update({_key(row["home"]): row["home"], _key(row["away"]): row["away"]})
        outcome = row["outcome"]
        if outcome in ("home_win", "away_win"):
            winner = row["home"] if outcome == "home_win" else row["away"]
            count["first_wins" if _key(winner) == a else "second_wins"] += 1
        else:
            count[{"draw": "draws", "tie": "ties", "no_result": "no_result"}.get(outcome, "outcome_unknown")] += 1
    return {"first_team": names[a], "second_team": names[b], "recorded_matches": len(rows), **count}


def sports_report(raw: object, question: dict[str, str | None], now: datetime, *, offline: bool = False) -> dict[str, Any]:
    try:
        if not isinstance(raw, dict) or raw.keys() != _REQUIRED:
            raise ValueError
        coverage = raw["coverage"]
        if coverage not in ("complete", "partial") or not isinstance(raw["records"], list) or len(raw["records"]) > _MAX_ROWS:
            raise ValueError
        updated = _time(raw["updated_at"])
        if updated > now or (not offline and updated < now - timedelta(days=366)):
            raise ValueError
        source = {"publisher": _text(raw["publisher"]), "source_url": _source_url(raw["source_url"]), "updated_at": updated.isoformat()}
        all_rows = [_row(row, updated, now, offline=offline) for row in raw["records"]]
        indexed: dict[str, dict[str, Any]] = {}
        for row in all_rows:
            old = indexed.setdefault(row["id"], row)
            if old != row:
                raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError):
        return {"status": "unavailable"}
    matching = sorted((row for row in indexed.values() if _wanted(row, question)), key=_key_for, reverse=question["mode"] == "results")
    if question["season"] is None and len({row["season"] for row in matching}) > 1:
        return {"status": "choose_season"}
    if question.get("metric"):
        # A totals question requires one unambiguous reported value. Repeated
        # identical observations are not added; disagreeing values are refused.
        if len({row["value"] for row in matching}) > 1:
            return {"status": "unavailable"}
        matching = matching[:1]
    return {
        "status": "reported",
        "source": source,
        "coverage": coverage,
        "rows": matching[:_MAX_SHOWN],
        "truncated": len(matching) > _MAX_SHOWN,
        "comparison": _comparison(matching, question) if question["mode"] == "compare" else None,
    }


def _snapshot_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("ambiguous_snapshot")
    return value


def sports_snapshot(encoded: str, question: dict[str, str | None], now: datetime) -> dict[str, Any]:
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw) > SNAPSHOT_MAX_BYTES:
            return {"status": "unavailable"}
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_snapshot_object)
    except (ValueError, RecursionError):
        return {"status": "unavailable"}
    result = sports_report(data, question, now, offline=True)
    if result["status"] == "reported":
        result["source"]["snapshot_sha256"] = hashlib.sha256(raw).hexdigest()
    return result
