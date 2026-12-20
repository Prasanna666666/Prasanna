"""UC-016 owner-facing page: the local website's /tasks shows each finished task's outcome and the sentence for its next step.
SYNTHETIC tasks in a temporary task store, served over real HTTP on 127.0.0.1."""

from __future__ import annotations

import http.server
import sys
import threading
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_tasks_web as tasks_web  # noqa: E402
import atlas_web  # noqa: E402

from atlas_core.errors import user_error  # noqa: E402
from atlas_core.task_outcome import NEXT_STEP_TEXT  # noqa: E402
from atlas_core.tasks import TaskStore  # noqa: E402
from tests.sentinels import KEY  # noqa: E402

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def make(store: TaskStore, key: str, objective: str, *, to: str | None, reason: str | None = None) -> str:
    request = {"idempotency_key": key, "objective": objective, "source_scope": [], "budget": {"max_seconds": 60, "max_retries": 0}}
    decision = {"decision": "deny", "policy_version": "2026-11-20.1", "reason_code": "no_grant", "permitted_source_types": [], "denied": []}
    record, _ = store.create(request, decision, NOW)
    if to is not None:
        store.transition(record["task_id"], to, NOW, reason=reason, events=[{"type": "error", "error": user_error("task_cancelled", record["task_id"])}])
    return record["task_id"]


@pytest.fixture
def store(tmp_path):
    s = TaskStore(tmp_path / "tasks.db", KEY)
    yield s
    s.close()


class FakeStore:
    """Stands in for a finished task that a real store could only reach through a final answer envelope (not built here)."""

    def __init__(self, row: dict) -> None:
        self.row = row

    @staticmethod
    def merge(real: TaskStore, extra: FakeStore) -> FakeStore:
        merged = FakeStore({})
        merged.real, merged.extra = real, extra
        merged.ids_in = lambda states: [*real.ids_in(states), "task-fake-completed"]
        merged.record = lambda task_id: extra.row if task_id == "task-fake-completed" else real.record(task_id)
        return merged


def test_with_no_store_the_page_says_so_and_shows_no_task():
    page = tasks_web.tasks_page(None).decode()
    assert "No task store is connected" in page
    assert "<li>" not in page


def test_a_finished_task_shows_its_outcome_and_the_sentence_for_its_next_step_and_never_the_objective(store):
    make(store, "key-00000001", "<script>private question</script>", to="failed", reason="denied")
    make(store, "key-00000003", "still going", to=None)  # not finished: not listed
    completed = FakeStore({"state": "completed", "terminal_reason": None, "updated_at": "2026-12-20T09:00:00+00:00"})
    page = tasks_web.tasks_page(FakeStore.merge(store, completed)).decode()
    assert "Blocked" in page and NEXT_STEP_TEXT["regrant_source"] in page
    assert "Completed" in page and NEXT_STEP_TEXT["none"] in page
    assert "still going" not in page and "private question" not in page and "<script>" not in page
    assert page.count("<li>") == 2


def test_every_outcome_has_a_label_and_the_page_lists_none_when_nothing_is_finished(store):
    assert set(tasks_web.OUTCOME_LABEL) == set(tasks_web.OUTCOMES)
    make(store, "key-00000004", "running", to=None)
    assert "No finished tasks yet" in tasks_web.tasks_page(store).decode()


def test_the_tasks_route_is_served_over_http_only_after_sign_in(tmp_path, store):
    make(store, "key-00000005", "x", to="failed", reason="model_unavailable")
    site = atlas_web.Site(tmp_path / "docs", save_topics=False)
    site.tasks = store
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with pytest.raises(urllib.error.HTTPError) as refused:
            OPENER.open(f"{base}/tasks", timeout=5)
        assert refused.value.code == 403
        signed = OPENER.open(urllib.request.Request(f"{base}/tasks", headers={"Cookie": f"atlas_token={site.token}", "Host": "127.0.0.1"}), timeout=5)
        body = signed.read().decode()
        assert "Unavailable" in body and NEXT_STEP_TEXT["retry_later"] in body
    finally:
        server.shutdown()
        server.server_close()
