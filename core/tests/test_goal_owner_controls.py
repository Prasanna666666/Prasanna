"""UC-004: the owner's surfaces for a planned goal: one essential question for a goal that names no outcome, pause and resume of the run, and
working through a goal from the goal page. A real Core and website link; scripted model, synthetic data."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web as chat_web
import atlas_core_link
import atlas_goal_web
from test_agent_run import GOALS, ask, page, records, states, world  # noqa: F401 - the shared agent-run world fixture

from atlas_core.contracts import validate
from atlas_core.task_outcome import ESSENTIAL_QUESTION


def test_a_goal_that_names_no_outcome_gets_one_question_and_nothing_is_planned_or_read(world):  # noqa: F811
    core = world.open()
    world.script(core, GOALS["rent"][1])
    link, task_id = ask(world, "Help")
    core.service.run(task_id)
    report = link.task(task_id, "specialists")
    assert report["steps"] == [] and report["recommendation"]["next"] == "refine_goal" and report["recommendation"]["searched"] == []
    assert world.planned == [] and records(core, "notes") == []
    validate("SpecialistReceipt", report, "1.1")
    shown = page(link, task_id)
    assert shown.count(ESSENTIAL_QUESTION) == 1 and "action='/chat/reply'" in shown
    assert core.tasks.record(task_id)["state"] == "waiting_for_owner"


def test_the_answer_to_that_question_continues_the_same_run(world):  # noqa: F811
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    link, first = ask(world, "Help")
    core.service.run(first)
    assert chat_web.reply(link, first, question)
    core.service.run(first)
    assert [state for _, state in states(link, first)] == ["done", "done"] and records(core, "notes") == ["Pay rent"]


def test_the_owner_pauses_and_resumes_a_run_from_its_block(world):  # noqa: F811
    core = world.open()
    question, plan, answer, quote = GOALS["rent"]
    world.script(core, plan, answer, quote)
    link, task_id = ask(world, question)
    hit = core.service._d.faults.hit

    def pause_after_first_step(name):
        if name == "agent:saved" and states(link, task_id)[0][1] == "done":
            core.service._d.faults.hit = hit
            assert link.agent_pause(task_id, "pause")
        hit(name)

    core.service._d.faults.hit = pause_after_first_step
    assert core.service.run(task_id)["state"] == "queued" and records(core, "notes") == []
    shown = page(link, task_id)
    validate("SpecialistReceipt", link.task(task_id, "specialists"), "1.1")
    assert "Paused. Nothing new starts until you resume." in shown and "action='/chat/resume'" in shown
    assert link.agent_pause(task_id, "resume")
    assert "action='/chat/pause'" in page(link, task_id)
    core.service.run(task_id)
    assert records(core, "notes") == ["Pay rent"]
    assert not link.agent_pause(task_id, "cancel")


def test_the_goal_page_hands_the_same_goal_to_the_planner(world):  # noqa: F811
    world.open()
    link = atlas_core_link.CoreLink(world.client())
    shown = atlas_goal_web.handle("/goal/preview", {"goal": "Plan the trip to see my parents"}, link).decode()
    assert "action='/chat'" in shown and "name='agent' value='1'" in shown and "value='Plan the trip to see my parents'" in shown


def test_the_native_mac_client_can_start_pause_and_resume_a_run():
    """Swift is not compiled here; the source is checked to start an agent run and to use the pause and resume routes."""
    native = Path(__file__).resolve().parents[2] / "native"
    client = native / "shared" / "AtlasCoreShared" / "Sources" / "AtlasMacClient"  # the one Swift client of the Mac and iPhone apps
    assert '"agent-\\(UUID().uuidString)"' in (client / "Contracts.swift").read_text()
    assert "/v1/agent-runs/" in (client / "CoreClient.swift").read_text()
    # 27 Dec 2026 redesign: the chat screen no longer has the agent toggle; the model keeps start, pause and reply.
    model = (native / "macos" / "Sources" / "AtlasMacUI" / "WorkspaceModel.swift").read_text()
    assert "func ask(agent: Bool = false)" in model and "setAgentPaused" in model and "replyToAgentRun" in model
