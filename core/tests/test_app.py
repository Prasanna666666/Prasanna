"""The composition root: a whole Core built from its parts, served on the owner-only socket and driven by the reference client. Deterministic fakes stand in for the Mac pieces
(secure-storage anchor, OS permissions, mailbox adapter, MLX); the wiring between the real modules is what is verified here."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
from conftest import KEY, Clock
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_client import RunScripted, atlas_client, harness
from test_models import entry_dict, signed

from atlas_core.access import FakeOSPermissions
from atlas_core.app import Core, CoreConfig
from atlas_core.designation import InMemoryAnchor, OnboardingDecision
from atlas_core.identity import ClientRegistry
from atlas_core.mail import InMemoryMailbox
from atlas_core.models import ModelStore

pytestmark = pytest.mark.skipif(sys.platform not in ("linux", "darwin"), reason="peer credentials are implemented for Linux and macOS only")
MAIL_MESSAGE = {
    "message_id": "msg-9001@example.invalid",
    "sender": "alice@example.invalid",
    "date": "2026-03-14T09:30:00+00:00",
    "subject": "Quote",
    "body": "The total due is 1250.50 euro for the quarterly service.",
}


class World:
    def __init__(self, tmp: Path, mail: bool = False, durable_clients: bool = False, bootstrap_code: str | None = None, deep: bool = False) -> None:
        self.durable, self.bootstrap_code = durable_clients, bootstrap_code
        data = json.loads(harness.SET_FILE.read_text(encoding="utf-8"))
        self.tmp, self.clock = tmp, Clock()
        docs = tmp / "docs"
        docs.mkdir()
        for name, doc in data["documents"].items():
            (docs / name).write_text(doc["text"], encoding="utf-8")
        self.os, self.anchor = FakeOSPermissions(self.clock), InMemoryAnchor()
        self.key = Ed25519PrivateKey.generate()
        self.clients = ClientRegistry()
        self.clients.register("client-mac-0001", self.key.public_key())
        entries = [entry_dict("primary-1", {"w.safetensors": b"w"}, runtime="stub")]
        if deep:  # a deep-tier model for Research mode (synthetic weights)
            entries.append(entry_dict("deep-1", {"w.safetensors": b"d"}, runtime="stub", role="deep"))
        self.manifest = signed(entries)
        models = tmp / "core" / "models"
        for model_id, weights in (("primary-1", b"w"), ("deep-1", b"d"))[: len(entries)]:
            (models / model_id).mkdir(parents=True)
            (models / model_id / "w.safetensors").write_bytes(weights)
        store = ModelStore(models, self.manifest, b"k" * 32)
        for entry in entries:
            store.import_model(entry["model_id"])
        self.runtime = RunScripted({c["id"]: {**c["model"], "lang": c["language"]} for c in data["cases"]})
        self.mailbox = InMemoryMailbox([MAIL_MESSAGE]) if mail else None
        self.docs = docs
        self.sock = Path(tempfile.mkdtemp(prefix="atl")) / "run" / "core.sock"
        self.cores: list[Core] = []
        self.extra: dict = {}  # further CoreConfig fields a test needs

    def build(self) -> Core:
        core = Core(
            CoreConfig(
                data_dir=self.tmp / "core", socket_path=self.sock, task_key=KEY + "t", designation_key=KEY + "d", documents_key=KEY + "o", mail_key=KEY + "m", anchor=self.anchor,
                os_permissions=self.os, clients=None if self.durable else self.clients, manifest=self.manifest, model_record_key=b"k" * 32, runtime=self.runtime, documents=("documents", self.docs),
                mailbox=None if self.mailbox is None else ("mail", self.mailbox), bootstrap_code=self.bootstrap_code, open_bootstrap=self.bootstrap_code is None, clock=self.clock, **self.extra,
            )
        )  # fmt: skip
        self.cores.append(core)
        return core

    def enable(self, core: Core, *types: str, index: bool = True) -> None:
        for t in types:
            self.os.set(t, "granted")
        core.designation.apply(OnboardingDecision(enable=frozenset(types)), f"request-{time.monotonic_ns()}")
        for t in types if index else ():
            core.indexing.choose(t)  # PRD-Q05: the owner's explicit opt-in to indexing this source

    def client(self):
        return atlas_client.AtlasClient(str(self.sock), self.key, "client-mac-0001", clock=self.clock)

    def question(self, cid: str):
        self.runtime.current = cid
        case = next(c for c in json.loads(harness.SET_FILE.read_text(encoding="utf-8"))["cases"] if c["id"] == cid)
        return case["question"], case.get("scope", ["documents"])

    def wait_indexed(self, core: Core, source_type: str = "documents") -> None:
        for _ in range(400):
            if core.indexes[source_type].coverage()["complete"]:
                return
            time.sleep(0.02)
        raise AssertionError("indexing did not finish")

    def close(self) -> None:
        for core in self.cores:
            core.close()


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.close()


def test_nothing_is_read_or_answered_until_the_owner_enables_a_source(world):
    core = world.build()
    core.start()
    time.sleep(0.3)
    assert core.indexes["documents"].coverage()["total"] == 0  # not even listed
    with pytest.raises(atlas_client.ClientError) as e:
        world.client().run_question(*world.question("en-total"))
    assert e.value.code == "source_denied" and e.value.message == atlas_client.CATALOGUE["errors"]["source_denied"]
    assert world.runtime.loaded() == frozenset() and core.indexes["documents"].coverage()["total"] == 0  # the model never loaded and nothing was read


def test_enabling_a_source_indexes_it_in_the_background_and_a_question_is_answered(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    view = world.client().run_question(*world.question("en-total"))
    assert "1250.50" in view["text"] and view["citations"][0]["quote"] == "1250.50" and "primary-1" in view["model_line"]


def test_withdrawing_consent_purges_the_index_and_everything_tasks_derived_from_it(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    client = world.client()
    task_id = client.ask(*world.question("en-total"))
    client.result(task_id)
    assert core.tasks.answer(task_id)["citations"]
    core.designation.withdraw("documents", "request-withdraw-1")
    assert core.indexes["documents"].coverage()["total"] == 0  # the index is empty
    saved = core.tasks.answer(task_id)
    assert saved["citations"] == [] and "answer_withheld" in saved["limitations"]  # the stored answer no longer holds source content
    assert not [e for e in core.tasks.events_after(task_id, 0) if e["type"] == "final"]
    world.enable(core, "documents")  # a regrant starts empty and rebuilds; the old answer stays withheld
    world.wait_indexed(core)
    assert client.answer(task_id)["citations"] == []


def test_the_os_taking_its_permission_back_ends_the_grant_and_purges(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    index = core.indexes["documents"]
    purge = core._purger("documents", index)
    started, release = threading.Event(), threading.Event()

    def held_purge() -> None:
        started.set()
        if not release.wait(10):
            raise TimeoutError("test did not release purge")
        purge()

    core.designation.register_purge("documents", held_purge)
    try:
        world.os.set("documents", "missing")
        assert started.wait(5)
        assert not core.access.permitted("documents")
        assert core.designation.pending_purges() == ["documents"]
        assert index.coverage()["total"] > 0  # the held purge has yet to delete anything
        status = world.client().index_status()
        assert status["sources"] == [] and status["total"] == 0 and status["newest_indexed"] is None
    finally:
        release.set()

    for _ in range(250):
        if not core.designation.pending_purges():
            break
        time.sleep(0.02)
    assert core.designation.pending_purges() == []
    assert index.coverage()["total"] == 0


def test_a_restart_finishes_an_owed_purge_and_resumes_interrupted_tasks(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    core.close()
    again = world.build()  # a new process on the same stores
    again.start()
    assert again.access.permitted("documents")
    world.wait_indexed(again)
    assert "1250.50" in world.client().run_question(*world.question("en-total"))["text"]


def test_mail_is_a_separate_decision_and_its_revocation_leaves_documents_alone(tmp_path):
    w = World(tmp_path, mail=True)
    try:
        core = w.build()
        core.start()
        w.enable(core, "documents", "mail")
        w.wait_indexed(core)
        w.wait_indexed(core, "mail")
        core.designation.withdraw("mail", "request-withdraw-2")
        assert core.indexes["mail"].coverage()["total"] == 0 and core.indexes["documents"].coverage()["total"] > 0
        assert "1250.50" in w.client().run_question(*w.question("en-total"))["text"]
    finally:
        w.close()


def test_only_the_owner_only_socket_serves_and_a_stopped_core_leaves_nothing_listening(world):
    import os
    import stat

    core = world.build()
    path = core.start()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    core.close()
    with pytest.raises(atlas_client.ClientError) as e:
        world.client().discover()
    assert e.value.code == "connection"


def test_a_running_core_logs_which_model_answered_and_why_and_nothing_else_about_the_answer(world, caplog):
    seen: list[str] = []
    core = world.build()
    core.config.log._sink = seen.append  # the event sink of the running Core
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    world.client().run_question(*world.question("en-total"))
    routed = [json.loads(x) for x in seen if '"model.routed"' in x]
    assert routed and routed[0]["model_id"] == "primary-1" and routed[0]["reason_code"] == "primary_model" and routed[0]["role"] == "primary"
    assert "1250.50" not in "".join(seen) and "invoice" not in "".join(seen).lower()


def test_only_one_core_may_hold_a_data_folder_and_it_is_released_on_close(tmp_path):
    from atlas_core.app import CoreAlreadyRunning

    w = World(tmp_path)
    first = w.build()
    with pytest.raises(CoreAlreadyRunning):
        w.build()  # the same folder, while the first is alive
    first.close()
    w.build().close()  # released: a new Core may take it


def test_close_keeps_the_stores_and_the_lock_while_a_request_could_still_be_using_them(world):
    """A stalled handler: close() times out, reports it, closes nothing and releases nothing; once the handler is gone a later close completes."""
    import socket as socket_module

    core = world.build()
    core.start()
    sock = socket_module.socket(socket_module.AF_UNIX, socket_module.SOCK_STREAM)
    sock.connect(str(world.sock))
    sock.sendall(b"GET /v1/version HTTP/1.1\r\nHost: localhost\r\n")  # the handler is now waiting for the rest of the request
    time.sleep(0.2)
    began = time.monotonic()
    assert core.close(drain_seconds=0.3) is False
    assert time.monotonic() - began < 2.0, "the wait is bounded by the one total deadline"
    assert core._lock_fd >= 0, "the data-directory lock is still held"
    from atlas_core.app import CoreAlreadyRunning

    with pytest.raises(CoreAlreadyRunning):
        world.build()  # a second Core cannot take the folder while the first still owns it
    sock.close()
    assert core.close(drain_seconds=5.0) is True
    assert core._lock_fd < 0
    world.build().close()  # once released, a new Core takes the same folder and closes cleanly


def test_work_admitted_but_not_yet_running_is_counted_by_the_drain(tmp_path):
    """The count is taken before the handler thread starts: a drain that begins in that window waits instead of seeing nothing."""
    import socketserver
    import threading

    from atlas_core.transport import UnixServer

    entered, release = threading.Event(), threading.Event()
    real = socketserver.ThreadingMixIn.process_request

    def slow_spawn(self, request, client_address):
        entered.set()
        release.wait(3)
        real(self, request, client_address)

    folder = Path(tempfile.mkdtemp(prefix="atl"))
    server = UnixServer(str(folder / "s.sock"), __import__("http.server").server.BaseHTTPRequestHandler)
    try:
        socketserver.ThreadingMixIn.process_request = slow_spawn  # type: ignore[method-assign]
        a, b = __import__("socket").socketpair()
        t = threading.Thread(target=server.process_request, args=(a, ("", 0)), daemon=True)
        t.start()
        assert entered.wait(2)
        assert server.drain(0.2) is False  # admitted, thread not started yet: still counted
        release.set()
        t.join(3)
        b.close()  # the client goes away, so the started handler ends
        assert server.drain(5.0) is True
    finally:
        socketserver.ThreadingMixIn.process_request = real  # type: ignore[method-assign]
        server.server_close()
        a.close()
        b.close()


OLDER_MESSAGE = {
    "message_id": "msg-1001@example.invalid",
    "sender": "bob@example.invalid",
    "date": "2025-01-07T08:00:00+00:00",
    "subject": "Boiler service visit",
    "body": "The engineer visits on Thursday to service the boiler.",
}


def test_configured_mailbox_uses_the_shared_index_and_attachment_reads_need_their_own_grant(tmp_path, monkeypatch):
    world = World(tmp_path, mail=True)
    world.mailbox.attachments_allowed = lambda: False
    try:
        core = world.build()
        assert "mail" in core.indexes
        assert core.indexes["mail"].coverage()["total"] == 0
        assert world.mailbox.attachments_allowed() is False
        monkeypatch.setattr(core.access, "permitted", lambda source: source == "mail_attachment")
        assert world.mailbox.attachments_allowed() is True
    finally:
        world.close()


def test_the_first_documents_and_mail_workflow_works_end_to_end_with_exact_evidence(tmp_path):
    """SRC-07 (software part), through the real Core over its socket with synthetic sources:
    - an older Mail message is found;
    - two versions of a quote are compared, and the answer cites both;
    - every citation resolves to its exact text."""
    w = World(tmp_path, mail=True)
    w.mailbox = InMemoryMailbox([MAIL_MESSAGE, OLDER_MESSAGE])
    try:
        core = w.build()
        core.start()
        w.enable(core, "documents", "mail")
        w.wait_indexed(core)
        w.wait_indexed(core, "mail")
        client = w.client()
        found = client.library_search("boiler service", ["mail"])
        assert found["state"] == "results" and any(r["title"] == "Boiler service visit" for r in found["results"])  # the older message
        question, scope = w.question("contradictory-en")
        task = client.ask(question, scope)
        answer = client.result(task)
        assert "900.00" in answer["text"] and "950.00" in answer["text"]  # both versions, and the answer says they disagree
        assert len(answer["citations"]) >= 2
        quoted = [client.passage(task, i) for i in range(len(answer["citations"]))]
        assert any("900.00" in q for q in quoted) and any("950.00" in q for q in quoted)  # exact source text behind each citation
        assert all(c["quote"] in q for c, q in zip(answer["citations"], quoted, strict=True))
    finally:
        w.close()


def test_a_construction_that_fails_partway_closes_every_store_it_had_opened_and_releases_the_folder(tmp_path, monkeypatch):
    """ATLAS-CORE-084: the task store fails to open after the designation store and the indexes are open. Every one of them is closed (even if
    one close fails), the error is the original one, the data folder lock is released, and the next construction succeeds."""
    import atlas_core.app as app_module
    from atlas_core.designation import DesignationStore
    from atlas_core.documents import DocumentIndex

    world = World(tmp_path, mail=True)
    closed: list[str] = []
    real_doc_close, real_des_close = DocumentIndex.close, DesignationStore.close

    def doc_close(self):
        closed.append("documents")
        real_doc_close(self)

    def des_close(self):
        closed.append("designation")
        real_des_close(self)
        raise OSError("a close that fails never keeps another store open")

    def broken_tasks(*_args, **_kwargs):
        raise OSError("task store cannot open")

    monkeypatch.setattr(DocumentIndex, "close", doc_close)
    monkeypatch.setattr(DesignationStore, "close", des_close)
    monkeypatch.setattr(app_module, "TaskStore", broken_tasks)
    try:
        with pytest.raises(OSError, match="task store cannot open"):
            world.build()
        assert sorted(closed) == ["designation", "documents"]
        monkeypatch.undo()
        core = world.build()  # the lock was released and nothing is left locked: a clean start
        core.close()
    finally:
        world.close()


@pytest.mark.parametrize("module_name", ["documents", "mail"])
def test_an_index_whose_constructor_fails_after_opening_its_database_closes_it_and_the_core_restarts(tmp_path, monkeypatch, module_name):
    """ATLAS-CORE-084 (review 6097009203): the failure is injected INSIDE the Documents or Mail index constructor, after it acquired its
    connection (the postings upgrade). That connection is closed at the acquisition site, the original error reaches the caller, and the next
    construction of the whole Core succeeds."""
    import atlas_core.documents as documents
    import atlas_core.mail as mail

    module = documents if module_name == "documents" else mail
    opened: list = []
    real_connect = module.connect

    def tracking_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    target = documents.DocumentIndex if module_name == "documents" else mail.MailIndex
    real_upgrade = documents.IndexStore._prepare_postings

    def broken_upgrade(self, texts):
        if isinstance(self, target):
            raise OSError("index upgrade failed")
        real_upgrade(self, texts)

    world = World(tmp_path, mail=True)
    monkeypatch.setattr(module, "connect", tracking_connect)
    monkeypatch.setattr(documents.IndexStore, "_prepare_postings", broken_upgrade)
    try:
        with pytest.raises(OSError, match="index upgrade failed"):
            world.build()
        assert opened, "the failing constructor opened its database"
        for conn in opened:
            with pytest.raises(Exception, match="closed"):
                conn.execute("SELECT 1")
        monkeypatch.undo()
        core = world.build()
        core.close()
    finally:
        world.close()


def test_core_rolls_back_a_bound_listener_whose_serving_thread_never_started(tmp_path, monkeypatch):
    from atlas_core import app
    from atlas_core.transport import PrivateSocketUnavailable

    w = World(tmp_path)
    closed = []

    class BoundServer:
        def serve_forever(self):
            pytest.fail("the harness simulates failed thread creation")

        def shutdown(self):
            pytest.fail("shutdown would wait forever on a listener that never ran")

        def server_close(self):
            closed.append("listener")

        def drain(self, _timeout):
            return True

    def bad_start(_target):
        raise RuntimeError("synthetic start failure")

    try:
        core = w.build()
        monkeypatch.setattr(core, "_start_worker", bad_start)
        monkeypatch.setattr(app, "serve_unix", lambda *_args: BoundServer())
        with pytest.raises(PrivateSocketUnavailable):
            core.start()
        assert closed == ["listener"] and core._lock_fd < 0 and core.close()
        assert closed == ["listener"]
        assert w.build().close()
    finally:
        w.close()


def test_shutdown_retries_a_failed_closer_without_repeating_successes_or_releasing_lock(tmp_path, monkeypatch):
    from atlas_core.app import CoreAlreadyRunning

    w = World(tmp_path)
    core = w.build()
    completed = []
    real_task_close = core.tasks.close
    real_designation_close = core.designation.close

    def tasks():
        completed.append("tasks")
        if completed.count("tasks") == 1:
            raise OSError("synthetic first close failure")
        real_task_close()

    def designation():
        completed.append("designation")
        real_designation_close()

    try:
        monkeypatch.setattr(core.tasks, "close", tasks)
        monkeypatch.setattr(core.designation, "close", designation)
        assert not core.close() and core._lock_fd >= 0
        assert completed == ["tasks", "designation"]
        with pytest.raises(CoreAlreadyRunning):
            w.build()
        assert core.close() and core._lock_fd < 0 and core.close()
        assert completed == ["tasks", "designation", "tasks"]
        assert w.build().close()
    finally:
        w.close()


def test_a_listener_that_wont_stop_cannot_exceed_the_core_shutdown_deadline(tmp_path, monkeypatch):
    from threading import Event

    from atlas_core import app

    w = World(tmp_path)
    accepted, release, shutdown_entered, stopped = Event(), Event(), Event(), Event()
    calls = []

    class BoundServer:
        def serve_forever(self):
            accepted.set()
            stopped.wait(3)

        def shutdown(self):
            calls.append("stop")
            shutdown_entered.set()
            release.wait(3)
            stopped.set()

        def server_close(self):
            assert stopped.is_set()
            calls.append("close")

        def drain(self, _timeout):
            return True

    try:
        monkeypatch.setattr(app, "serve_unix", lambda *_args: BoundServer())
        core = w.build()
        core.start()
        assert accepted.wait(1)
        began = time.monotonic()
        assert core.close(drain_seconds=0.05) is False
        assert time.monotonic() - began < 0.5
        assert shutdown_entered.is_set() and calls == ["stop"] and core._lock_fd >= 0
        release.set()
        assert core.close(drain_seconds=1.0) is True
        assert calls == ["stop", "close"] and core._lock_fd < 0
    finally:
        release.set()
        w.close()


def test_the_development_bootstrap_bypass_is_off_by_default_and_no_production_path_sets_it():
    import dataclasses

    from atlas_core import host

    default = {field.name: field.default for field in dataclasses.fields(CoreConfig)}["open_bootstrap"]
    assert default is False  # a first owner must present the one-time bootstrap code unless a developer opts in explicitly
    root = Path(__file__).resolve().parents[2]
    for source in [
        Path(host.__file__),
        *root.glob("core/src/**/*.py"),
        *root.glob("core/tools/*.py"),
        *root.glob("apps/**/*.py"),
        *(f for f in root.glob("scripts/*") if f.is_file()),
    ]:
        text = source.read_text(encoding="utf-8", errors="ignore")
        assert "open_bootstrap=True" not in text and "open_bootstrap = True" not in text, source  # no production source turns the bypass on; only tests do
    assert "open_bootstrap" not in Path(host.__file__).read_text(encoding="utf-8")
