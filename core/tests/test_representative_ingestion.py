"""Portable synthetic representative-size acceptance: a real signed Ask yields before the next background item."""

from __future__ import annotations

import base64
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

from conftest import request
from test_first_use_workflow import CLIENT, QUESTION, SETUP_CODE, _api, _workflow_world

from atlas_core.mail import InMemoryMailbox

MAIL_COUNT = 26_000
DOC_COUNT = 1_400
GIB = 1024**3


def test_foreground_signed_ask_completes_during_a_representative_mail_and_document_backlog(tmp_path, monkeypatch):
    world = _workflow_world(tmp_path)
    primary_mail = next(iter(world.mailbox.messages.values()))
    primary_doc = world.docs / "larkspur-revised-invoice.txt"
    for path in world.docs.glob("*"):
        if path != primary_doc:
            path.unlink()  # Fixture files only; this is an isolated test directory.
    for index in range(DOC_COUNT - 1):
        (world.docs / f"reference-{index:04}.txt").write_text(f"Synthetic background document {index}.", encoding="utf-8")
    world.mailbox = InMemoryMailbox(
        [
            primary_mail,
            *(
                {
                    "message_id": f"background-{index:05}@example.invalid",
                    "sender": "synthetic@example.invalid",
                    "date": "2026-03-01T10:00:00+00:00",
                    "subject": f"Background receipt {index}",
                    "body": "Synthetic disposable receipt.",
                }
                for index in range(MAIL_COUNT - 1)
            ),
        ],
        order="as_given",
    )
    try:
        core = world.build()
        monkeypatch.setattr(core.config, "disk_usage", lambda _: (100 * GIB, 10 * GIB, 90 * GIB))
        signed = _api(world, core)
        public = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        signed("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        for source in ("mail", "documents"):
            world.os.set(source, "granted")
        signed("POST", "/v1/consent", {"sources": ["mail", "documents"]}, status=201)
        signed("POST", "/v1/index/run", {})  # PRD-Q05: the owner's explicit "Index now" opt-in
        docs, mail = core.indexes["documents"], core.indexes["mail"]
        begun = monotonic()
        docs.scan()
        mail.scan()
        assert docs.coverage()["total"] == DOC_COUNT
        assert mail.coverage()["total"] == MAIL_COUNT and mail.coverage()["scan_complete"]
        assert mail.run(1)["indexed_now"] == 1
        # Warm the document index so the known citation is already available.
        while docs.run(100)["pending"]:
            pass
        assert docs.coverage()["searched"] == DOC_COUNT
        task = None
        index_one = mail._index_one

        def submit_during_mail_item(message_id):
            nonlocal task
            index_one(message_id)
            if task is None:
                task = signed("POST", "/v1/tasks", request(scope=["mail", "documents"], objective=QUESTION), status=201)["task_id"]

        monkeypatch.setattr(mail, "_index_one", submit_during_mail_item)
        before_reads = world.mailbox.reads
        core._index_slice()
        assert task is not None and world.mailbox.reads == before_reads + 1
        pending_at_yield = mail.coverage()["pending"]
        assert pending_at_yield > MAIL_COUNT - 10
        ask_started = monotonic()
        core._task_round()
        foreground_seconds = monotonic() - ask_started
        assert mail.coverage()["pending"] == pending_at_yield  # foreground work ran before another ingestion item
        answer = signed("GET", f"/v1/tasks/{task}/answer")
        assert "460.00" in answer["answer"] and "495.00" in answer["answer"]
        exact = [signed("GET", f"/v1/tasks/{task}/citations/{i}") for i in range(len(answer["citations"]))]
        assert {c["evidence"]["source_type"] for c in exact} == {"mail", "documents"}
        assert all(c["why"]["checked"] for c in exact)
        blocked_read, release_read = Event(), Event()

        def blocked_background_item(message_id):
            blocked_read.set()
            assert release_read.wait(10)
            index_one(message_id)

        monkeypatch.setattr(mail, "_index_one", blocked_background_item)
        with ThreadPoolExecutor(max_workers=1) as background:
            running = background.submit(core._index_slice)
            try:
                assert blocked_read.wait(5)
                queued = signed("POST", "/v1/tasks", request(scope=["mail", "documents"], objective=QUESTION, key="load-concurrent"), status=201)
                core._task_round()
                other = signed("GET", f"/v1/tasks/{queued['task_id']}/answer")
                assert other["citations"] == answer["citations"] and not running.done()
            finally:
                release_read.set()
            running.result(timeout=10)
        remaining_before_restart = mail.coverage()["pending"]
        assert remaining_before_restart < pending_at_yield and world.mailbox.attachment_reads == 0
        assert core.close()
        core = world.build()
        monkeypatch.setattr(core.config, "disk_usage", lambda _: (100 * GIB, 10 * GIB, 90 * GIB))
        signed = _api(world, core)
        mail = core.indexes["mail"]
        assert mail.coverage()["pending"] == remaining_before_restart
        assert signed("GET", f"/v1/tasks/{task}/answer")["citations"] == answer["citations"]

        # Critical pressure pauses ingestion and serves a terminal model refusal, never a misleading answer.
        core._host_pressure = "critical"
        core._index_slice()
        assert mail.coverage()["pending"] == remaining_before_restart
        assert mail.coverage()["paused"] == "memory_pressure"
        next_task = signed("POST", "/v1/tasks", request(scope=["mail", "documents"], objective=QUESTION, key="load-critical"), status=201)
        core._task_round()
        assert signed("GET", f"/v1/tasks/{next_task['task_id']}")["state"] == "failed"
        assert signed("GET", f"/v1/tasks/{next_task['task_id']}/answer", status=409)["code"] == "conflict"
        core._host_pressure = "normal"
        core._index_slice()
        assert mail.coverage()["pending"] < remaining_before_restart

        if os.environ.get("ATLAS_COMPLETE_REPRESENTATIVE_LOAD") == "1":
            while mail.run(250)["pending"]:
                pass
            remaining = mail.coverage()
            assert remaining["complete"] and remaining["searched"] == MAIL_COUNT and not remaining["failed"]
        print(f"representative synthetic ingestion {monotonic() - begun:.3f}s; foreground answer compute {foreground_seconds:.3f}s")
    finally:
        world.close()
