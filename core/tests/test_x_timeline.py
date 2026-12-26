"""No X credential or network request is used by this test suite."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from atlas_core import x_timeline
from atlas_core.errors import CoreError

ACCOUNT = "123456789012345"
SYNTHETIC = "offline-placeholder-token-never-transmitted"
NOW = datetime(2026, 12, 18, 19, tzinfo=UTC)
POST = {"id": "113", "author_id": ACCOUNT, "created_at": "2026-12-18T18:35:00.000Z", "text": " Public\u200b post "}


def test_the_exact_consumed_approval_allows_one_fixed_request_with_no_pagination():
    calls, permit = [], [(ACCOUNT, 5)]

    def consume(selection, limit):
        return bool(permit) and permit.pop() == (selection, limit)

    def fake(*args):
        calls.append(args)
        return 200, json.dumps({"meta": {"result_count": 1, "next_token": "do-not-read-next-page"}, "data": [POST]}).encode()

    def read():
        return x_timeline.read_authorized_page(ACCOUNT, SYNTHETIC, NOW, start_approved_read=consume, owner_active=lambda: True, transport=fake)

    assert read() == {
        "account": ACCOUNT,
        "limit": 5,
        "more": True,
        "authority": "none",
        "trust": "untrusted",
        "posts": [{"id": "113", "published": POST["created_at"], "text": "Public post", "shortened": False}],
    }
    with pytest.raises(CoreError, match="forbidden"):
        read()
    assert len(calls) == 1
    assert calls[0][0:2] == ("GET", f"https://api.x.com/2/users/{ACCOUNT}/tweets?max_results=5&tweet.fields=author_id,created_at")
    assert calls[0][2]["Authorization"] == f"Bearer {SYNTHETIC}" and calls[0][3] is None


@pytest.mark.parametrize("reason", ["wrong_author", "duplicates", "future", "redirect", "provider_errors", "too_many", "count", "bad_token"])
def test_adapter_fails_closed_for_out_of_scope_or_invalid_provider_data(reason):
    raw = {"meta": {"result_count": 1}, "data": [dict(POST)]}
    token, code = SYNTHETIC, 200
    if reason == "wrong_author":
        raw["data"][0]["author_id"] = "9999"
    elif reason == "duplicates":
        raw["data"] *= 2
        raw["meta"]["result_count"] = 2
    elif reason == "future":
        raw["data"][0]["created_at"] = "2026-12-19T18:35:00Z"
    elif reason == "redirect":
        code = 302
    elif reason == "provider_errors":
        raw["errors"] = [{"message": "provider private details"}]
    elif reason == "too_many":
        raw["data"] *= 6
        raw["meta"]["result_count"] = 6
    elif reason == "count":
        raw["meta"]["result_count"] = 2
    else:
        token += "\r\nUnexpected: injected"
    with pytest.raises(CoreError) as error:
        x_timeline.read_authorized_page(
            ACCOUNT, token, NOW, start_approved_read=lambda *_: True, owner_active=lambda: True, transport=lambda *_: (code, json.dumps(raw).encode())
        )
    assert str(error.value) in {"invalid_request", "network_unavailable"}


def test_adapter_uses_public_tls_only_and_refuses_a_lost_owner_before_provider_headers(monkeypatch):
    active = True

    def fake(method, url, headers, body, *, require_public, before_send):
        nonlocal active
        assert method == "GET" and url.startswith("https://api.x.com/") and require_public is True
        active = False
        assert before_send() is False
        raise OSError("connector_access_ended")

    monkeypatch.setattr(x_timeline, "request", fake)
    with pytest.raises(CoreError, match="forbidden"):
        x_timeline.read_authorized_page(ACCOUNT, SYNTHETIC, NOW, start_approved_read=lambda *_: True, owner_active=lambda: active)


def test_release_x_read_is_off_by_default_and_a_paired_device_cannot_preview(tmp_path):
    from test_first_use_workflow import _api
    from test_operations_api import OpsWorld

    from atlas_core.api import Request
    from atlas_core.identity import sign_request

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        preview = "/v1/interests/x-live/preview"
        call("POST", preview, {"account": ACCOUNT}, status=404)
        raw = json.dumps({"account": ACCOUNT}).encode()
        phone = sign_request(world.device_key, "phone-device-0001", "POST", preview, raw, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", preview, phone, raw)).status == 403
    finally:
        world.close()


def test_signed_metered_x_read_requires_matching_fresh_scope_and_true_explicit_consent(tmp_path):
    from test_first_use_workflow import _api
    from test_operations_api import OpsWorld

    hits = []
    time = [0.0]

    def fake(*args):
        hits.append((args[0], args[1]))
        return 200, json.dumps({"meta": {"result_count": 1}, "data": [POST]}).encode()

    timeline = x_timeline.TimelineSession(transport=fake, timer=lambda: time[0], clock=lambda: NOW)
    world = OpsWorld(tmp_path, x_timeline=timeline)
    core = world.build()
    try:
        call = _api(world, core)
        preview, read = "/v1/interests/x-live/preview", "/v1/interests/x-live/read"
        ticket = call("POST", preview, {"account": ACCOUNT})
        args = {"ticket": ticket["ticket"], "account": ACCOUNT, "bearer": SYNTHETIC, "credit_consent": "up_to_five_metered_post_reads"}
        assert ticket["may_use_credits"] is True and ticket["limit"] == 5 and not hits
        call("POST", read, args | {"credit_consent": "no"}, status=400)
        call("POST", read, args | {"account": "88888"}, status=403)
        assert not hits
        accepted = call("POST", read, args)
        assert len(hits) == 1 and accepted["authority"] == "none" and SYNTHETIC not in repr(accepted)
        call("POST", read, args, status=403)
        rapid = call("POST", preview, {"account": ACCOUNT})
        call("POST", read, args | {"ticket": rapid["ticket"]}, status=429)
        stale = call("POST", preview, {"account": ACCOUNT})
        time[0] += 121
        call("POST", read, args | {"ticket": stale["ticket"]}, status=403)
        assert len(hits) == 1
        assert SYNTHETIC not in repr(core.api._log.__dict__) and not core.tasks.has_queued()
    finally:
        world.close()
