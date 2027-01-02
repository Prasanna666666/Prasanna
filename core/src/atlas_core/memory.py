"""Governed memory (UC-006, UC-028, UC-L20; MEMORY_PRIVACY_KNOWLEDGE.md sections 3, 4 and 7): facts the owner asked Atlas to remember, each with its provenance,
confidence, times and optional expiry, and every correction kept as an auditable prior version.

An encrypted store of its own (its own file and key), separate from the source indexes: a memory is a derived record that links back to its evidence (a source id
and location) or says that it is the owner's own statement; it never replaces the source.

* **Provenance.** `owner_statement` (the owner said it), `owner_correction` (the owner corrected an earlier value) or `source` (it cites a source the Core holds;
  the source id must resolve when the memory is made).
* **Correction.** A correction names the version it was made against (a stale version is a conflict). The prior value, its provenance and confidence are kept as
  a version in the history; the corrected value is the current one, confirmed by the owner, and it is the only value search and listing return as current.
* **Expiry.** A memory may carry an expiry time. Once it has passed the memory is never returned, and it is deleted for good (with its history) at the next
  operation or background tick, with a content-free deletion receipt (`expired`).
* **Deletion.** Removes the memory row and every prior version of it from the store. The file is opened with `secure_delete` (freed space is overwritten) and the
  write-ahead log is checkpointed and truncated after every deletion, so the deleted text does not linger in the file. A content-free receipt (id, time,
  number of versions removed, reason) is kept as the audit of the deletion. memory.db is not part of a backup (backup.DB_FILES), so no residual copy exists.
* **Goals (UC-051).** A memory of category `goal` may have a plan (its milestones and priority, `goals.GoalBook`) beside it. The plan has its own version and is
  erased with the memory in the same transaction.
* **Source access.** A memory and its history are withheld while any cited source is unavailable or disallowed. Explicit deletion remains available by ID.
* **Nothing is logged.** No method here logs anything; the API logs only codes and statuses. Errors carry a code, never content.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from kit.db import connect

from .errors import CoreError

SCHEMA_VERSION = 1
MAX_TEXT = 2000
MAX_TOPIC = 120
MAX_CONTEXT_QUERY = 200
MAX_LISTED = 200
PROVENANCE_CHUNK = 500  # memory ids per query when the earlier provenance of many memories is read together (SQLite's bound-parameter limit)
SETTINGS_PAGE_SIZE = 30
_SETTINGS_CURSOR = re.compile(r"mem-[a-f0-9]{16}:[a-f0-9]{64}\Z")
FIRST_PRINTABLE = 0x20  # the control characters below a space are refused (one line, no hidden breaks)
CONFIDENCE = ("confirmed", "likely", "uncertain")
MEMORY_CATEGORIES = ("preference", "goal", "priority", "commitment", "life_context")
OWNER_KINDS = ("owner_statement", "owner_correction")
BINDING_FIELD_COUNT = 2
MAX_CHAT_FACTS = 5  # saved facts given to the local model with one chat question (PRD-P05)
PERSON_TOPIC = "person|"  # occasions.PREFERENCE: a preference about a named person, not about the owner
SourceBinding = tuple[str, str]  # exact source grant ID and source version digest; not part of the public record
_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (memory_id TEXT PRIMARY KEY, text TEXT NOT NULL, provenance TEXT NOT NULL, confidence TEXT NOT NULL, version INTEGER NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, expires_at TEXT);
CREATE INDEX IF NOT EXISTS memories_expires ON memories (expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS memories_updated ON memories (updated_at DESC, memory_id);
CREATE TABLE IF NOT EXISTS memory_versions (memory_id TEXT NOT NULL, version INTEGER NOT NULL, text TEXT NOT NULL, provenance TEXT NOT NULL, confidence TEXT NOT NULL,
  replaced_at TEXT NOT NULL, PRIMARY KEY (memory_id, version));
CREATE TABLE IF NOT EXISTS deletions (seq INTEGER PRIMARY KEY AUTOINCREMENT, memory_id TEXT NOT NULL, deleted_at TEXT NOT NULL, versions_removed INTEGER NOT NULL,
  reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS goal_plans (memory_id TEXT PRIMARY KEY, version INTEGER NOT NULL, plan TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS goal_plan_erase AFTER DELETE ON memories BEGIN DELETE FROM goal_plans WHERE memory_id=OLD.memory_id; END;
"""  # UC-051: a goal's milestones go with the goal, however the goal is removed (approved deletion, expiry, or an older Atlas)


def _now() -> datetime:
    return datetime.now(UTC)


def _when(text: str) -> datetime:
    """An ISO 8601 time WITH its offset; a time without one is refused (an expiry must not depend on the machine's zone)."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise CoreError("invalid_request") from None
    if moment.tzinfo is None:
        raise CoreError("invalid_request")
    return moment


FEEDBACK_REASONS = (
    "model_pointed_at_words",
    "model_unavailable",
    "no_quote_in_feedback",
    "quote_over_limit",
)  # PRD-P05: why the offered words are what they are


def _feedback_provenance(provenance: dict[str, Any], from_answer: str | None, reason: str | None) -> dict[str, Any]:
    """PRD-P05: a fact the owner accepted from a proposal made from their feedback on an answer. The answer and the reason are kept with it."""
    if reason is not None and reason not in FEEDBACK_REASONS:
        raise CoreError("invalid_request")
    provenance["from_feedback"] = True
    if from_answer is not None:  # the answer the owner's feedback was about, so the fact can be traced back to it
        provenance["from_answer"] = from_answer
    if reason is not None:
        provenance["reason"] = reason
    return provenance


def _clean(text: str) -> str:
    if not text.strip() or len(text) > MAX_TEXT or any(ord(ch) < FIRST_PRINTABLE for ch in text):
        raise CoreError("invalid_request")
    return text.strip()


def matches(text: str, query: str) -> bool:
    """Deterministic: every word of the query appears in the text, ignoring case. An empty query matches everything."""
    folded = text.casefold()
    return all(word in folded for word in query.casefold().split())


def _topic_key(topic: str | None) -> str:
    if topic is None:
        return ""
    return " ".join(unicodedata.normalize("NFC", topic).casefold().split())


def _preview_terms(question: str, *, accepted_task: bool = False) -> tuple[str, str]:
    """Normalize one owner topic query; task objectives already have their own wire limit."""
    if not accepted_task and len(question) > MAX_CONTEXT_QUERY:
        raise CoreError("invalid_request")
    if accepted_task:
        question = question.replace("\r\n", "\n").replace("\r", "\n").replace("\n", ". ").replace("\t", " ")
    if any(ord(char) < FIRST_PRINTABLE for char in question):
        raise CoreError("invalid_request")
    punctuation = ' .,:;?!()"“”'
    exact = _topic_key(question).strip(punctuation)
    if not exact:
        raise CoreError("invalid_request")
    # Keep a boundary across sentence separators so unrelated adjacent words cannot form a topic.
    phrases = []
    for sentence in re.split(r"[.!?;]+(?:\s+|$)", exact):
        words = [word.strip(punctuation) for word in sentence.split()]
        phrases.append(" ".join(word or "\n" for word in words))
    return exact, " " + " \n ".join(phrases) + " "


_DELETION_CURSOR = re.compile(r"[0-9]{1,18}")


def _deletion_cursor(cursor: str | None) -> int | None:
    """The sequence number a deletions page resumes after; anything other than digits is an invalid request, never a guess."""
    if cursor is None:
        return None
    if not _DELETION_CURSOR.fullmatch(cursor):
        raise CoreError("invalid_request")
    return int(cursor)


class MemoryStore:
    """Persistent store of owner memories in SQLite, with versioned records, expiry and deletion."""

    def __init__(
        self,
        path: Path,
        key: str | None,
        clock: Callable[[], datetime] = _now,
        known_source: Callable[[str], bool] | None = None,
        *,
        source_binding: Callable[[str], SourceBinding | None] | None = None,
    ) -> None:
        self._clock, self._lock = clock, threading.RLock()
        self._page_key = secrets.token_bytes(32)
        self._source_binding = source_binding
        self._known_source = known_source or (lambda _source_id: False)  # no evidence store: a memory cannot cite a source
        self._conn = connect(path, key)
        self._conn.create_function("atlas_topic_key", 1, _topic_key, deterministic=True)
        self._conn.isolation_level = None
        self._cleanup_pending = True  # a previous process may have committed a deletion before it could truncate the WAL
        with self._lock:
            if self._conn.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:  # refuse BEFORE any DDL: an older app must not alter a newer store
                self._conn.close()
                raise CoreError("conflict")
            self._conn.execute("PRAGMA secure_delete = ON")  # deleted rows are overwritten in the file, not only unlinked
            self._conn.executescript(_SCHEMA)
            self._ensure_topic_column()
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _ensure_topic_column(self) -> None:
        # Compatible additive column: older binaries name their inserted columns and still delete the entire row.
        # Acquire the write lock before inspecting the table so concurrent starts cannot perform this ALTER twice.
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(memories)").fetchall()}
            if "topic" not in columns:
                self._conn.execute("ALTER TABLE memories ADD COLUMN topic TEXT")
            if "category" not in columns:
                self._conn.execute("ALTER TABLE memories ADD COLUMN category TEXT")
            self._conn.execute("COMMIT")
        finally:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()

    # -- reading ----------------------------------------------------------------------------------------------------------------------------
    def _history(self, memory_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT version, text, provenance, confidence, replaced_at FROM memory_versions WHERE memory_id=? ORDER BY version", (memory_id,)
        ).fetchall()
        return [
            {
                "version": r["version"],
                "text": r["text"],
                "provenance": json.loads(r["provenance"]),
                "confidence": r["confidence"],
                "replaced_at": r["replaced_at"],
            }
            for r in rows
        ]

    def _view(self, row: Any, *, include_history: bool = True) -> dict[str, Any]:
        return {
            "memory_id": row["memory_id"],
            "text": row["text"],
            **({"topic": row["topic"]} if row["topic"] is not None else {}),
            **({"category": row["category"]} if row["category"] is not None else {}),
            "provenance": json.loads(row["provenance"]),
            "confidence": row["confidence"],
            "version": row["version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "expires_at": row["expires_at"],
            "history": self._history(row["memory_id"]) if include_history else [],
        }

    @staticmethod
    def _bound_source(provenance: dict[str, Any]) -> tuple[str, SourceBinding | None] | None:
        if provenance.get("kind") != "source":
            return None
        raw = provenance.get("_binding")
        binding = (raw[0], raw[1]) if isinstance(raw, list) and len(raw) == BINDING_FIELD_COUNT and all(isinstance(part, str) for part in raw) else None
        return provenance["source_id"], binding

    def _prior_provenance(self, memory_ids: Iterable[str]) -> dict[str, list[str]]:
        """The stored provenance of every earlier version of these memories, from one query per chunk of ids (not one per memory)."""
        ids = list(dict.fromkeys(memory_ids))
        found: dict[str, list[str]] = {}
        for start in range(0, len(ids), PROVENANCE_CHUNK):
            chunk = ids[start : start + PROVENANCE_CHUNK]
            marks = ",".join("?" * len(chunk))
            for row in self._conn.execute(f"SELECT memory_id, provenance FROM memory_versions WHERE memory_id IN ({marks})", chunk):  # nosec B608 - only '?' marks are interpolated; values are bound
                found.setdefault(row["memory_id"], []).append(row["provenance"])
        return found

    def _source_provenance(
        self, view: dict[str, Any], *, current_only: bool, prior: Mapping[str, list[str]] | None = None
    ) -> set[tuple[str, SourceBinding | None]]:
        records = [record["provenance"] for record in (view, *view["history"])]
        if current_only:
            # Recall must preserve earlier-source privacy without reading earlier fact text. `prior` is the batch read by _prior_provenance.
            stored = (
                prior.get(view["memory_id"], [])
                if prior is not None
                else [
                    row["provenance"] for row in self._conn.execute("SELECT provenance FROM memory_versions WHERE memory_id=?", (view["memory_id"],)).fetchall()
                ]
            )
            records += [json.loads(text) for text in stored]
        return {source for provenance in records if (source := self._bound_source(provenance)) is not None}

    @staticmethod
    def _public_view(view: dict[str, Any]) -> dict[str, Any]:
        for record in (view, *view["history"]):
            record["provenance"].pop("_binding", None)
        return view

    def _can_deliver(self, view: dict[str, Any], cited: set[tuple[str, SourceBinding | None]]) -> bool:
        if self._source_binding is not None:
            if not all(binding is not None and self._source_binding(source_id) == binding for source_id, binding in cited):
                return False
        elif not all(self._known_source(source_id) for source_id, _ in cited):
            return False
        expiry = view["expires_at"]
        return expiry is None or _when(expiry) > self._clock()

    def _visible_view(self, row: Any) -> dict[str, Any]:
        view = self._view(row)
        if not self._can_deliver(view, self._source_provenance(view, current_only=False)):
            raise CoreError("not_found")
        return self._public_view(view)

    def _current(self, memory_id: str) -> Any:
        """The memory, unless it does not exist or has expired (an expired memory is treated as gone, and is removed by the sweep)."""
        row = self._conn.execute("SELECT * FROM memories WHERE memory_id=?", (memory_id,)).fetchone()
        if row is None or (row["expires_at"] is not None and _when(row["expires_at"]) <= self._clock()):
            raise CoreError("not_found")
        return row

    def get(self, memory_id: str) -> dict[str, Any]:
        """Return the visible view of one memory, sweeping expired entries first."""
        with self._lock:
            self._sweep()
            return self._visible_view(self._current(memory_id))

    def versions(self, memory_ids: Iterable[str]) -> dict[str, int]:
        """The stored version of each of these memories that still exists. No fact text is read."""
        with self._lock:
            rows = {key: self._conn.execute("SELECT version FROM memories WHERE memory_id=?", (key,)).fetchone() for key in memory_ids}
            return {key: row["version"] for key, row in rows.items() if row is not None}

    def source_evidence(self, memory_id: str, version: int) -> dict[str, Any]:
        """Resolve the requested memory version's private evidence without reading any saved fact text."""
        with self._lock:
            self._sweep()
            current = self._conn.execute("SELECT memory_id, version, provenance, expires_at FROM memories WHERE memory_id=?", (memory_id,)).fetchone()
            if current is None:
                raise CoreError("not_found")
            view = {"memory_id": memory_id, "provenance": json.loads(current["provenance"]), "expires_at": current["expires_at"], "history": []}
            if not self._can_deliver(view, self._source_provenance(view, current_only=True)):
                raise CoreError("not_found")
            row = (
                current
                if current["version"] == version
                else self._conn.execute("SELECT provenance FROM memory_versions WHERE memory_id=? AND version=?", (memory_id, version)).fetchone()
            )
            if row is None:
                raise CoreError("not_found")
            evidence = json.loads(row["provenance"]).get("evidence")
            if not isinstance(evidence, dict):
                raise CoreError("not_found")
            return evidence

    def _matching_rows(self, query: str, query_key: str, exact_topic: bool, category: str | None) -> list[Any]:
        """The stored rows for an exact topic or a category, narrowed to those whose text or topic matches the query, newest first."""
        if exact_topic:
            # The sqlite result contains just the exact topic's rows, never unrelated current fact text.
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE topic IS NOT NULL AND atlas_topic_key(topic)=? ORDER BY updated_at DESC, memory_id",
                (query_key,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE (? IS NULL OR category=?) ORDER BY updated_at DESC, memory_id",
                (category, category),
            ).fetchall()
        return [row for row in rows if exact_topic or matches(row["text"], query) or (row["topic"] and matches(row["topic"], query))]

    def _visible_matches(self, matching: list[Any], source_id: str | None, current_only: bool) -> list[dict[str, Any]]:
        """The matches that the owner's source filter keeps, that may still be delivered and that have not expired by the check time."""
        prior = self._prior_provenance(row["memory_id"] for row in matching) if current_only else None
        found = []
        for row in matching:
            view = self._view(row, include_history=not current_only)
            cited = self._source_provenance(view, current_only=current_only, prior=prior)
            if source_id is None or any(identifier == source_id for identifier, _ in cited):
                found.append((view, cited))
        # Recheck expiry and provenance after assembling the matches, before any result leaves the store.
        visible = [view for view, cited in found if self._can_deliver(view, cited)]
        checked_at = self._clock()
        return [item for item in visible if item["expires_at"] is None or _when(item["expires_at"]) > checked_at]

    def search(
        self,
        query: str = "",
        source_id: str | None = None,
        *,
        current_only: bool = False,
        exact_topic: bool = False,
        category: str | None = None,
        limit: int | None = MAX_LISTED,
    ) -> dict[str, Any]:
        """Find current matches; Settings may include history, while Ask reads only current fact text."""
        if category is not None and (category not in MEMORY_CATEGORIES or current_only or exact_topic):
            raise CoreError("invalid_request")
        with self._lock:
            self._sweep()
            query_key = _topic_key(query)
            if exact_topic and (not current_only or not query_key or source_id is not None):
                raise CoreError("invalid_request")
            matching = self._matching_rows(query, query_key, exact_topic, category)
            visible = self._visible_matches(matching, source_id, current_only)
            # limit=None is for in-process callers that must see every match (the due-date query); the default keeps the listing cap.
            shown = visible if limit is None else visible[:limit]
            return {"items": [self._public_view(item) for item in shown], "truncated": limit is not None and len(visible) > limit}

    def _settings_cursor(self, memory_id: str, query: str, category: str | None) -> str:
        criteria = json.dumps([memory_id, query, category, self._conn.total_changes], ensure_ascii=True).encode("ascii")
        token = hmac.new(self._page_key, criteria, hashlib.sha256).hexdigest()
        return f"{memory_id}:{token}"

    def _settings_after(self, query: str, category: str | None, cursor: str | None) -> tuple[str | None, str | None]:
        if cursor is None:
            return None, None
        if not _SETTINGS_CURSOR.fullmatch(cursor):
            raise CoreError("conflict")
        memory_id, _, _ = cursor.partition(":")
        if not hmac.compare_digest(cursor, self._settings_cursor(memory_id, query, category)):
            raise CoreError("conflict")
        try:
            row = self._current(memory_id)
            self._visible_view(row)
        except CoreError:
            raise CoreError("conflict") from None
        return row["updated_at"], memory_id

    def _settings_matches(self, rows: Any, query: str) -> list[tuple[dict[str, Any], Any]]:
        """Rows that match the query and can be delivered, up to one page past the page size (enough to know there is more)."""
        found = []
        for row in rows:
            if not matches(row["text"], query) and not (row["topic"] and matches(row["topic"], query)):
                continue
            view = self._view(row)
            cited = self._source_provenance(view, current_only=False)
            if self._can_deliver(view, cited):
                found.append((view, cited))
                if len(found) > SETTINGS_PAGE_SIZE:
                    break
        return found

    def settings_page(self, query: str, category: str | None = None, cursor: str | None = None) -> dict[str, Any]:
        """Review one page of owner-visible facts. The cursor is invalid after edits, expiry, restart or a different filter."""
        if category is not None and category not in MEMORY_CATEGORIES:
            raise CoreError("invalid_request")
        with self._lock:
            self._sweep()
            updated, memory_id = self._settings_after(query, category, cursor)
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE (? IS NULL OR category=?) AND "
                "(? IS NULL OR updated_at<? OR (updated_at=? AND memory_id>?)) "
                "ORDER BY updated_at DESC, memory_id",
                (category, category, updated, updated, updated, memory_id),
            )
            found = self._settings_matches(rows, query)
            visible = [view for view, cited in found if self._can_deliver(view, cited)]
            now = self._clock()
            page = [view for view in visible if view["expires_at"] is None or _when(view["expires_at"]) > now][:SETTINGS_PAGE_SIZE]
            more = len(found) > SETTINGS_PAGE_SIZE
            result: dict[str, Any] = {"items": [self._public_view(view) for view in page], "truncated": more}
            if more and page:
                result["next_cursor"] = self._settings_cursor(page[-1]["memory_id"], query, category)
            return result

    def context_preview(self, question: str, *, accepted_task: bool = False) -> dict[str, Any]:
        """Relevant named facts for one question; never edits a task, prompt, or history."""
        try:
            exact, phrases = _preview_terms(question, accepted_task=accepted_task)
        except CoreError:
            if not accepted_task:
                raise
            return {"items": [], "truncated": False}
        with self._lock:
            self._sweep()
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE topic IS NOT NULL AND "
                "(atlas_topic_key(topic)=? OR "
                "(instr(atlas_topic_key(topic), ' ') > 0 AND instr(?, ' ' || atlas_topic_key(topic) || ' ') > 0)) "
                "ORDER BY (atlas_topic_key(topic)=?) DESC, length(atlas_topic_key(topic)) DESC, updated_at DESC, memory_id",
                (exact, phrases, exact),
            ).fetchall()
            prior = self._prior_provenance(row["memory_id"] for row in rows)
            found = []
            for row in rows:
                view = self._view(row, include_history=False)
                cited = self._source_provenance(view, current_only=True, prior=prior)
                if self._can_deliver(view, cited):
                    found.append((view, cited))
            # The preview never opens old fact text and all matched source grants must still be current at handoff.
            visible = [view for view, cited in found if self._can_deliver(view, cited)]
            now = self._clock()
            visible = [row for row in visible if row["expires_at"] is None or _when(row["expires_at"]) > now]
            return {"items": [self._public_view(item) for item in visible[:MAX_LISTED]], "truncated": len(visible) > MAX_LISTED}

    def relevant_facts(self, text: str) -> list[dict[str, Any]]:
        """PRD-P05: the current facts that bear on one chat question, for the local model. A topic whose every word is in the text comes first, then the
        owner's own preferences (they apply to a question worded in any way). A preference about a named person is used only when the person is named.
        Expired, deleted and withdrawn-source facts are never returned, only the current value of a corrected one, and no history."""
        words = {word.rstrip("s") for word in re.findall(r"\w+", _topic_key(text))}
        with self._lock:
            self._sweep()
            rows = self._conn.execute("SELECT * FROM memories ORDER BY updated_at DESC, memory_id").fetchall()
            named: list[dict[str, Any]] = []
            general: list[dict[str, Any]] = []
            candidates: list[tuple[Any, bool]] = []
            for row in rows:
                topic = _topic_key(row["topic"])
                person = topic.startswith(PERSON_TOPIC)
                wanted = {word.rstrip("s") for word in re.findall(r"\w+", topic[len(PERSON_TOPIC) :] if person else topic)}
                matched = bool(wanted) and wanted <= words
                if not matched and (person or row["category"] != "preference"):
                    continue
                candidates.append((row, matched))
            prior = self._prior_provenance(row["memory_id"] for row, _ in candidates)
            for row, matched in candidates:
                view = self._view(row, include_history=False)
                if self._can_deliver(view, self._source_provenance(view, current_only=True, prior=prior)):
                    (named if matched else general).append(self._public_view(view))
            return [*named, *general][:MAX_CHAT_FACTS]

    def context_source_priority(self, question: str, eligible: frozenset[str]) -> tuple[str, ...]:
        """Source-backed relevance hints only. Never read or return a saved fact, topic, or historic text."""
        if not eligible or self._source_binding is None:
            return ()
        try:
            exact, phrases = _preview_terms(question, accepted_task=True)
        except CoreError:
            return ()
        with self._lock:
            rows = self._conn.execute(
                "SELECT provenance, expires_at FROM memories WHERE topic IS NOT NULL AND version=1 AND confidence='confirmed' AND "
                "(atlas_topic_key(topic)=? OR "
                "(instr(atlas_topic_key(topic), ' ') > 0 AND instr(?, ' ' || atlas_topic_key(topic) || ' ') > 0)) "
                "ORDER BY (atlas_topic_key(topic)=?) DESC, length(atlas_topic_key(topic)) DESC, updated_at DESC, memory_id",
                (exact, phrases, exact),
            )
            ranked: dict[str, None] = {}
            for row in rows:
                binding = self._bound_source(json.loads(row["provenance"]))
                if binding is not None and binding[0] in eligible and self._can_deliver(dict(row), {binding}):
                    ranked.setdefault(binding[0], None)
                if len(ranked) == len(eligible):
                    break
            return tuple(ranked)

    def privacy_matches(self, source_id: str) -> dict[str, Any]:
        """Match current and prior source provenance without exposing source text or memory text, even after withdrawal."""
        cap = 100
        with self._lock:
            self._sweep()
            rows = self._conn.execute(
                "SELECT m.memory_id, m.version, m.expires_at FROM memories m WHERE m.memory_id IN ("
                "SELECT memory_id FROM ("
                "SELECT memory_id, provenance FROM memories UNION ALL "
                "SELECT memory_id, provenance FROM memory_versions"
                ") WHERE json_extract(provenance, '$.kind')='source' AND json_extract(provenance, '$.source_id')=? "
                ") ORDER BY m.memory_id LIMIT ?",
                (source_id, cap + 1),
            ).fetchall()
        truncated = len(rows) > cap
        reviewed = [(row["memory_id"], row["version"], row["expires_at"]) for row in rows[:cap]]
        stamp = hashlib.sha256(json.dumps([source_id, reviewed, truncated], separators=(",", ":")).encode()).hexdigest()
        return {"memory_ids": [row[0] for row in reviewed], "truncated": truncated, "snapshot": stamp}

    def deletions(self, cursor: str | None = None) -> dict[str, Any]:
        """Report content-free deletion receipts only once the store has confirmed local cleanup, newest first. `cursor` is the `next_cursor` of the page
        before: the sequence number of its last receipt. Receipts are never edited, so a cursor stays valid."""
        after = _deletion_cursor(cursor)
        with self._lock:
            self._sweep()
            if self._cleanup_pending:
                raise CoreError("timeout")
            rows = self._conn.execute(
                "SELECT seq, memory_id, deleted_at, versions_removed, reason FROM deletions WHERE (? IS NULL OR seq < ?) ORDER BY seq DESC LIMIT ?",
                (after, after, MAX_LISTED + 1),
            ).fetchall()
        shown = [dict(r) for r in rows[:MAX_LISTED]]
        page: dict[str, Any] = {"items": [{k: v for k, v in row.items() if k != "seq"} for row in shown], "truncated": len(rows) > MAX_LISTED}
        if page["truncated"]:
            page["next_cursor"] = str(shown[-1]["seq"])
        return page

    def goal_plan(self, memory_id: str) -> tuple[int, dict[str, Any]]:
        """UC-051: the plan kept beside one goal, with its version; version 0 and an empty plan when none was saved yet."""
        with self._lock:
            row = self._conn.execute("SELECT version, plan FROM goal_plans WHERE memory_id=?", (memory_id,)).fetchone()
            return (0, {}) if row is None else (row["version"], json.loads(row["plan"]))

    # -- writing ----------------------------------------------------------------------------------------------------------------------------
    def _expiry(self, expires_at: str | None) -> str | None:
        if expires_at is None:
            return None
        moment = _when(expires_at)
        if moment <= self._clock():
            raise CoreError("invalid_request")  # an expiry in the past is a deletion: the owner asks for that directly
        return moment.astimezone(UTC).isoformat()

    def _remember_provenance(self, source: dict[str, str] | None, cited: tuple[dict[str, Any], str] | None) -> dict[str, Any]:
        provenance: dict[str, Any] = {"kind": "owner_statement"}
        if cited is not None and (source is None or self._source_binding is None):
            raise CoreError("invalid_request")
        if source is not None:
            source_id = source["source_id"]
            provenance = {"kind": "source", "source_id": source_id, **({"location": source["location"]} if source.get("location") else {})}
            if self._source_binding is not None:
                binding = self._source_binding(source_id)
                if binding is None:
                    raise CoreError("not_found")
                if cited is not None:
                    evidence, original_grant = cited
                    if binding[0] != original_grant:
                        raise CoreError("source_denied")
                    if evidence["source_id"] != source_id or evidence["version_sha256"] != binding[1]:
                        raise CoreError("conflict")
                    provenance["evidence"] = evidence
                provenance["_binding"] = list(binding)
            elif not self._known_source(source_id):
                raise CoreError("not_found")
        return provenance

    def remember(  # noqa: PLR0913 - the owner-check port joins the existing keyword-only write arguments
        self,
        text: str,
        *,
        confidence: str = "confirmed",
        source: dict[str, str] | None = None,
        expires_at: str | None = None,
        topic: str | None = None,
        category: str | None = None,
        cited: tuple[dict[str, Any], str] | None = None,
        from_feedback: bool = False,
        from_answer: str | None = None,
        reason: str | None = None,
        owner_active: Callable[[], bool] = lambda: True,
    ) -> dict[str, Any]:
        """A new memory. Without a source it is the owner's own statement; with one it cites that source, which must exist in the Core's evidence store now.
        `owner_active` is re-checked inside the write transaction, immediately before COMMIT; a revoked owner rolls the insert back."""
        text = _clean(text)
        if topic is not None:
            if len(topic) > MAX_TOPIC:
                raise CoreError("invalid_request")
            topic = _clean(topic)
        if confidence not in CONFIDENCE or (category is not None and category not in MEMORY_CATEGORIES):
            raise CoreError("invalid_request")
        provenance = self._remember_provenance(source, cited)
        if from_feedback:  # PRD-P05: proposed from the owner's feedback on an answer, and accepted by the owner
            if source is not None:
                raise CoreError("invalid_request")
            provenance = _feedback_provenance(provenance, from_answer, reason)
        elif reason is not None or from_answer is not None:
            raise CoreError("invalid_request")
        with self._lock:
            self._sweep()
            expiry, at = self._expiry(expires_at), self._clock().isoformat()
            memory_id = "mem-" + secrets.token_hex(8)
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO memories (memory_id, text, provenance, confidence, version, created_at, updated_at, expires_at, topic, category) VALUES (?,?,?,?,1,?,?,?,?,?)",
                    (memory_id, text, json.dumps(provenance, sort_keys=True), confidence, at, at, expiry, topic, category),
                )
                stored = self._visible_view(self._current(memory_id))
                if not owner_active():  # revoked inside the transaction: nothing is committed
                    raise CoreError("forbidden")
                self._conn.execute("COMMIT")
                return stored
            finally:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")

    def save_goal_plan(self, memory_id: str, expected_version: int, plan: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> int:
        """UC-051: replace one goal's plan, only at the version the owner saw. The goal must be current and readable now.
        `owner_active` is re-checked inside the transaction, immediately before COMMIT; a revoked owner changes nothing."""
        with self._lock:
            self._sweep()
            row = self._current(memory_id)
            self._visible_view(row)
            if row["category"] != "goal":
                raise CoreError("not_found")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if self.goal_plan(memory_id)[0] != expected_version:
                    raise CoreError("conflict")
                self._conn.execute(
                    "INSERT OR REPLACE INTO goal_plans (memory_id, version, plan) VALUES (?,?,?)",
                    (memory_id, expected_version + 1, json.dumps(plan, sort_keys=True)),
                )
                if not owner_active():
                    raise CoreError("forbidden")
                self._conn.execute("COMMIT")
                return expected_version + 1
            finally:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")

    def replace_commitment(
        self, old_id: str, text: str, topic: str, category: str, expected_version: int | None = None, *, owner_active: Callable[[], bool] = lambda: True
    ) -> dict[str, Any]:
        """Replace one owner commitment with a new one in ONE transaction: the new record is inserted and the old record (with its history)
        is removed, or neither happens. A crash or error between the two steps rolls both back, so exactly one active record remains.
        The owner's own provenance is kept; the deletion receipt is written in the same transaction.
        `owner_active` is re-checked inside the transaction, immediately before COMMIT; a revoked owner rolls both steps back."""
        text = _clean(text)
        topic = _clean(topic)
        if len(topic) > MAX_TOPIC or category not in MEMORY_CATEGORIES:
            raise CoreError("invalid_request")
        provenance = self._remember_provenance(None, None)
        with self._lock:
            self._sweep()
            if self._conn.execute("SELECT 1 FROM memories WHERE memory_id=?", (old_id,)).fetchone() is None:
                raise CoreError("not_found")
            at = self._clock().isoformat()
            new_id = "mem-" + secrets.token_hex(8)
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                current = self._conn.execute("SELECT version FROM memories WHERE memory_id=?", (old_id,)).fetchone()
                if current is None:
                    raise CoreError("not_found")
                if expected_version is not None and current[0] != expected_version:
                    raise CoreError("conflict")  # the record changed (for example an owner correction) since the owner read it: nothing is replaced
                self._conn.execute(
                    "INSERT INTO memories (memory_id, text, provenance, confidence, version, created_at, updated_at, expires_at, topic, category) VALUES (?,?,?,?,1,?,?,?,?,?)",
                    (new_id, text, json.dumps(provenance, sort_keys=True), "confirmed", at, at, None, topic, category),
                )
                self._between_replace_steps()  # test seam: a failure here must leave the old record in place and no new one
                prior = self._conn.execute("DELETE FROM memory_versions WHERE memory_id=?", (old_id,)).rowcount
                self._conn.execute("DELETE FROM memories WHERE memory_id=?", (old_id,))
                self._conn.execute(
                    "INSERT INTO deletions (memory_id, deleted_at, versions_removed, reason) VALUES (?,?,?,?)", (old_id, at, prior + 1, "owner_request")
                )
                stored = self._visible_view(self._current(new_id))
                if not owner_active():  # revoked inside the transaction: the old record stays and no new one is written
                    raise CoreError("forbidden")
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
            self._cleanup_pending = True
            self._compact_deleted_pages()  # the receipt is already committed; a pending WAL cleanup is not a failed replacement
            return {**stored, "replaces": old_id}

    def _between_replace_steps(self) -> None:
        """Overridden only by tests to force a failure between the insert and the removal."""
        return None

    def correct(
        self,
        memory_id: str,
        expected_version: int,
        text: str,
        *,
        from_feedback: bool = False,
        from_answer: str | None = None,
        reason: str | None = None,
        owner_active: Callable[[], bool] = lambda: True,
    ) -> dict[str, Any]:
        """The owner's correction: the prior value, provenance and confidence become a version in the history (never rewritten), and the corrected value is
        current, owner-confirmed, with `owner_correction` provenance. A correction accepted from feedback on an answer also keeps that answer and the reason
        (PRD-P05). A stale version is a conflict; the same text again is a conflict (nothing to correct).
        `owner_active` is re-checked inside the transaction, immediately before COMMIT; a revoked owner rolls the correction back."""
        text = _clean(text)
        if (reason is not None or from_answer is not None) and not from_feedback:
            raise CoreError("invalid_request")
        provenance = {"kind": "owner_correction"}
        if from_feedback:
            provenance = _feedback_provenance(provenance, from_answer, reason)
        with self._lock:
            self._sweep()
            row = self._current(memory_id)
            self._visible_view(row)
            if row["version"] != expected_version or row["text"] == text:
                raise CoreError("conflict")
            at = self._clock().isoformat()
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO memory_versions (memory_id, version, text, provenance, confidence, replaced_at) VALUES (?,?,?,?,?,?)",
                    (memory_id, row["version"], row["text"], row["provenance"], row["confidence"], at),
                )
                self._conn.execute(
                    "UPDATE memories SET text=?, provenance=?, confidence='confirmed', version=?, updated_at=? WHERE memory_id=?",
                    (text, json.dumps(provenance, sort_keys=True), row["version"] + 1, at, memory_id),
                )
                if not owner_active():  # revoked inside the transaction: the prior value stays and no history row is kept
                    raise CoreError("forbidden")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            return self._visible_view(self._current(memory_id))

    def set_expiry(
        self,
        memory_id: str,
        expected_version: int,
        expires_at: str | None,
        *,
        reviewed: dict[str, str | None] | None = None,
        owner_active: Callable[[], bool] = lambda: True,
    ) -> dict[str, Any]:
        """Set (or, with None, clear) when the memory expires. It is not a correction: the value and version stay as they are.
        `owner_active` is re-checked inside the transaction, immediately before COMMIT; a revoked owner leaves the expiry unchanged."""
        with self._lock:
            self._sweep()
            row = self._current(memory_id)
            self._visible_view(row)
            if row["version"] != expected_version:
                raise CoreError("conflict")
            if reviewed is not None:
                old = row["expires_at"]
                preview = reviewed["expires_at"]
                if (None if old is None else _when(old)) != (None if preview is None else _when(preview)):
                    raise CoreError("conflict")
            expiry = self._expiry(expires_at)
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute("UPDATE memories SET expires_at=?, updated_at=? WHERE memory_id=?", (expiry, self._clock().isoformat(), memory_id))
                if not owner_active():  # revoked inside the transaction: nothing is committed
                    raise CoreError("forbidden")
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
            return self._visible_view(self._current(memory_id))

    def delete(self, memory_ids: Iterable[str], reason: str = "owner_request", *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Delete these memories and their history in one transaction. Return a receipt only after SQLite confirms WAL cleanup. Report an absent ID
        as not found."""
        with self._lock:
            if not owner_active():
                raise CoreError("forbidden")
            self._sweep()
            receipt = self._remove(list(dict.fromkeys(memory_ids)), reason, owner_active=owner_active)
            self._compact_deleted_pages()
            if self._cleanup_pending:
                raise CoreError("timeout")  # the row is gone, but SQLite has not yet confirmed the local WAL copy is gone
            return {**receipt, "residual_copies": "none"}

    def delete_at_version(
        self, memory_id: str, expected_version: int, reason: str = "owner_request", *, owner_active: Callable[[], bool] = lambda: True
    ) -> dict[str, Any]:
        """Delete one memory only if it is still at expected_version, checked under the store lock. Every change to a memory's text bumps its
        version, so a record corrected since the owner read it is a conflict and nothing is removed.
        `owner_active` is re-checked inside the removal transaction, immediately before COMMIT; a revoked owner removes nothing."""
        with self._lock:
            row = self._conn.execute("SELECT version FROM memories WHERE memory_id=?", (memory_id,)).fetchone()
            if row is None:
                raise CoreError("not_found")
            if row["version"] != expected_version:
                raise CoreError("conflict")
            receipt = self._remove([memory_id], reason, owner_active=owner_active)
            self._compact_deleted_pages()
            if self._cleanup_pending:
                raise CoreError("timeout")
            return {**receipt, "residual_copies": "none"}

    def delete_reviewed_source(self, memory_ids: list[str], review: dict[str, str], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Validate the reviewed source snapshot and delete under the same store lock."""
        with self._lock:
            if not owner_active():
                raise CoreError("forbidden")
            latest = self.privacy_matches(review["source_id"])
            if not secrets.compare_digest(latest["snapshot"], review["snapshot"]) or set(memory_ids) != set(latest["memory_ids"]):
                raise CoreError("conflict")
            receipt = self._remove(memory_ids, "owner_request", owner_active=owner_active)
            self._compact_deleted_pages()
            if self._cleanup_pending:
                raise CoreError("timeout")
            return {**receipt, "residual_copies": "none"}

    def _remove(self, memory_ids: list[str], reason: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        if not owner_active():
            raise CoreError("forbidden")
        at = self._clock().isoformat()
        deleted, missing, versions = [], [], 0
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            for memory_id in memory_ids:
                if self._conn.execute("SELECT 1 FROM memories WHERE memory_id=?", (memory_id,)).fetchone() is None:
                    missing.append(memory_id)
                    continue
                prior = self._conn.execute("DELETE FROM memory_versions WHERE memory_id=?", (memory_id,)).rowcount
                self._conn.execute("DELETE FROM memories WHERE memory_id=?", (memory_id,))
                self._conn.execute(
                    "INSERT INTO deletions (memory_id, deleted_at, versions_removed, reason) VALUES (?,?,?,?)", (memory_id, at, prior + 1, reason)
                )
                deleted.append(memory_id)
                versions += prior + 1
            if not owner_active():
                raise CoreError("forbidden")
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        if deleted:
            self._cleanup_pending = True
        return {"deleted": deleted, "not_found": missing, "deleted_at": at, "versions_removed": versions}

    def _compact_deleted_pages(self) -> None:
        if not self._cleanup_pending:
            return
        timeout = self._conn.execute("PRAGMA busy_timeout").fetchone()[0]
        try:
            self._conn.execute("PRAGMA busy_timeout = 0")  # a reader must not stall the Core's maintenance thread
            busy, _, _ = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            self._cleanup_pending = bool(busy)
        finally:
            self._conn.execute(f"PRAGMA busy_timeout = {timeout:d}")

    def _sweep(self) -> list[str]:
        """Delete every memory whose expiry has passed (with its history), each with an `expired` receipt."""
        now = self._clock()
        due = [
            r["memory_id"]
            for r in self._conn.execute("SELECT memory_id, expires_at FROM memories WHERE expires_at IS NOT NULL").fetchall()
            if _when(r["expires_at"]) <= now
        ]
        if due:
            self._remove(due, "expired")
        self._compact_deleted_pages()
        return due

    def purge_expired(self) -> list[str]:
        """Run by the Core's background tick: expired memories are deleted even if nobody reads memory."""
        with self._lock:
            return self._sweep()


class MemoryPort(Protocol):
    """What the API needs for the owner's governed memory (implemented by `memory.MemoryStore`)."""

    def remember(
        self,
        text: str,
        *,
        confidence: str = "confirmed",
        source: dict[str, str] | None = None,
        expires_at: str | None = None,
        topic: str | None = None,
        category: str | None = None,
        cited: tuple[dict[str, Any], str] | None = None,
    ) -> dict[str, Any]:
        """Record a new memory with its text, topic, category and source, and return the stored view."""

    def search(
        self,
        query: str = "",
        source_id: str | None = None,
        *,
        current_only: bool = False,
        exact_topic: bool = False,
        category: str | None = None,
        limit: int | None = 200,
    ) -> dict[str, Any]:
        """Search stored memories for the query and return the matching views."""

    def settings_page(self, query: str, category: str | None = None, cursor: str | None = None) -> dict[str, Any]:
        """Return one page of memory settings matching the query, optionally filtered by category."""

    def versions(self, memory_ids: Iterable[str]) -> dict[str, int]:
        """Return the current version number of each of the given memories."""

    def source_evidence(self, memory_id: str, version: int) -> dict[str, Any]:
        """Return the recorded source evidence for one version of a memory."""

    def context_preview(self, question: str, *, accepted_task: bool = False) -> dict[str, Any]:
        """Preview which memories would be used as context for a question, without using them."""

    def relevant_facts(self, text: str) -> list[dict[str, Any]]:
        """Return the stored facts that are relevant to the given text."""

    def correct(self, memory_id: str, expected_version: int, text: str) -> dict[str, Any]:
        """Replace a memory's text with a corrected version, if the expected version still matches."""

    def set_expiry(self, memory_id: str, expected_version: int, expires_at: str | None, *, reviewed: dict[str, str | None] | None = None) -> dict[str, Any]:
        """Set or clear a memory's expiry time, if the expected version still matches."""

    def delete(self, memory_ids: Any, reason: str = "owner_request", *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Delete one or more memories for the given reason, unless the owner is no longer active."""

    def replace_commitment(self, old_id: str, text: str, topic: str, category: str, expected_version: int | None = None) -> dict[str, Any]:
        """Replace an existing commitment memory with new text, keeping the version check."""

    def delete_at_version(self, memory_id: str, expected_version: int, reason: str = "owner_request") -> dict[str, Any]:
        """Delete a memory only if it is still at the expected version."""

    def delete_reviewed_source(self, memory_ids: list[str], review: dict[str, str], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Delete the memories that came from a reviewed source, once the owner is confirmed active."""

    def privacy_matches(self, source_id: str) -> dict[str, Any]:
        """Report which stored memories match a source, for privacy review."""

    def deletions(self, cursor: str | None = None) -> dict[str, Any]:
        """Return one page of the record of deleted memories."""

    def get(self, memory_id: str) -> dict[str, Any]:
        """Return the memory with this id as a dictionary."""
