"""Durable task state in a NEW, separate, additive, encrypted store (its own file, its own key). It never touches an existing database or key;
deleting the file rolls the whole thing back.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import secrets
import shlex
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from kit.db import EncryptionError, connect

from .contracts import validate
from .errors import CoreError, user_error
from .events import new_id
from .goal_workflow import agent_scrubbed
from .rules import Rules, load_rules

SCHEMA_VERSION = 4  # 2: tasks.creator (the client that created the task); 3: tasks.pinned, tasks.archived (the owner's conversation-history marks); 4: tasks.paused (UC-030 pause)
KEY_ENV, KEY_FILE_ENV = "ATLAS_TASK_KEY", "ATLAS_TASK_KEY_FILE"
KEYCHAIN_ITEM = "atlas-task-key"  # the dedicated OS keychain item that supplies the key (provisioning script: not part of this stage)
STEPS = ("none", "policy_checked", "retrieved", "drafted", "verified")


def progress(checkpoint_step: str) -> dict[str, list[str]]:
    """UC-009: the steps a task has completed and the ones it has left, from its last checkpoint. An unknown checkpoint counts nothing as done."""
    names = [step for step in STEPS if step != "none"]
    done = STEPS.index(checkpoint_step) if checkpoint_step in STEPS else 0
    return {"completed": names[:done], "remaining": names[done:]}


TERMINAL = frozenset({"completed", "partially_completed", "failed", "cancelled", "expired"})
STREAM_RESERVE = 50  # live answer pieces stop this many events before the cap, so the closing final or error always fits
CLOSING_EVENTS = frozenset({"final", "error"})  # the stream event that closes a task: its answer, or its user-safe error
_ANY_END = {"failed", "cancelled", "expired"}
TRANSITIONS: dict[str, frozenset[str]] = {
    "requested": frozenset({"policy_checked"} | _ANY_END),
    "policy_checked": frozenset({"queued"} | _ANY_END),
    "queued": frozenset({"running"} | _ANY_END),
    "running": frozenset({"retrieved", "queued", "waiting_for_owner"} | _ANY_END),
    "waiting_for_owner": frozenset({"queued"} | _ANY_END),  # UC-030: an agent run asked one question; only the owner's reply queues it again
    "retrieved": frozenset({"drafted", "queued"} | _ANY_END),
    "drafted": frozenset({"verified", "queued"} | _ANY_END),
    "verified": frozenset({"completed", "partially_completed", "queued"} | _ANY_END),
    **{state: frozenset() for state in TERMINAL},
}
INTERRUPTED = ("running", "retrieved", "drafted", "verified")
RECOVERABLE = ("requested", "policy_checked", "queued", *INTERRUPTED)


def never_published(state: str, reason: str | None) -> bool:
    """Terminal results that cannot publish a draft. Denials and citation failures may serve a plain refusal."""
    return state in ("cancelled", "expired") or (state == "failed" and reason not in ("denied", "citation_failed"))


class StoreKeyError(EncryptionError):
    """The task store has no key of its own."""


SOURCE_ENV = "ATLAS_TASK_KEY_SOURCE"  # "env" or "file": an explicit opt-in to the development providers on a Mac
SECURITY_TOOL = "security"  # macOS command-line access to the Keychain (the same tool the existing scripts use)
KEYCHAIN_NOT_FOUND = 44  # exit status of `security find-generic-password` when the item does not exist
KEY_BYTES = 32


class KeyProvider(Protocol):
    """Provides the key used to open the task store."""

    def get(self) -> str:
        """Return the task store key."""


class EnvKeyProvider:
    """DEVELOPMENT/TEST provider: the key from ATLAS_TASK_KEY_FILE or ATLAS_TASK_KEY. Never the Mac production path (see default_provider)."""

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._env = os.environ if environ is None else environ

    def get(self) -> str:
        """Return the task store key from the key file or the key environment variable."""
        path = self._env.get(KEY_FILE_ENV)
        key = Path(path).read_text().strip() if path else self._env.get(KEY_ENV, "")
        if not key:
            raise StoreKeyError(f"No key for the task store ({KEY_ENV} or {KEY_FILE_ENV}).")
        return key


Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class KeychainKeyProvider:
    """The Mac production provider: the key lives in the dedicated Keychain item `atlas-task-key` (never in a file or an environment variable).

    `get` reads it; `provision` creates a random 256-bit key if the item does not exist (the key is passed to `security -i` on standard input, never on a command line).
    The runner is injectable so the commands can be tested on Linux. This Keychain path belongs to the dropped Mac app (20 Dec 2026; open item A-27): the tests use a fake runner, and no run here calls the real `security` tool.
    """

    def __init__(self, account: str | None = None, runner: Runner = subprocess.run) -> None:
        self._account = account or getpass.getuser()
        self._run = runner

    def get(self) -> str:
        """Return the task store key from the macOS keychain."""
        done = self._run([SECURITY_TOOL, "find-generic-password", "-a", self._account, "-s", KEYCHAIN_ITEM, "-w"], capture_output=True, text=True, check=False)
        if done.returncode == KEYCHAIN_NOT_FOUND:
            raise StoreKeyError("The task store key has not been provisioned in the Keychain.")
        if done.returncode != 0 or not done.stdout.strip():
            raise StoreKeyError("The task store key could not be read from the Keychain.")
        return str(done.stdout.strip())

    def provision(self) -> bool:
        """Create the Keychain item with a fresh random key unless it exists. Returns True if it was created."""
        try:
            self.get()
        except StoreKeyError:
            pass
        else:
            return False
        key = secrets.token_hex(KEY_BYTES)
        command = f"add-generic-password -a {shlex.quote(self._account)} -s {KEYCHAIN_ITEM} -w {key}\n"
        done = self._run([SECURITY_TOOL, "-i"], input=command, capture_output=True, text=True, check=False)
        if done.returncode != 0:
            raise StoreKeyError("The task store key could not be stored in the Keychain.")
        return True


def default_provider(platform: str | None = None, environ: Mapping[str, str] | None = None) -> KeyProvider:
    """On macOS the Keychain provider, always, unless the owner opts in to the development providers with ATLAS_TASK_KEY_SOURCE=env|file (a plaintext key file or an environment
    variable never becomes the Mac production path silently). On other platforms (Linux CI, tests) the environment provider."""
    env = os.environ if environ is None else environ
    if (platform or sys.platform) == "darwin" and env.get(SOURCE_ENV) not in ("env", "file"):
        return KeychainKeyProvider()
    return EnvKeyProvider(env)


def task_store_key(provider: KeyProvider | None = None) -> str:
    """The task store's own key from its provider (never shared with any other database)."""
    return (provider or default_provider()).get()


def open_task_store(path: str | Path, provider: KeyProvider | None = None) -> TaskStore:
    """Open the task store at the path, using the key from the given provider or the default provider."""
    return TaskStore(path, task_store_key(provider))


def _state(state: str) -> dict[str, Any]:
    return {"type": "state", "state": state}


def _error(code: str, task_id: str) -> dict[str, Any]:
    return {"type": "error", "error": user_error(code, task_id)}


def scrub(data: dict[str, Any], only: str | None = None) -> dict[str, Any]:
    """The checkpoint without derived source content: passage text, the draft and the quotes of citations are dropped; the content-free evidence (source id, version, locator, span)
    stays, because later checks need to know WHICH sources a task used. With `only`, just the passages and citations of that source type."""
    out = dict(data)
    if only is None and "agent" in out:
        out["agent"] = agent_scrubbed(out["agent"])  # no query or payload outlives the task
    if only is None:
        out.pop("draft", None)
        out.pop("owner_reply", None)  # UC-030: the reply was for planning only
    else:
        out.pop("conflicts", None)  # stored conflicting figures may contain information from this withdrawn source
    passages = [{"evidence": p["evidence"]} if only is None or p["evidence"]["source_type"] == only else p for p in out.get("passages", [])]
    if "passages" in out:
        out["passages"] = passages
    if "citations" in out:
        out["citations"] = [{"evidence": c["evidence"]} if only is None or c["evidence"]["source_type"] == only else c for c in out["citations"]]
    return out


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _hash_request(request: dict[str, Any]) -> str:
    keys = {k: request[k] for k in ("objective", "source_scope", "budget")}
    if request.get("_specialist") is True:
        keys["workflow"] = "specialist"
    keys.update({k: request[k] for k in ("follow_up_of", "temporary") if request.get(k)})
    return hashlib.sha256(json.dumps(keys, sort_keys=True).encode()).hexdigest()


# UC-030 resource priority: an agent run a permitted background event started is a lower tier than an owner request or a Core highlight
_BACKGROUND_TIER = "(idempotency_key GLOB 'highlights-*' OR idempotency_key GLOB 'agent-background-*')"
DDL = """
CREATE TABLE IF NOT EXISTS tasks (
  task_id TEXT PRIMARY KEY, state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deadline TEXT NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0, source_scope TEXT NOT NULL, budget TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL, objective TEXT NOT NULL, checkpoint_step TEXT NOT NULL DEFAULT 'none',
  checkpoint_data TEXT NOT NULL DEFAULT '{}', terminal_reason TEXT NOT NULL DEFAULT 'none', policy_decision TEXT NOT NULL,
  started_at TEXT, finished_at TEXT, audit_ref TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS tasks_queued ON tasks(created_at) WHERE state='queued';
CREATE TABLE IF NOT EXISTS task_events (task_id TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (task_id, seq));
CREATE TABLE IF NOT EXISTS answers (task_id TEXT PRIMARY KEY, envelope TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deleted_task_requests (key_mark TEXT PRIMARY KEY, erased_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_handoffs (task_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, expires_at TEXT NOT NULL, grants TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS task_handoffs_device ON task_handoffs(device_id, expires_at);
CREATE TABLE IF NOT EXISTS space_items (
  item_id TEXT PRIMARY KEY, space TEXT NOT NULL, kind TEXT NOT NULL, reference TEXT NOT NULL, marker TEXT NOT NULL, added_at TEXT NOT NULL,
  UNIQUE(space, kind, reference, marker));
CREATE INDEX IF NOT EXISTS space_items_order ON space_items(space, added_at DESC, item_id DESC);
CREATE TRIGGER IF NOT EXISTS space_items_deleted_task AFTER DELETE ON tasks
BEGIN
  DELETE FROM space_items WHERE kind='answer' AND reference=OLD.task_id;
END;
"""


class TaskStore:
    """SQLite store for tasks, their checkpoints, their space items, their handoffs and their answers."""

    def __init__(self, path: str | Path, key: str, rules: Rules | None = None) -> None:
        if not key:
            raise StoreKeyError("The task store is always encrypted: a key is required.")
        self._rules = rules or load_rules()
        self._deletion_key = hmac.digest(key.encode(), b"atlas-history-delete-v1", "sha256")
        self._lock = threading.RLock()
        self.hook: Callable[[str], None] | None = (
            None  # tests: called inside a transition's transaction ('after_state', 'after_events'); an exception rolls everything back
        )
        self._conn = connect(path, key)
        try:
            self._conn.isolation_level = None  # explicit transactions below
            self._init_schema()
        except BaseException:
            self._conn.close()  # a store that refuses to open must not leave its connection behind (ATLAS-CORE-084 class)
            raise

    def _init_schema(self) -> None:
        with self._lock:
            version = self._conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise CoreError("internal_error")  # a newer store than this code understands: refuse rather than guess
            self._conn.executescript(DDL)
            if "creator" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(tasks)")}:
                self._conn.execute(
                    "ALTER TABLE tasks ADD COLUMN creator TEXT"
                )  # additive: tasks made before this have no recorded creator, so only the owner can reach them
            columns = {r["name"] for r in self._conn.execute("PRAGMA table_info(tasks)")}
            for mark in ("pinned", "archived", "paused"):
                if mark not in columns:
                    self._conn.execute(
                        f"ALTER TABLE tasks ADD COLUMN {mark} INTEGER NOT NULL DEFAULT 0"
                    )  # additive: every earlier task is unpinned, not archived and not paused
            self._conn.execute("PRAGMA secure_delete = ON")  # a deleted conversation's pages are overwritten, not merely unlinked
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()

    # -- reading -------------------------------------------------------------------------------------------------------------------------
    def _row(self, task_id: str) -> Any:
        row = self._conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise CoreError("not_found")
        return row

    def record(self, task_id: str) -> dict[str, Any]:
        """The TaskRecord of the contract. The objective (the owner's question) is not part of it."""
        with self._lock:
            row = self._row(task_id)
        out: dict[str, Any] = {
            "task_id": row["task_id"], "state": row["state"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "deadline": row["deadline"], "attempt": row["attempt"], "cancel_requested": bool(row["cancel_requested"]),
            "source_scope": json.loads(row["source_scope"]), "budget": json.loads(row["budget"]), "idempotency_key": row["idempotency_key"],
            "checkpoint_step": row["checkpoint_step"], "terminal_reason": row["terminal_reason"], "policy_decision": json.loads(row["policy_decision"]),
        }  # fmt: skip
        validate("TaskRecord", out, "1.1" if out["state"] == "waiting_for_owner" else "1.0")  # 1.0 has no waiting state
        return out

    def objective(self, task_id: str) -> str:
        """Return the objective of a task."""
        with self._lock:
            return str(self._row(task_id)["objective"])

    def asked_at(self, task_id: str) -> str:
        """When the task was asked (its creation time, whole seconds, UTC ISO text)."""
        with self._lock:
            return str(self._row(task_id)["created_at"])

    def checkpoint(self, task_id: str) -> tuple[str, dict[str, Any]]:
        """Return a task's state and its checkpoint data."""
        with self._lock:
            row = self._row(task_id)
            return str(row["checkpoint_step"]), json.loads(row["checkpoint_data"])

    def stopping(self, task_id: str) -> bool:
        """Whether the owner asked to stop this task, or it has already ended (cheap: read while an agent step runs)."""
        with self._lock:
            row = self._conn.execute("SELECT state, cancel_requested FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return row is None or bool(row["cancel_requested"]) or row["state"] in TERMINAL

    def ids_in(self, states: tuple[str, ...]) -> list[str]:
        """Return the identifiers of the tasks that are in the given states."""
        marks = ",".join("?" for _ in states)
        with self._lock:
            return [r["task_id"] for r in self._conn.execute(f"SELECT task_id FROM tasks WHERE state IN ({marks}) ORDER BY created_at", states)]  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters

    def next_work(self, *, foreground_only: bool = False) -> tuple[str, bool] | None:
        """One queued request, with owner questions ahead of background agent runs and the Core's optional highlights. A paused task is not
        queued work until the owner resumes it."""
        with self._lock:
            row = self._conn.execute(
                f"SELECT task_id, {_BACKGROUND_TIER} AS background FROM tasks WHERE state='queued' AND paused=0 "
                f"AND (?=0 OR NOT {_BACKGROUND_TIER}) ORDER BY background, created_at, task_id LIMIT 1",  # nosec B608 - the tier is a fixed constant
                (int(foreground_only),),
            ).fetchone()
        return None if row is None else (str(row["task_id"]), bool(row["background"]))

    def has_queued(self, *, foreground: bool = False) -> bool:
        """Return whether any task is queued, or queued in the foreground when that flag is set."""
        with self._lock:
            return (
                self._conn.execute(
                    f"SELECT 1 FROM tasks WHERE state='queued' AND paused=0 AND (?=0 OR NOT {_BACKGROUND_TIER}) LIMIT 1",  # nosec B608 - fixed constant
                    (int(foreground),),
                ).fetchone()
                is not None
            )

    def is_paused(self, task_id: str) -> bool:
        """Return whether a task is paused."""
        with self._lock:
            return bool(self._row(task_id)["paused"])

    def set_paused(self, task_id: str, paused: bool, now: datetime) -> dict[str, Any]:
        """UC-030: the owner pauses or resumes a task. A paused task is held at its next step boundary and never picked up as queued work;
        its checkpoint is kept. Safe to repeat; a finished task cannot be paused."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(task_id)
                if row["state"] in TERMINAL:
                    raise CoreError("conflict")
                self._conn.execute("UPDATE tasks SET paused=?, updated_at=? WHERE task_id=?", (int(paused), _iso(now), task_id))
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            return self.record(task_id)

    # -- writing -------------------------------------------------------------------------------------------------------------------------
    def creator(self, task_id: str) -> str | None:
        """The client that created the task, or None (unknown task, or one made before creators were recorded)."""
        with self._lock:
            row = self._conn.execute("SELECT creator FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return None if row is None or row["creator"] is None else str(row["creator"])

    def _request_mark(self, idempotency_key: str) -> str:
        return hmac.digest(self._deletion_key, idempotency_key.encode(), "sha256").hex()

    def create(
        self, request: dict[str, Any], decision: dict[str, Any], now: datetime, creator: str | None = None, *, initial: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], bool]:
        """Create a task; the same idempotency key with the same request returns the existing one, with a different request it is a conflict."""
        digest = _hash_request(request)
        with self._lock:
            mark = self._request_mark(request["idempotency_key"])
            if self._conn.execute("SELECT 1 FROM deleted_task_requests WHERE key_mark=?", (mark,)).fetchone() is not None:
                raise CoreError("conflict")  # a request the owner deleted must not reappear after an old retry
            existing = self._conn.execute("SELECT task_id, request_hash FROM tasks WHERE idempotency_key=?", (request["idempotency_key"],)).fetchone()
            if existing is not None:
                if existing["request_hash"] != digest:
                    raise CoreError("conflict")
                return self.record(existing["task_id"]), False
            task_id = new_id()
            deadline = now + timedelta(seconds=request["budget"]["max_seconds"])
            self._conn.execute(
                "INSERT INTO tasks (task_id,state,created_at,updated_at,deadline,source_scope,budget,idempotency_key,request_hash,objective,policy_decision,audit_ref,creator,checkpoint_data)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, "requested", _iso(now), _iso(now), _iso(deadline), json.dumps(request["source_scope"]), json.dumps(request["budget"]),
                 request["idempotency_key"], digest, request["objective"], json.dumps(decision), new_id(), creator, json.dumps(initial or {})),
            )  # fmt: skip
            return self.record(task_id), True

    def _fire(self, name: str) -> None:
        if self.hook is not None:
            self.hook(name)

    def _append_in_txn(self, task_id: str, event: dict[str, Any]) -> None:
        """Append a StreamEvent inside the caller's open transaction (so it commits or rolls back with the state change it describes)."""
        seq = self._conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM task_events WHERE task_id=?", (task_id,)).fetchone()[0]
        if seq > self._rules.limit("max_events_per_task"):
            return
        full = {**event, "seq": seq, "task_id": task_id}
        validate("StreamEvent", full)
        self._conn.execute("INSERT INTO task_events (task_id, seq, payload) VALUES (?,?,?)", (task_id, seq, json.dumps(full)))

    def append_partial(self, task_id: str, delta: str) -> None:
        """Live answer streaming: publish one piece of answer text as a `partial_answer` event while the task runs. Never the saved answer; it is
        dropped once the task is finished, and it stops before the reserved tail of the event cap."""
        if not delta:
            return
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if self._row(task_id)["state"] not in TERMINAL:
                    seq = self._conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM task_events WHERE task_id=?", (task_id,)).fetchone()[0]
                    if seq <= self._rules.limit("max_events_per_task") - STREAM_RESERVE:
                        full = {"type": "partial_answer", "delta": delta, "seq": seq, "task_id": task_id}
                        validate("StreamEvent", full)
                        self._conn.execute("INSERT INTO task_events (task_id, seq, payload) VALUES (?,?,?)", (task_id, seq, json.dumps(full)))
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def streamed(self, task_id: str) -> bool:
        """Whether any live answer piece has been published for the task."""
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM task_events WHERE task_id=? AND payload LIKE '%\"partial_answer\"%' LIMIT 1", (task_id,)).fetchone()
        return row is not None

    def _blank_partials(self, task_id: str) -> None:
        """Empty the live answer pieces of a finished task, keeping their sequence numbers so later cursors stay valid."""
        for row in self._conn.execute("SELECT seq, payload FROM task_events WHERE task_id=? AND payload LIKE '%\"partial_answer\"%'", (task_id,)).fetchall():
            event = json.loads(row["payload"])
            if event.get("type") == "partial_answer" and event.get("delta"):
                self._conn.execute("UPDATE task_events SET payload=? WHERE task_id=? AND seq=?", (json.dumps({**event, "delta": ""}), task_id, row["seq"]))

    def transition(  # noqa: PLR0913  (everything that describes one change is committed together, so it is passed together)
        self,
        task_id: str,
        to: str,
        now: datetime,
        *,
        step: str | None = None,
        data: dict[str, Any] | None = None,
        reason: str | None = None,
        events: Sequence[dict[str, Any]] = (),
        answer: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Move a task to a new state if the lifecycle allows it. Atomic: the state, checkpoint, terminal reason, the stream events that describe the change AND (when given) the
        answer envelope commit together or not at all, so a crash can never leave a finished task without its closing event, or an answer without its state."""
        if to in TERMINAL and sorted(e.get("type", "") for e in events if e.get("type") in CLOSING_EVENTS) not in (["error"], ["final"]):
            raise CoreError("conflict")  # a terminal state is only ever committed together with exactly one closing event (final or error)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                # The Stop request and the closing transition use the same lock and transaction order.
                # If Stop committed first, never publish a result prepared before it.
                if to in TERMINAL and to != "cancelled" and self._row(task_id)["cancel_requested"]:
                    to, step, data, reason, answer = "cancelled", None, None, "cancelled", None
                    events = [_state(to), _error("task_cancelled", task_id)]
                self._apply(task_id, to, now, step, data, reason)
                if answer is not None and not never_published(to, reason):
                    self._conn.execute("INSERT OR REPLACE INTO answers (task_id, envelope) VALUES (?,?)", (task_id, json.dumps(answer)))
                self._fire("after_state")
                if to in TERMINAL:
                    self._blank_partials(task_id)  # the live preview is not kept once the task has finished: the saved answer is the only copy
                for event in events:
                    self._append_in_txn(task_id, event)
                self._fire("after_events")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            return self.record(task_id)

    def _apply(self, task_id: str, to: str, now: datetime, step: str | None, data: dict[str, Any] | None, reason: str | None) -> None:
        row = self._row(task_id)
        if to not in TRANSITIONS[row["state"]]:
            raise CoreError("conflict")
        merged = {**json.loads(row["checkpoint_data"]), **(data or {})}
        if to in TERMINAL:
            merged = scrub(merged)  # a finished task keeps no passage text, draft or quote: the saved answer is the only copy of what was said
        if never_published(to, reason):
            self._conn.execute("DELETE FROM answers WHERE task_id=?", (task_id,))
            merged.pop("conflicts", None)
            merged.pop("conflicts_omitted", None)
        # a pause hands the task back as queued without using a retry: the owner's pause is not a failure of the run
        attempt = row["attempt"] + (1 if to == "queued" and row["state"] in INTERRUPTED and not row["paused"] else 0)
        self._conn.execute(
            "UPDATE tasks SET state=?, updated_at=?, attempt=?, checkpoint_step=?, checkpoint_data=?, terminal_reason=?,"
            " started_at=COALESCE(started_at, ?), finished_at=? WHERE task_id=?",
            (to, _iso(now), attempt, step or row["checkpoint_step"], json.dumps(merged), reason or row["terminal_reason"],
             _iso(now) if to == "running" else None, _iso(now) if to in TERMINAL else None, task_id),
        )  # fmt: skip

    def _replace_final_events(self, task_id: str) -> None:
        """The closing `final` event of a withdrawn task becomes the fixed `source_denied` error."""
        for event in self._conn.execute("SELECT seq, payload FROM task_events WHERE task_id=?", (task_id,)).fetchall():
            if json.loads(event["payload"]).get("type") == "final":
                error = {**_error("source_denied", task_id), "seq": event["seq"], "task_id": task_id}
                self._conn.execute("UPDATE task_events SET payload=? WHERE task_id=? AND seq=?", (json.dumps(error), task_id, event["seq"]))

    def _purge_one(self, row: Any, source_type: str, replacement: Callable[[str, frozenset[str]], dict[str, Any]]) -> bool:
        """Scrub one task row. Returns whether the task held anything from `source_type`."""
        data = json.loads(row["checkpoint_data"])
        used = frozenset(p["evidence"]["source_type"] for p in data.get("passages", []))
        envelope = self._conn.execute("SELECT envelope FROM answers WHERE task_id=?", (row["task_id"],)).fetchone()
        cited = frozenset(c["evidence"]["source_type"] for c in json.loads(envelope["envelope"])["citations"]) if envelope else frozenset()
        restricted = self._rules.is_restricted(source_type)
        has_coverage = restricted and source_type in data.get("coverage_types", [])
        if source_type not in used | cited and not has_coverage:
            return False
        cleaned = scrub(data, source_type)
        if restricted:
            if cleaned.pop("draft", None) is not None:
                cleaned["discarded_draft_sources"] = sorted({source_type, *cleaned.get("discarded_draft_sources", [])})
            cleaned.pop("coverage", None)
        self._conn.execute("UPDATE tasks SET checkpoint_data=? WHERE task_id=?", (json.dumps(cleaned), row["task_id"]))
        if envelope is not None and (restricted or row["state"] in TERMINAL):
            self._conn.execute("UPDATE answers SET envelope=? WHERE task_id=?", (json.dumps(replacement(row["task_id"], used | cited)), row["task_id"]))
        self._replace_final_events(row["task_id"])
        return True

    def purge_type(self, source_type: str, replacement: Callable[[str, frozenset[str]], dict[str, Any]]) -> int:
        """Everything a task holds that came from `source_type` is removed (passage text, quotes, the draft), the saved answer of a finished task that used it is replaced by
        `replacement(task_id, used types)` (a content-free withheld answer) and its closing `final` event by the fixed `source_denied` error. Idempotent; returns how many tasks changed."""
        changed = 0
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for row in self._conn.execute("SELECT task_id, state, checkpoint_data FROM tasks").fetchall():
                    if self._purge_one(row, source_type, replacement):
                        changed += 1
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return changed

    def note(self, task_id: str, data: dict[str, Any], now: datetime) -> None:
        """Durably record a fact about the task's progress without changing its state (for example 'retrieval is about to start')."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(task_id)
                merged = {**json.loads(row["checkpoint_data"]), **data}
                self._conn.execute("UPDATE tasks SET checkpoint_data=?, updated_at=? WHERE task_id=?", (json.dumps(merged), _iso(now), task_id))
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def wait_for_owner(self, task_id: str, now: datetime, until: datetime) -> dict[str, Any]:
        """UC-030: hold a running agent run for the owner's reply until `until`, after which it expires like any unfinished task. No stream
        event: the 1.0 event vocabulary has no such state."""
        return self._move_with_deadline(task_id, "waiting_for_owner", now, until, {}, [])

    def owner_replied(self, task_id: str, reply: str, now: datetime, deadline: datetime) -> dict[str, Any]:
        """Queue a waiting run again with the owner's reply, under a new deadline. A run that is not waiting is a conflict."""
        return self._move_with_deadline(task_id, "queued", now, deadline, {"owner_reply": reply}, [_state("queued")], only="waiting_for_owner")

    def _move_with_deadline(
        self, task_id: str, to: str, now: datetime, deadline: datetime, data: dict[str, Any], events: list[dict[str, Any]], *, only: str | None = None
    ) -> dict[str, Any]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if only is not None and self._row(task_id)["state"] != only:
                    raise CoreError("conflict")
                self._apply(task_id, to, now, None, data, None)
                self._conn.execute("UPDATE tasks SET deadline=? WHERE task_id=?", (_iso(deadline), task_id))
                for event in events:
                    self._append_in_txn(task_id, event)
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            return self.record(task_id)

    def request_cancel(self, task_id: str, now: datetime) -> dict[str, Any]:
        """Ask for cancellation: immediate if the task is not running yet, otherwise honoured at the next step boundary. Safe to repeat."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(task_id)
                if row["state"] not in TERMINAL:
                    self._conn.execute("UPDATE tasks SET cancel_requested=1, updated_at=? WHERE task_id=?", (_iso(now), task_id))
                    if row["state"] in ("requested", "policy_checked", "queued", "waiting_for_owner"):
                        self._apply(task_id, "cancelled", now, None, None, "cancelled")
                        self._fire("after_state")
                        self._append_in_txn(task_id, {"type": "state", "state": "cancelled"})
                        self._append_in_txn(task_id, _error("task_cancelled", task_id))
                        self._fire("after_events")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            return self.record(task_id)

    def expire_due(self, now: datetime) -> list[str]:
        """Expire every unfinished task whose deadline has passed."""
        expired: list[str] = []
        with self._lock:
            for task_id in self.ids_in(tuple(s for s in TRANSITIONS if s not in TERMINAL)):
                if datetime.fromisoformat(self._row(task_id)["deadline"]) <= now:
                    result = self.transition(task_id, "expired", now, reason="expired", events=[_state("expired"), _error("task_expired", task_id)])
                    if result["state"] == "expired":
                        expired.append(task_id)
        return expired

    def _recovery_target(self, row: Any, now: datetime) -> tuple[str, str, str] | None:
        if row["cancel_requested"]:
            return "cancelled", "cancelled", "task_cancelled"
        if datetime.fromisoformat(row["deadline"]) <= now:
            return "expired", "expired", "task_expired"
        state = row["state"]
        if state == "queued":
            return None  # already runnable: do not duplicate its queue event
        if state == "policy_checked" and json.loads(row["policy_decision"])["decision"] == "allow":
            return "queued", "requeued", ""  # Core checks current permission again before reading a source
        if state in INTERRUPTED and (row["attempt"] < json.loads(row["budget"])["max_retries"] or row["paused"]):  # a paused run is held, not failed
            return "queued", "requeued", ""
        return "failed", "needs_attention", "needs_attention"

    def recover(self, now: datetime) -> list[tuple[str, str]]:
        """Resume from a durable allow checkpoint or interrupted step, never a request whose policy checkpoint did not commit."""
        done: list[tuple[str, str]] = []
        with self._lock:
            for task_id in self.ids_in(RECOVERABLE):
                target = self._recovery_target(self._row(task_id), now)
                if target is None:
                    continue
                state, outcome, error = target
                events = [_state(state), _error(error, task_id)] if error else [_state(state)]
                self.transition(task_id, state, now, reason=outcome if error else None, events=events)
                done.append((task_id, outcome))
        return done

    # -- the owner's conversation history ------------------------------------------------------------------------------------------------
    def conversations(self, exclude: frozenset[str] = frozenset(), *, pending_limit: int | None = None) -> list[dict[str, Any]]:
        """Every task as a conversation entry, pinned first, then newest first. The objective (the owner's question) is part of each entry: it is read only for the owner's own
        history and search, and is never logged. A task whose objective is in `exclude` (a question Atlas asks itself, such as the daily highlights) is not a conversation."""
        statement = "SELECT task_id, state, created_at, objective, pinned, archived, source_scope FROM tasks"
        order = " ORDER BY pinned DESC, created_at DESC, task_id DESC"
        conditions: list[str] = []
        parameters: list[Any] = []
        if exclude:
            conditions.append("objective NOT IN (" + ",".join("?" for _ in exclude) + ")")
            parameters.extend(sorted(exclude))
        if pending_limit is not None:
            conditions.append("state NOT IN (" + ",".join("?" for _ in TERMINAL) + ")")
            parameters.extend(sorted(TERMINAL))
        if conditions:
            statement += " WHERE " + " AND ".join(conditions)
        statement += order
        if pending_limit is not None:
            statement += " LIMIT ?"
            parameters.append(pending_limit)
        with self._lock:
            rows = self._conn.execute(statement, parameters).fetchall()
        return [
            {"task_id": r["task_id"], "state": r["state"], "created_at": r["created_at"], "objective": str(r["objective"]),
             "pinned": bool(r["pinned"]), "archived": bool(r["archived"]), "source_scope": json.loads(r["source_scope"])}
            for r in rows
        ]  # fmt: skip

    def mark(self, task_id: str, *, pinned: bool | None = None, archived: bool | None = None) -> dict[str, bool]:
        """Pin, unpin, archive or unarchive one conversation. Safe to repeat; an unknown task is `not_found`."""
        with self._lock:
            row = self._row(task_id)
            now_pinned = bool(row["pinned"]) if pinned is None else pinned
            now_archived = bool(row["archived"]) if archived is None else archived
            self._conn.execute("UPDATE tasks SET pinned=?, archived=? WHERE task_id=?", (int(now_pinned), int(now_archived), task_id))
        return {"pinned": now_pinned, "archived": now_archived}

    def delete(self, task_id: str, now: datetime, *, authorized: Callable[[], bool] = lambda: True) -> None:
        """The owner deletes one conversation: the task with its question, checkpoint, stream events and saved answer are removed in one transaction, and the freed pages are
        overwritten (secure_delete). Keep a keyed retry mark and erasure date only, not the task ID, objective, original request key, or answer.
        Only a finished task can be deleted (an unfinished one is a conflict: cancel it first)."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                task = self._row(task_id)
                if task["state"] not in TERMINAL:
                    raise CoreError("conflict")
                self._conn.execute(
                    "INSERT INTO deleted_task_requests (key_mark, erased_at) VALUES (?,?)", (self._request_mark(task["idempotency_key"]), _iso(now))
                )
                for table in ("task_events", "answers", "task_handoffs", "tasks"):
                    self._conn.execute(f"DELETE FROM {table} WHERE task_id=?", (task_id,))  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
                if not authorized():  # the approval and the owner are checked again before the deletion is kept
                    raise CoreError("forbidden")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def save_space_item(self, item: dict[str, str], now: datetime) -> None:
        """Save an item in a space, handling answer items differently from other kinds of item."""
        with self._lock:
            if item["kind"] == "answer":
                self._row(item["reference"])  # cannot resurrect a just-deleted conversation
            existing = self._conn.execute("SELECT item_id FROM space_items WHERE item_id=?", (item["item_id"],)).fetchone()
            if existing is not None:
                return
            count = self._conn.execute("SELECT count(*) FROM space_items WHERE space=?", (item["space"],)).fetchone()[0]
            if count >= 64:  # noqa: PLR2004 - a displayable pin list with explicit no-eviction refusal
                raise CoreError("conflict")
            self._conn.execute(
                "INSERT INTO space_items VALUES (?,?,?,?,?,?)",
                (item["item_id"], item["space"], item["kind"], item["reference"], item["marker"], _iso(now)),
            )

    def space_items(self, space: str) -> list[dict[str, str]]:
        """Return the items in a space as dictionaries."""
        with self._lock:
            return [dict(row) for row in self._conn.execute("SELECT * FROM space_items WHERE space=? ORDER BY added_at DESC,item_id DESC", (space,)).fetchall()]

    def remove_space_item(self, space: str, item_id: str) -> None:
        """Remove one item from a space."""
        with self._lock:
            self._conn.execute("DELETE FROM space_items WHERE space=? AND item_id=?", (space, item_id))

    def share_handoff(
        self,
        task_id: str,
        device_id: str,
        grants: dict[str, list[str]],
        now: datetime,
        expires_at: datetime,
        *,
        authorized: Callable[[], bool] = lambda: True,
    ) -> None:
        """Share a task with a device as a handoff, if the owner authorises it."""
        with self._lock:
            self._row(task_id)
            if not authorized():
                raise CoreError("not_found")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("DELETE FROM task_handoffs WHERE expires_at<=?", (_iso(now),))
                self._conn.execute(
                    "INSERT INTO task_handoffs (task_id,device_id,expires_at,grants) VALUES (?,?,?,?) "
                    "ON CONFLICT(task_id) DO UPDATE SET device_id=excluded.device_id,expires_at=excluded.expires_at,grants=excluded.grants",
                    (task_id, device_id, _iso(expires_at), json.dumps(grants, sort_keys=True)),
                )
                if not authorized():
                    raise CoreError("not_found")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def revoke_handoff(self, task_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> None:
        """Revoke a task's handoff, if the owner is still active."""
        with self._lock:
            if not owner_active():
                raise CoreError("forbidden")
            self._conn.execute("DELETE FROM task_handoffs WHERE task_id=?", (task_id,))

    def handoffs(self, device_id: str, now: datetime, task_id: str | None = None) -> list[dict[str, Any]]:
        """Return the handoffs for a device that have not expired at the given time, optionally for one task."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id,expires_at,grants FROM task_handoffs WHERE device_id=? AND expires_at>? "
                "AND (? IS NULL OR task_id=?) ORDER BY expires_at DESC, task_id LIMIT 21",
                (device_id, _iso(now), task_id, task_id),
            ).fetchall()
        return [dict(row) for row in rows]

    # -- events and answers --------------------------------------------------------------------------------------------------------------
    def events_after(self, task_id: str, after: int) -> list[dict[str, Any]]:
        """Return the task's events recorded after a sequence number."""
        with self._lock:
            self._row(task_id)
            rows = self._conn.execute("SELECT payload FROM task_events WHERE task_id=? AND seq>? ORDER BY seq", (task_id, after)).fetchall()
        return [json.loads(r["payload"]) for r in rows]

    def save_answer(self, task_id: str, envelope: dict[str, Any]) -> None:
        """Save the answer envelope for a task, if the task is in a state that accepts it."""
        with self._lock:
            if self._row(task_id)["state"] in TERMINAL:
                raise CoreError("conflict")
            self._conn.execute("INSERT OR REPLACE INTO answers (task_id, envelope) VALUES (?,?)", (task_id, json.dumps(envelope)))

    def answer(self, task_id: str) -> dict[str, Any]:
        """Return the saved answer of a task."""
        with self._lock:
            self._row(task_id)
            row = self._conn.execute("SELECT envelope FROM answers WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise CoreError("conflict")
        return json.loads(row["envelope"])

    def receipt(self, task_id: str) -> dict[str, Any]:
        """Return the receipt of a task that has reached a terminal state."""
        with self._lock:
            row = self._row(task_id)
        if row["state"] not in TERMINAL:
            raise CoreError("conflict")
        out = {
            "task_id": task_id, "started_at": row["started_at"] or row["created_at"], "finished_at": row["finished_at"],
            "terminal_state": row["state"], "idempotency_key": row["idempotency_key"], "audit_ref": row["audit_ref"],
        }  # fmt: skip
        validate("ExecutionReceipt", out)
        return out
