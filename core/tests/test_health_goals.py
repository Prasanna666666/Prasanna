"""SCR-03: nutrition and fitness goals on the Health page. The owner sets a target, code computes progress from the stored readings.

The page tests run through the real Handler, the real CoreLink and a real Core with an encrypted record store. Synthetic data only."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta

import atlas_client
import atlas_core_link
import atlas_health_web as health_web
import pytest
from conftest import KEY
from test_health_history import reading
from test_operations_api import OpsWorld
from test_web_compare_and_filters import Website

from atlas_core.health_history import can_total, goal_progress, goal_target
from atlas_core.recordstore import RecordStore, StoredRecords

TODAY = date(2026, 10, 20)


def row(day, value, **extra):
    return {"observed_at": f"{day}T07:00:00+00:00", "value": value, **extra}


def goal(kind, direction, target, set_on="2026-10-01"):
    return {"kind": kind, "direction": direction, "target": target, "set_on": set_on}


def test_a_level_goal_measures_from_the_reading_at_the_day_it_was_set():
    readings = [row("2026-09-30", "80"), row("2026-10-05", "79"), row("2026-10-12", "76.5")]
    result = goal_progress(goal("latest", "at_most", "70"), readings, TODAY)
    assert (result["start"], result["latest"], result["change"], result["remaining"], result["percent"]) == ("80", "76.5", "-3.5", "6.5", 35)
    assert result["met"] is False and result["computed_by_code"] is True
    met = goal_progress(goal("latest", "at_most", "77"), readings, TODAY)
    assert met["met"] is True and "remaining" not in met and met["percent"] == 100
    moved_away = goal_progress(goal("latest", "at_least", "90"), readings, TODAY)
    assert moved_away["percent"] == 0 and moved_away["remaining"] == "13.5"


def test_a_marked_reading_is_left_out_and_no_start_is_guessed_from_an_incomplete_read():
    readings = [row("2026-10-02", "80"), row("2026-10-12", "790", quality="outside_possible_range")]
    result = goal_progress(goal("latest", "at_most", "70"), readings, TODAY)
    assert result["latest"] == "80" and result["left_out"] == 1
    partial = goal_progress(goal("latest", "at_most", "70", set_on="2026-09-01"), [row("2026-10-02", "80")], TODAY, complete=False)
    assert partial["start"] is None and "percent" not in partial
    assert goal_progress(goal("latest", "at_most", "70"), [], TODAY)["state"] == "no_readings"


def test_a_daily_goal_adds_each_day_and_a_day_without_readings_is_neither_met_nor_missed():
    readings = [row("2026-10-19", "4000"), row("2026-10-19", "6500"), row("2026-10-20", "900"), row("2026-10-01", "20000")]
    result = goal_progress(goal("daily", "at_least", "10000"), readings, TODAY)
    assert (result["met_days"], result["recorded"]) == (1, 2)
    assert result["days"][-2] == {"date": "2026-10-19", "total": "10500", "met": True}
    assert result["days"][0] == {"date": "2026-10-14", "total": None}
    assert goal_progress(goal("daily", "at_most", "10"), [], TODAY)["state"] == "no_readings"


def test_only_measures_that_add_up_take_a_daily_goal_and_the_target_is_a_plain_positive_number():
    assert can_total("Steps", "count") and can_total("Protein", "g") and can_total("Sleep", "h")
    assert not can_total("Body weight", "kg") and not can_total("Heart rate", "bpm")
    assert goal_target(" 70.5 ") is not None
    assert all(goal_target(bad) is None for bad in ("", "0", "-1", "NaN", "Infinity", "abc", "1e400", "1234567890123"))


def days_ago(back: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=back)).isoformat()


def records():
    """Dated from today, because the website computes against the current date."""
    return [
        reading("w1", f"{days_ago(17)}T07:00:00+00:00", "80.0"),
        reading("w2", f"{days_ago(2)}T07:00:00+00:00", "76.0"),
        reading("s1", f"{days_ago(1)}T09:00:00+00:00", "7000", measure="Protein", unit="g"),
    ]


@pytest.fixture
def site(tmp_path):
    store = RecordStore(tmp_path / "health.sqlite", KEY + "h", frozenset({"health"}))
    source = StoredRecords(store, "health")
    readings = records()
    assert source.import_owner_health(readings, lambda commit: (commit(), True)[1]) == len(readings)
    world = OpsWorld(tmp_path, records={"health": (source, KEY + "hea")})
    world.clock.now = datetime.now(UTC)
    core = world.build()
    core.start()
    web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
    try:
        yield world, core, web
    finally:
        web.close()
        world.close()
        store.close()


def add(web, measure="Body weight", unit="kg", kind="latest", direction="at_most", target="70"):
    revision = re.search(r"name='revision' value='([0-9]+)'", web.call("GET", "/health?view=records"))
    form = {"metric": json.dumps([measure, unit]), "kind": kind, "direction": direction, "target": target}
    return web.call("POST", health_web.GOAL_ADD, form | {"revision": revision.group(1) if revision else "0"})


def test_the_owner_sets_sees_and_removes_a_goal_and_the_core_keeps_it_encrypted(site, tmp_path):
    world, core, web = site
    world.enable(core, "health")
    assert "Nutrition and fitness goals" in web.call("GET", "/health?view=records")
    page = add(web, target="70")
    assert "Goal saved." in page and "Body weight: latest reading at most 70 kg" in page
    assert f"Latest 76.0 kg on {days_ago(2)}" in page and "6.0 kg to go" in page
    held = world.client().get("/v1/health/goals")
    assert held["goals"][0]["goal"]["measure"] == "Body weight" and held["goals"][0]["finding"] == "behind"
    assert all(b"Body weight" not in path.read_bytes() for path in tmp_path.glob("health.sqlite*"))
    reopened = RecordStore(tmp_path / "health.sqlite", KEY + "h", frozenset({"health"}))
    try:
        # the goals are in the Health store file itself, which the encrypted backup copies whole (backup.DB_FILES)
        assert StoredRecords(reopened, "health").health_goals()[1] == [held["goals"][0]["goal"]]
    finally:
        reopened.close()
    daily = add(web, measure="Protein", unit="g", kind="daily", direction="at_least", target="60")
    assert "1 of 1</strong> recorded days met" in daily and "no reading" in daily
    ident = re.search(r"name='id' value='([0-9a-f]{16})'", daily).group(1)
    stale = web.call("POST", health_web.GOAL_REMOVE, {"id": ident, "revision": "1"})
    assert "Nothing was changed" in stale and "Body weight: latest reading" in stale
    removed = web.call("POST", health_web.GOAL_REMOVE, {"id": ident, "revision": "2"})
    assert "Goal removed." in removed and "Body weight: latest reading" not in removed and "Protein: each day" in removed


def test_refusals_save_nothing_and_a_withdrawn_grant_hides_the_goals(site):
    world, core, web = site
    assert "Nutrition and fitness goals" not in web.call("GET", "/health?view=records")
    assert "Nothing was saved" not in add(web)
    with pytest.raises(atlas_client.ClientError):
        world.client().get("/v1/health/goals")
    world.enable(core, "health")
    assert "cannot be added up over a day" in add(web, kind="daily")
    assert "positive target number" in add(web, measure="Height", unit="cm")
    assert "positive target number" in add(web, target="-4")
    goal = {"action": "add", "revision": 0, "measure": "Height", "unit": "cm", "kind": "latest", "direction": "at_most", "target": "70"}
    with pytest.raises(atlas_client.ClientError):
        world.client().post_json("/v1/health/goals", goal)  # the Core refuses a measure it holds no reading of
    with pytest.raises(atlas_client.ClientError):
        world.device().get("/v1/health/goals")  # a paired device may not read the owner's goals
    assert world.client().get("/v1/health/goals") == {"revision": 0, "goals": []}
    add(web)
    core.designation.withdraw("health", "withdraw-goals")
    hidden = web.call("GET", "/health?view=records")
    assert "Nutrition and fitness goals" not in hidden and "76.0" not in hidden


def test_the_goal_review_measures_by_code_asks_the_local_model_and_keeps_only_words(site):
    world, core, web = site
    world.enable(core, "health")
    add(web)
    add(web, measure="Protein", unit="g", kind="daily", direction="at_least", target="60")  # met
    world.runtime.fail = True  # the local model cannot run: progress is still served
    reply = world.client().post_json("/v1/health/goals", {"action": "review"})
    assert reply["review"] == {"state": "model_unavailable", "suggestions": []} and reply["goals"][0]["finding"] == "behind"
    world.runtime.fail, world.runtime.current = False, "synthetic-goals"
    script = {"mode": "honest_all", "lang": "en", "quote": ""}
    world.runtime.scripts["synthetic-goals"] = script | {"answer": json.dumps({"suggestions": [{"goal": 1, "text": "Take a short walk after dinner."}]})}
    page = web.call("POST", health_web.GOAL_REVIEW, {"revision": "2"})
    assert "Suggested next step (local model, not medical advice): Take a short walk after dinner." in page
    assert page.count("Suggested next step") == 1  # only the goal that is not met
    world.runtime.scripts["synthetic-goals"] = script | {"answer": json.dumps({"suggestions": [{"goal": 1, "text": "Lose 6 kg this week."}]})}
    reply = world.client().post_json("/v1/health/goals", {"action": "review"})
    assert reply["review"] == {"state": "nothing_to_suggest", "suggestions": []} and reply["revision"] == 2  # a figure is refused; nothing changed


def test_the_goal_review_page_says_when_no_model_or_nothing_to_suggest_and_keeps_the_progress(site):
    """SCR-03 (d): the agent workflow on the page. Without a ready local model, or when the model suggests only figures, the page says so in
    plain words and still shows each goal's progress; no suggestion line is invented."""
    world, core, web = site
    world.enable(core, "health")
    add(web)
    script = {"mode": "honest_all", "lang": "en", "quote": ""}
    assert "Review my goals" in web.call("GET", "/health?view=records")  # the button that starts the review is on the page
    world.runtime.fail = True
    page = web.call("POST", health_web.GOAL_REVIEW, {"revision": "1"})
    assert health_web._REVIEW_WORDS["model_unavailable"] in page and "Suggested next step" not in page
    assert "6.0 kg to go" in page and "Body weight: latest reading at most 70 kg" in page
    world.runtime.fail, world.runtime.current = False, "synthetic-goals-page"
    world.runtime.scripts["synthetic-goals-page"] = script | {"answer": json.dumps({"suggestions": [{"goal": 1, "text": "Lose 6 kg this week."}]})}
    page = web.call("POST", health_web.GOAL_REVIEW, {"revision": "1"})
    assert health_web._REVIEW_WORDS["nothing_to_suggest"] in page and "Suggested next step" not in page
    assert "6.0 kg to go" in page
