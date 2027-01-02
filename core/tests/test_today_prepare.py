"""UC-063: the local model prepares the leading item's next step from permitted records, and code checks every figure it states.

A real Core and website with a scripted local model; synthetic data only."""

from __future__ import annotations

import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web
from test_today_web import make
from test_web_conversation import Chat

from atlas_core.gate import ModelAnswer

QUOTE = "The premium is EUR 120.00."
DUE = (datetime.now().astimezone().date() + timedelta(days=3)).isoformat()


@pytest.fixture
def chat(tmp_path):
    made = Chat(tmp_path, {"cover.txt": f"Synthetic cover is due {DUE}. {QUOTE}"})
    make(made.world, "admin", "cover", "Synthetic cover", status="open", due_on=DUE)
    yield made
    made.close()


def prepare(chat, reply: str) -> tuple[str, str]:
    """Press Prepare next step with the model answering `reply`; returns the finished Today page and the task id."""

    def complete(model_id, context, *args, **kwargs):
        chat.seen.append(context)
        cited = [p for p in context.passages if QUOTE in p["text"]]
        return ModelAnswer(reply, citations=tuple({"evidence": p["evidence"], "quote": QUOTE} for p in cited[:1]))

    chat.world.runtime.complete = complete
    _, _, page = chat.request("GET", "/today?view=records")
    ref = re.search(r"action='/today/prepare-step'><input type='hidden' name='ref' value='([0-9a-f]{32})'", page)[1]
    status, location, _ = chat.request("POST", "/today/prepare-step", {"ref": ref})
    assert status == 303 and location.startswith("/today?step="), location
    task_id = parse_qs(urlsplit(location).query)["step"][0]
    for _ in range(400):
        if chat.link.task(task_id, "")["state"] in ("completed", "partially_completed", "failed", "cancelled", "expired"):
            break
        time.sleep(0.02)
    status, _, body = chat.request("GET", location)
    assert status == 200
    return body, task_id


def block(page: str) -> str:
    start = page.index("class='next-step'")
    return page[start : page.index("</div>", start)]


def test_the_model_prepares_the_next_step_after_permitted_records_are_gathered(chat):
    page, task_id = prepare(chat, f"Pay the premium of EUR 120 before {DUE}.")
    assert chat.link.task(task_id, "")["state"] in ("completed", "partially_completed")
    assert any("EUR 120.00" in str(context.passages) for context in chat.seen)
    shown = block(page)
    assert "Prepared by your local model" in shown and f"Pay the premium of EUR 120 before {DUE}." in shown
    assert f"/home?task={task_id}" in shown


@pytest.mark.parametrize("reply", ["Pay EUR 999.00 today.", "Pay the USD premium.", "Call them before 2031-01-01."])
def test_a_figure_the_records_do_not_show_is_replaced_by_the_fixed_step(chat, reply):
    page, _ = prepare(chat, reply)
    shown = block(page)
    assert reply not in page and "a figure that your records do not show" in shown and "Open the record, check its date and figures" in shown


def test_a_running_next_step_offers_a_refresh_link_and_no_automatic_reload(chat):
    release = threading.Event()

    def complete(model_id, context, *args, **kwargs):
        release.wait(10)
        return ModelAnswer("Open the record.", citations=())

    chat.world.runtime.complete = complete
    _, _, page = chat.request("GET", "/today?view=records")
    ref = re.search(r"action='/today/prepare-step'><input type='hidden' name='ref' value='([0-9a-f]{32})'", page)[1]
    _, location, _ = chat.request("POST", "/today/prepare-step", {"ref": ref})
    task_id = parse_qs(urlsplit(location).query)["step"][0]
    try:
        _, _, waiting = chat.request("GET", location)
        shown = block(waiting)
        assert "http-equiv" not in waiting and "Preparing from your permitted records." in shown
        assert f"<a href='/today?step={task_id}'>Refresh</a>" in shown
    finally:
        release.set()
    for _ in range(400):
        if chat.link.task(task_id, "")["state"] in ("completed", "partially_completed", "failed", "cancelled", "expired"):
            break
        time.sleep(0.02)


def test_an_unrelated_task_and_an_unknown_item_prepare_nothing(chat):
    _, task_id = prepare(chat, "Open the record.")
    make(chat.world, "admin", "older", "Synthetic overdue form", status="open", due_on="2020-01-01")  # a different lead now
    _, _, page = chat.request("GET", f"/today?step={task_id}")
    assert "Prepared by your local model" not in page and "Prepare next step" in page
    assert chat.request("POST", "/today/prepare-step", {"ref": "0" * 32})[:2] == (303, "/today")


def test_the_check_compares_amounts_by_value_and_today_offers_one_plain_language_goal(chat):
    assert atlas_briefing_web.checked("Pay 1,200.00 EUR", "Premium EUR 1200") and not atlas_briefing_web.checked("Pay 12 EUR", "Premium EUR 120")
    _, _, page = chat.request("GET", "/today?view=records")
    assert "action='/goal/preview'" in page and "What do you want to get done?" in page
    status, _, planned = chat.request("POST", "/goal/preview", {"goal": "Plan a trip to Lisbon next month"})
    assert status == 200 and "Nothing runs until you confirm it" in planned


def test_a_hide_choice_is_never_given_to_an_answer(chat):
    _, _, page = chat.request("GET", "/today?view=records")
    ref = re.search(r"name='ref' value='([0-9a-f]{32})'><button type='submit' name='choice'", page)[1]
    assert chat.request("POST", "/today/choose", {"choice": "dismiss", "ref": ref})[0] == 303
    chat.seen.clear()
    task_id, shown = chat.ask("Atlas Today choice dismissed")
    assert chat.answer(task_id)["citations"] == [] and "Atlas Today choice</" not in shown
    assert all("Atlas Today choice" not in str(context.passages) + str(context.facts) for context in chat.seen)
