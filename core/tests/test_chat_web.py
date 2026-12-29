"""The home chat: a question becomes one Core task; the page refreshes until it ends; the answer or the found passages are shown,
everything escaped; a task id that is not in the expected shape never reaches the Core."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link


class FakeClient:
    def __init__(self, replies):
        self.replies = replies
        self.gets = []
        self.posts = []

    def get(self, path):
        self.gets.append(path)
        return self.replies.get(path)

    def post_json(self, path, body):
        self.posts.append((path, body))
        return self.replies.get("POST " + path)

    def stream_window(self, task_id, after=0, window=1.0):  # no events unless a test sets them
        return []


def link(replies):
    client = FakeClient(replies)
    return atlas_core_link.CoreLink(client), client


def test_a_question_becomes_one_task_with_the_owner_sources_and_a_budget():
    core, client = link({"POST /v1/tasks": {"task_id": "task-abc12345", "state": "queued"}})
    task_id = atlas_chat_web.start(core, "  what did the boiler repair cost?  ")
    assert task_id == "task-abc12345"
    path, body = client.posts[0]
    assert path == "/v1/tasks" and body["objective"] == "what did the boiler repair cost?"
    assert body["source_scope"] == atlas_chat_web.SOURCES and body["budget"] == {"max_seconds": atlas_chat_web.ASK_SECONDS, "max_retries": 1}
    assert len(body["idempotency_key"]) == 32


def test_an_empty_question_or_a_refused_one_starts_nothing():
    core, client = link({})
    assert atlas_chat_web.start(core, "   ") is None and client.posts == []
    assert atlas_chat_web.start(core, "lease") is None  # the Core did not answer


def test_a_running_task_offers_a_refresh_link_and_never_reloads_the_page():
    core, _ = link({"/v1/tasks/task-abc12345": {"task_id": "task-abc12345", "state": "running"}})
    out = atlas_chat_web.block(core, "task-abc12345", page="/?task=task-abc12345")
    assert "<meta http-equiv" not in out and "location.reload" not in out and "id='answer-live'" in out and "Thinking" in out


def test_a_finished_task_shows_the_answer_with_its_citations_escaped():
    core, _ = link(
        {
            "/v1/tasks/task-abc12345": {"task_id": "task-abc12345", "state": "completed"},
            "/v1/tasks/task-abc12345/answer": {
                "answer": "The repair cost <£120>.",
                "citations": [{"evidence": {"source_id": "doc-1"}, "quote": "Repair: £120"}],
            },
        }
    )
    out = atlas_chat_web.block(core, "task-abc12345", page="/?task=task-abc12345")
    assert "The repair cost &lt;£120&gt;." in out and "Repair: £120" in out and "refresh" not in out


def test_finished_chat_offers_explicit_feedback_without_exposing_task_content():
    core, _ = link(
        {
            "/v1/tasks/task-abc12345": {"task_id": "task-abc12345", "state": "completed"},
            "/v1/tasks/task-abc12345/answer": {
                "answer": "The answer.",
                "model": {"model_id": "local-model-27b", "role": "answer"},
                "citations": [],
            },
        }
    )
    out = atlas_chat_web.block(core, "task-abc12345", page="/?task=task-abc12345")
    assert "Was this answer useful?" in out
    assert "value='helpful'" in out and "value='unhelpful'" in out and "value='corrected'" in out
    assert "local-model-27b" in out


def test_temporary_chat_does_not_offer_persistent_learning_feedback():
    core, _ = link(
        {
            "/v1/tasks/task-abc12345": {"task_id": "task-abc12345", "state": "completed", "temporary": True},
            "/v1/tasks/task-abc12345/answer": {"answer": "Temporary answer.", "model": {"model_id": "local-model", "role": "answer"}, "citations": []},
        }
    )
    out = atlas_chat_web.block(core, "task-abc12345", page="/?task=task-abc12345")
    assert "Was this answer useful?" not in out


def test_learning_feedback_is_bound_to_the_actual_answer_strategy_and_valid_signal():
    core, client = link(
        {
            "/v1/tasks/task-abc12345": {"task_id": "task-abc12345", "state": "completed"},
            "/v1/tasks/task-abc12345/answer": {"answer": "Answer", "model": {"model_id": "Local Model 27B"}},
            "POST /v1/learning/feedback": {"event_id": "learn-test", "recorded_at": "now"},
        }
    )
    assert atlas_chat_web.submit_learning_feedback(core, {"task": "task-abc12345", "strategy": "local-model-27b", "signal": "helpful"})
    assert client.posts[-1] == (
        "/v1/learning/feedback",
        {"workflow": "chat", "strategy": "local-model-27b", "signal": "helpful"},
    )
    before = len(client.posts)
    assert not atlas_chat_web.submit_learning_feedback(core, {"task": "task-abc12345", "strategy": "other-model", "signal": "helpful"})
    assert not atlas_chat_web.submit_learning_feedback(core, {"task": "task-abc12345", "strategy": "local-model-27b", "signal": "unknown"})
    assert len(client.posts) == before


def test_learning_recommendation_requires_owner_approval_and_rechecks_current_model_eligibility():
    core, client = link(
        {
            "/v1/learning/recommendation?workflow=chat": {
                "recommendation": {
                    "recommended_strategy": "local-model-a",
                    "compared_with": "local-model-b",
                    "observations": 12,
                    "confidence_floor": 0.42,
                    "advisory_only": True,
                    "requires_owner_approval": True,
                }
            },
            "/v1/model-choice": {"eligible": [{"model_id": "local-model-a"}]},
            "POST /v1/model-choice": {"choice": "local-model-a"},
        }
    )
    out = atlas_chat_web.learning_insight_block(core, "task-abc12345")
    assert "Use this model" in out
    assert atlas_chat_web.apply_learning_recommendation(
        core, {"task": "task-abc12345", "strategy": "local-model-a"}
    )
    assert client.posts[-1] == ("/v1/model-choice", {"choice": "local-model-a"})

    before = len(client.posts)
    assert not atlas_chat_web.apply_learning_recommendation(
        core, {"task": "task-abc12345", "strategy": "local-model-b"}
    )
    assert len(client.posts) == before


def test_learning_recommendation_is_only_shown_when_core_returns_evidence():
    core, _ = link(
        {
            "/v1/learning/recommendation?workflow=chat": {
                "recommendation": {
                    "recommended_strategy": "local-model-a",
                    "compared_with": "local-model-b",
                    "observations": 12,
                    "confidence_floor": 0.42,
                    "advisory_only": True,
                    "requires_owner_approval": True,
                }
            }
        }
    )
    out = atlas_chat_web.learning_insight_block(core)
    assert "What Atlas is learning" in out
    assert "local-model-a" in out and "12 observations" in out and "42%" in out
    assert "not an automatic change" in out


def test_without_a_model_the_found_passages_are_shown_and_labelled():
    core, _ = link(
        {
            "/v1/tasks/task-abc12345": {"task_id": "task-abc12345", "state": "failed", "terminal_reason": "model_unavailable"},
            "/v1/tasks/task-abc12345/found": {
                "answer_written": False,
                "reason": "model_unavailable",
                "state": "results",
                "results": [{"source_type": "documents", "title": "Boiler invoice", "excerpt": "Repair: £120"}],
                "coverage": [],
            },
        }
    )
    out = atlas_chat_web.block(core, "task-abc12345", page="/?task=task-abc12345")
    assert "Boiler invoice" in out and "Repair: £120" in out


def test_a_task_id_outside_the_allowed_shape_never_reaches_the_core():
    core, client = link({})
    assert core.task("../../v1/consent", "") is None
    assert core.task("task-abc12345", "secrets") is None
    assert client.gets == []


class _LockWatchedDict(dict):
    """Records every write or eviction made while the module lock is not held."""

    def __init__(self, lock, items=()):
        super().__init__(items)
        self.lock, self.unlocked = lock, []

    def _check(self, action):
        if not self.lock.locked():
            self.unlocked.append(action)

    def __setitem__(self, key, value):
        self._check("set")
        super().__setitem__(key, value)

    def __delitem__(self, key):
        self._check("del")
        super().__delitem__(key)

    def pop(self, key, *default):
        self._check("pop")
        return super().pop(key, *default)


def test_turn_eviction_and_insert_hold_the_turns_lock(monkeypatch):
    """F12: request threads share _TURNS; eviction and insert must happen under _TURNS_LOCK so two requests cannot evict the same key."""
    full = {f"task-old{i:05d}": ("q", "") for i in range(atlas_chat_web.TURNS_KEPT)}
    watched = _LockWatchedDict(atlas_chat_web._TURNS_LOCK, full)
    monkeypatch.setattr(atlas_chat_web, "_TURNS", watched)
    core, _ = link({"POST /v1/tasks": {"task_id": "task-new00001"}})
    assert atlas_chat_web.start(core, "what is new?") == "task-new00001"
    assert watched.unlocked == []
    assert len(watched) == atlas_chat_web.TURNS_KEPT and "task-new00001" in watched
