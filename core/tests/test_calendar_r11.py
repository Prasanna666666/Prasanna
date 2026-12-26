"""CAL-01 and UC-L21 on the normal website: the agenda, the create form with the timezone and fold/gap handling, and the planner.

Synthetic records only. Nothing reaches a real calendar: the Core is a fake that records what the website asked for.
"""

import re
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_calendar_web as web

NOW = datetime(2026, 12, 23, 6, 0, tzinfo=UTC)  # 07:00 in Amsterdam on Wednesday 23 December 2026
ZONE = "Europe/Amsterdam"


def record(rid, title, starts, ends, zone=ZONE):
    return {
        "id": rid,
        "title": title,
        "date": starts,
        "version": 1,
        "fields": {"starts": starts, "ends": ends, "starts_zone": zone, "ends_zone": zone},
    }


class Core:
    def __init__(self, records=(), next_cursor=None, answer_fetch=True, accept=True):
        self.records = list(records)
        self.next_cursor = next_cursor
        self.answer_fetch = answer_fetch
        self.accept = accept
        self.calls = []

    def fetch(self, path):
        self.calls.append(("GET", path))
        if path != web.RECORDS_PATH or not self.answer_fetch:
            return None
        return {"records": self.records, "offset": 0, "total": len(self.records), "next_cursor": self.next_cursor, "previous_cursor": None}

    def act(self, name, payload):
        self.calls.append((name, payload))
        return {"id": payload["id"], "seq": 1} if self.accept else None

    def saved(self):
        return [call for call in self.calls if call[0] != "GET"]


def text(body):
    return body.decode("utf-8")


def create_form(**overrides):
    form = {
        "title": "Dentist",
        "day": "2026-12-24",
        "start": "14:00",
        "end": "15:00",
        "zone": ZONE,
    }
    form.update(overrides)
    return form


def create(core, form, **extra):
    return web.handle("/calendar/create", form, core.fetch, core.act, NOW, new_id=lambda: "cal-test0001", **extra)


# CAL-01: agenda on a normal route, linked from Home


def test_agenda_shows_today_and_the_next_six_days_in_the_owner_zone_and_no_further():
    core = Core(
        [
            record("cal-a", "Dentist", "2026-12-23T10:00:00+01:00", "2026-12-23T11:00:00+01:00"),
            record("cal-b", "Lunch", "2026-12-28T12:30:00+01:00", "2026-12-28T13:30:00+01:00"),
            record("cal-c", "Far away", "2027-01-20T09:00:00+01:00", "2027-01-20T10:00:00+01:00"),
        ]
    )
    body = text(web.view({"zone": ZONE}, core.fetch, NOW))
    assert "Dentist" in body and "Lunch" in body
    assert "Far away" not in body
    assert ZONE in body  # UC-L21: the zone the times are read in is shown
    assert "10:00 to 11:00" in body
    assert "action='/calendar/create'" in body and "action='/calendar/plan'" not in body
    assert ("GET", web.RECORDS_PATH) in core.calls
    assert core.saved() == []  # reading the agenda writes nothing


def test_the_page_is_on_the_normal_route_with_a_titled_document():
    body = text(web.view({}, Core().fetch, NOW))
    assert body.startswith("<!doctype html>") and "<title>Atlas calendar</title>" in body
    assert web.ROUTE == "/calendar"


def test_a_core_that_does_not_answer_shows_no_agenda_and_no_empty_day():
    body = text(web.view({}, Core(answer_fetch=False).fetch, NOW))
    assert "The Core did not answer" in body
    assert "No events" not in body


# UC-L21: create form with the timezone and the fold/gap resolver


def test_an_exact_local_time_saves_one_event_with_its_own_offset_and_the_zone():
    core = Core()
    status, body = create(core, create_form())
    assert status == 200 and "Event saved" in text(body)
    assert core.saved() == [
        (
            "calendar.create",
            {
                "id": "cal-test0001",
                "date": "2026-12-24T14:00:00+01:00",
                "title": "Dentist",
                "fields": {
                    "starts": "2026-12-24T14:00:00+01:00",
                    "ends": "2026-12-24T15:00:00+01:00",
                    "starts_zone": ZONE,
                    "ends_zone": ZONE,
                },
            },
        )
    ]


def test_an_ambiguous_autumn_time_is_never_saved_until_the_owner_picks_an_offset():
    core = Core()
    status, body = create(core, create_form(day="2026-10-25", start="02:30", end="03:30"))
    page = text(body)
    assert status == 200 and core.saved() == []
    assert "name='start_choice'" in page and "value='0'" in page and "value='1'" in page
    assert "+02:00" in page and "+01:00" in page
    status, body = create(core, create_form(day="2026-10-25", start="02:30", end="03:30", start_choice="1"))
    assert status == 200 and "Event saved" in text(body)
    assert core.saved()[0][1]["date"] == "2026-10-25T02:30:00+01:00"


def test_a_skipped_spring_time_is_refused_and_not_moved():
    core = Core()
    status, body = create(core, create_form(day="2026-03-29", start="02:30", end="03:30"))
    assert status == 200 and core.saved() == []
    assert "does not exist" in text(body) and "Nothing was saved" in text(body)


def test_an_unknown_zone_and_an_end_before_the_start_are_refused_without_a_call():
    core = Core()
    assert "not known" in text(create(core, create_form(zone="Mars/Olympus"))[1]) and core.saved() == []
    assert "must be after the start" in text(create(core, create_form(start="15:00", end="14:00"))[1]) and core.saved() == []


def test_an_empty_or_long_title_is_refused_without_a_call():
    core = Core()
    assert create(core, create_form(title="  "))[0] == 400 and core.saved() == []
    assert create(core, create_form(title="x" * 101))[0] == 400 and core.saved() == []


def test_a_core_refusal_says_nothing_was_changed():
    core = Core(accept=False)
    body = text(create(core, create_form())[1])
    assert "Nothing was changed" in body and "Event saved" not in body


def test_owner_text_is_escaped_on_the_agenda_and_in_refusals():
    core = Core([record("cal-x", "<script>alert(1)</script>", "2026-12-23T10:00:00+01:00", "2026-12-23T11:00:00+01:00")])
    body = text(web.view({}, core.fetch, NOW))
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;" in body


# CAL-01: the planner shows busy times and never reads incomplete data as free


def plan_query(**overrides):
    query = {"plan": "1", "day": "2026-12-23", "from": "09:00", "to": "13:00", "minutes": "60", "zone": ZONE}
    query.update(overrides)
    return query


def free_slots(body):
    return re.findall(r"<li class='free-slot'>([^<]+)</li>", body)


def test_the_planner_excludes_a_busy_hour_and_lists_the_busy_time():
    core = Core([record("cal-d", "Dentist", "2026-12-23T10:00:00+01:00", "2026-12-23T11:00:00+01:00")])
    body = text(web.view(plan_query(), core.fetch, NOW))
    assert free_slots(body) == ["09:00 to 10:00", "11:00 to 12:00", "12:00 to 13:00"]
    assert "10:00 to 11:00 &middot; Dentist" in body
    assert core.saved() == []


def test_incomplete_calendar_data_shows_no_free_time():
    broken = record("cal-e", "Unfinished", "2026-12-23T10:00:00+01:00", "2026-12-23T11:00:00+01:00")
    broken["fields"]["ends"] = ""
    body = text(web.view(plan_query(), Core([broken]).fetch, NOW))
    assert free_slots(body) == [] and "cannot be read" in body

    paged = text(web.view(plan_query(), Core(next_cursor="200:7").fetch, NOW))
    assert free_slots(paged) == [] and "not all of your calendar" in paged


def test_a_planner_window_with_an_ambiguous_or_missing_edge_asks_for_an_exact_time():
    body = text(web.view(plan_query(day="2026-10-25", **{"from": "02:30"}), Core().fetch, NOW))
    assert free_slots(body) == [] and "exact time" in body


def test_an_unknown_planner_zone_is_refused_without_reading_records():
    core = Core()
    body = text(web.view(plan_query(zone="Mars/Olympus"), core.fetch, NOW))
    assert free_slots(body) == [] and "not known" in body
    assert ("GET", web.RECORDS_PATH) not in core.calls


def test_the_home_link_target_and_the_create_form_names_are_stable():
    assert web.ROUTE == "/calendar" and web.RECORDS_PATH == "/v1/records/calendar"
    assert web.CREATE_ACTION == "calendar.create"
