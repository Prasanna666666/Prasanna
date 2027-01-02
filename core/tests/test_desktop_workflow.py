"""DSK-02: a natural-language request operates only an owner-chosen window of a local app, in a visible, revocable session, with approval for
each exact step. A real Core and website link; a scripted model and a synthetic editor stand in for the installed model and macOS."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web as chat_web
import atlas_core_link
import atlas_desktop_web
from test_agent_run import AgentWorld, ask, states

from atlas_core.contracts import validate
from atlas_core.desktop_bridge import DesktopError
from atlas_core.mlx_runtime import build_prompt

EDITOR = {"app": "Editor", "title": "Draft"}
OTHER = {"app": "Bank", "title": "Accounts"}
ASK = "Write the line Call the plumber into my editor draft"
TYPE = {"tool": "desktop.type", "payload": {"app": "Editor", "window": "Draft", "text": "Call the plumber"}}


class Editor:
    """A synthetic local editor: the driver DSK-02 types into."""

    def __init__(self) -> None:
        self.text: list[str] = []
        self.refuse: str | None = None

    def click(self, app: str, window: str, button: str) -> None:
        self.text.append(f"[{button}]")

    def type(self, app: str, window: str, text: str) -> None:
        if self.refuse:
            raise DesktopError(self.refuse)
        self.text.append(text)


@pytest.fixture
def desk(tmp_path):
    editor = Editor()
    world = AgentWorld(tmp_path)
    world.extra = {"desktop_driver": editor, "desktop_lister": lambda: [EDITOR, OTHER]}
    core = world.open()
    prompts: list[str] = []
    world.script(core, [TYPE])
    scripted = core.service._model.generate

    def generate(token, context, now):
        if context.purpose == "agent_plan":
            prompts.append(build_prompt(context))
        return scripted(token, context, now)

    core.service._model.generate = generate
    yield world, core, editor, prompts
    world.close()


def turn_on(link, window=EDITOR):
    form = {"action": "enable", "w0": f'["{window["app"]}", "{window["title"]}"]', "ttl": "300"}
    assert atlas_desktop_web.change(link, form) == ""


def shown(link) -> str:
    return atlas_desktop_web.page(link).decode()


def run(world, core):
    link, task_id = ask(world, ASK)
    core.service.run(task_id)
    return link, task_id


def approve(link, task_id):
    approval = link.task(task_id, "specialists")["steps"][0]["approval_id"]
    review = link.pending_draft(approval)
    link.decide_pending(approval, atlas_core_link.draft_digest(review), approve=True)
    return review


def test_a_plain_request_types_into_the_chosen_window_only_after_approval_and_shows_the_result(desk):
    world, core, editor, prompts = desk
    link = atlas_core_link.CoreLink(world.client())
    assert "Off. Nothing is read or operated." in shown(link) and "Editor: Draft" in shown(link)
    turn_on(link)
    link, task_id = run(world, core)
    assert 'Desktop windows the owner allows: [{"app": "Editor", "window": "Draft"}]' in prompts[0] and "Bank" not in prompts[0]
    assert states(link, task_id) == [("desktop.type", "held")] and editor.text == []
    assert "Type in an app: waiting for your approval" in chat_web.block(link, task_id, page="/home")
    assert approve(link, task_id)["outcome"]["exact_payload"] == TYPE["payload"]
    assert editor.text == ["Call the plumber"] and states(link, task_id) == [("desktop.type", "done")]
    assert "type in Editor: Draft: done" in shown(link)
    validate("SpecialistReceipt", link.task(task_id, "specialists"), "1.1")


def test_with_the_session_off_nothing_is_drafted_and_the_failure_is_explicit(desk):
    world, core, editor, prompts = desk
    link, task_id = run(world, core)
    assert "Desktop windows" not in prompts[0]
    assert states(link, task_id) == [("desktop.type", "failed")] and editor.text == []
    assert link.fetch("/v1/actions/pending")["items"] == []
    assert "not run: the session was not on for that window" in shown(link)


@pytest.mark.parametrize("action", ["pause", "stop"])
def test_pausing_or_stopping_after_the_request_keeps_the_approved_step_from_running(desk, action):
    world, core, editor, _ = desk
    link = atlas_core_link.CoreLink(world.client())
    turn_on(link)
    link, task_id = run(world, core)
    assert atlas_desktop_web.change(link, {"action": action}) == ""
    assert ("Paused. You have control" if action == "pause" else "Off. Nothing") in shown(link)
    approve(link, task_id)
    assert editor.text == [] and states(link, task_id) == [("desktop.type", "failed")]  # approved, not run, never shown as done


def test_resume_gives_the_session_back_and_a_missing_permission_is_said_plainly(desk):
    world, core, editor, _ = desk
    link = atlas_core_link.CoreLink(world.client())
    turn_on(link)
    atlas_desktop_web.change(link, {"action": "pause"})
    atlas_desktop_web.change(link, {"action": "resume"})
    assert "<p>On." in shown(link)
    editor.refuse = "permission_needed"
    link, task_id = run(world, core)
    approve(link, task_id)
    assert editor.text == [] and states(link, task_id) == [("desktop.type", "failed")]
    assert "macOS permission is needed" in shown(link)


def test_a_paired_device_cannot_pause_or_resume_and_extra_fields_are_refused(desk):
    world, _, _, _ = desk
    link = atlas_core_link.CoreLink(world.client())
    turn_on(link)
    for client, body in ((world.device(), {"action": "pause"}), (world.client(), {"action": "pause", "ttl_seconds": 5})):
        with pytest.raises(Exception, match=r".") as refused:
            client.post_json("/v1/desktop/session", body)
        assert refused.value.code in {"forbidden", "invalid_request"}
    assert link.fetch("/v1/desktop/session")["state"] == "on"


def test_the_native_client_names_the_session_routes_and_controls():
    """The Mac client is Swift and is not compiled here; its source is checked to use the same session routes and actions."""
    native = Path(__file__).resolve().parents[2] / "native"
    shared = native / "shared" / "AtlasCoreShared" / "Sources"
    macos = native / "macos" / "Sources"
    client = (shared / "AtlasMacClient" / "CoreClient.swift").read_text()
    model = (macos / "AtlasMacUI" / "WorkspaceModel.swift").read_text()
    contracts = (shared / "AtlasMacClient" / "Contracts.swift").read_text()
    assert '"/v1/desktop/session"' in client and '"/v1/desktop/windows"' in client and '["pause", "resume", "stop"]' in client
    # 27 Dec 2026 redesign: no screen calls the desktop controls yet; the model keeps them and the contract carries the steps.
    assert "func changeDesktop(_ action: String)" in model and "desktop = try await core.changeDesktop(action)" in model
    assert "public let steps: [Step]" in contracts
