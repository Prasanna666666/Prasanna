"""PRD-P04: chat, voice, dashboard, notifications, approvals and history share one context and one owner identity.

A typed ask and a reviewed spoken ask go through the same signed task path as the same owner, and both appear in the owner's one history;
the dashboard (briefing), notifications and consent history answer the same owner identity; a device that is not the enrolled owner gets
none of them; and an approval is bound to the owner's exact action, once."""

from __future__ import annotations

import base64
import json

from conftest import request
from test_app import World
from test_first_use_workflow import CLIENT, SETUP_CODE

from atlas_core.actions import ActionGateway, ActionSpec
from atlas_core.api import Request
from atlas_core.identity import H_VERSION, sign_request
from atlas_core.speech import SpeechInput, typed, usable

OTHER = "client-other-0002"


class OnDevice:
    on_device = True

    def transcribe(self, audio):
        return [{"text": "when is the synthetic boiler service", "confidence": 0.9}, {"text": "due", "confidence": 0.95}]


def _world(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    core = world.build()

    def call(method, route, body=None, *, client=CLIENT):
        data = b"" if body is None else json.dumps(body).encode()
        headers = sign_request(world.key, client, method, route, data, world.clock(), version="1.1")
        reply = core.api.handle(Request(method, route, headers, data))
        return reply.status, json.loads(reply.body)

    public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
    body = json.dumps({"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}).encode()
    assert core.api.handle(Request("POST", "/v1/enrol", {H_VERSION: "1.1"}, body)).status == 201
    world.enable(core, "documents")
    return world, core, call


def test_typed_and_spoken_asks_share_one_owner_history(tmp_path):
    world, _core, call = _world(tmp_path)
    try:
        chat = usable(typed("When is the synthetic boiler service due?"))
        speech = SpeechInput(OnDevice())
        draft = speech.listen(b"\x00" * 64)
        spoken = usable(speech.review(draft["draft_id"]))
        ids = []
        for n, objective in enumerate((chat, spoken)):
            status, task = call("POST", "/v1/tasks", request(scope=["documents"], objective=objective, key=f"shared-ctx-000{n}"))
            assert status == 201
            ids.append(task["task_id"])
        status, found = call("POST", "/v1/conversations/search", {"query": "synthetic boiler service", "view": "active"})
        assert status == 200 and set(ids) <= {item["task_id"] for item in found["items"]}
    finally:
        world.close()


def test_dashboard_notifications_and_history_answer_only_the_enrolled_owner(tmp_path):
    world, _core, call = _world(tmp_path)
    try:
        for method, route, body in [
            ("GET", "/v1/briefing", None),
            ("GET", "/v1/notifications", None),
            ("GET", "/v1/consent/history", None),
            ("POST", "/v1/conversations/search", {"query": "anything", "view": "active"}),
        ]:
            assert call(method, route, body)[0] == 200, route
            assert call(method, route, body, client=OTHER)[0] in {401, 403}, route
    finally:
        world.close()


def test_an_approval_belongs_to_the_owners_exact_action_once():
    gateway = ActionGateway()
    sent = []
    gateway.register(ActionSpec("mail.send", frozenset({"external_send"}), lambda p: sent.append(p) or {"sent": True}))
    first = gateway.propose("mail.send", {"to": "a@example.invalid"}, origin="owner_request", idempotency_key="ap1")
    assert not gateway.grant(first.approval_id, by_owner=False)  # only the owner's own client path grants
    assert gateway.grant(first.approval_id, by_owner=True)
    assert (
        gateway.propose("mail.send", {"to": "b@example.invalid"}, origin="owner_request", idempotency_key="ap2", approval_id=first.approval_id).status != "done"
    )
    assert (
        gateway.propose("mail.send", {"to": "a@example.invalid"}, origin="owner_request", idempotency_key="ap1", approval_id=first.approval_id).status == "done"
    )
    assert sent == [{"to": "a@example.invalid"}]
