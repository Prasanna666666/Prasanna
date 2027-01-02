"""The task pipeline: policy, retrieval, model, verification, in that order, each step checkpointed so a restart resumes instead of repeating.

Nothing here talks HTTP and nothing here touches a database directly: the API calls this service, and this service uses the task store, the policy gate and the
evidence checks.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from . import ask_workforce, chat_plan, chat_web_tool, entries, findings, goal_workflow, insights, occasions, pages, skill_calls, skill_registry, task_outcome
from .answer import (
    NO_EVIDENCE_TEXT,
    NO_MODEL_TEXT,
    AnswerInput,
    build_envelope,
    denied_envelope,
    find_conflict_groups,
    holds,
    plain_reply,
    recheck_saved_answer,
    says_not_found,
    standing,
    stopped_envelope,
    talk_reply,
    with_missing_citations,
    withheld_envelope,
)
from .attachment_answer import _check_reviewed_text
from .contracts import validate
from .coverage import Provider as CoverageProvider
from .coverage import build_coverage, required_limitations
from .documents import RESULT_LIMIT as PER_SOURCE_RESULT_LIMIT
from .egress import Denied, EgressGateway, TaintSet, lookup_query, public_result
from .errors import CoreError, user_error
from .events import SafeLog
from .evidence import CitationError, SourceStore, StoredSource, preview_context, resolve_stored
from .exact import ExactError, compute
from .explain import inspect, location, place_words
from .fact_proposals import ProposalPort  # noqa: F401 - re-exported for the API edge
from .finance_calc import (
    MONEY_DOMAIN,
    CalcError,
    budget_lines,
    by_category,
    by_month,
    cash_flow,
    category_view,
    counted_total,
    duplicate_view,
    finance_archive_page,
    historical_documents,
    historical_holdings,
    month_end_projection,
    month_over_month,
    monthly_evidence,
    only,
    planned_bills,
    possible_duplicates,
    previous_month,
    recent_monthly_charges,
    recorded_money,
    statement_checks,
    transactions,
    unusual,
)
from .gate import (
    ContextBuilder,
    GatedModel,
    GatedRetrieval,
    ModelAnswer,
    ModelContext,
    ModelGateway,
    ModelUnavailable,
    Retrieved,
    Retriever,
    SourceLabels,
    goal_step_texts,
    task_mode,
    usage_numbers,
)
from .goal_workflow import prepare_goal, reviewed_line_refs
from .goals import GoalPort  # noqa: F401 - re-exported for the API edge
from .health_calc import HEALTH_DOMAIN, summarise, utc_recorded_date
from .health_history import history_page, thirty_day_trend
from .ingredient_check import check_label
from .intelligence import RuntimeFailure, partial_answers
from .investment_preview import SnapshotError
from .investment_preview import payload as investment_payload
from .investment_preview import preview as investment_preview
from .ledger import Ledger
from .legacy_vault import unlocked_legacy_vault
from .mail_compose import ComposeError, DraftStore
from .memory import OWNER_KINDS, MemoryPort
from .migration import MigrationError, legacy_packing_preview
from .news_briefing_model import FeedPort, QuotePort
from .news_briefing_model import prepare as prepare_news_briefing
from .news_desk import briefing_payload
from .orchestrator import supervise
from .policy import PermissionRevoked, PermitToken, PolicyEngine, PolicyViolation
from .public_parser import ParserUnavailable, parse_feed
from .records import Record
from .rehearsal import PracticeCoach, PracticeSessions
from .review import run_review
from .rules import load_rules
from .tasks import STEPS, TERMINAL, TaskStore, never_published
from .travel_research import prepare as prepare_travel_research
from .trip_compare import compare_trips
from .values import LanguageIn
from .wall_time import WallTimeError, resolve_wall_time

HIGHLIGHTS_QUESTION = "What are the most important things in my enabled sources right now? Give a short summary with the key dates and any follow-ups."
WATCH_REVIEW_QUESTION = "Prepare a short review of these changed local records. Cite key facts and dates. Do not infer changes from missing records."
WATCH_EXCERPT_LIMIT = 400
LEDGER_MATCHES = 20  # ledger entries added beside a search; a question for all of something takes them all
LIBRARY_TEXT_LIMIT = 4000  # the whole passage of a Library result (a block is at most this long in what a page shows)
GOAL_SOURCE_EXCERPT_LIMIT = 400  # only whole short evidence spans, not clipped false quotes
FINAL_STATE = {"verified": "completed", "partially_verified": "partially_completed", "unverified": "partially_completed"}


log = logging.getLogger("atlas_core.service")  # error class names only for the insight cards


def format_passage_location(where: dict[str, Any]) -> str:
    """Return a human-readable location for a passage, built from its place fields."""
    return place_words(where)


class WorkspacePort(Protocol):
    """The port the workspace service provides: listing, saving, previewing, opening and removing items."""

    def list(self, space: str) -> dict[str, Any]:
        """List the items in a workspace space."""

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        """Save a workspace item from the request body."""

    def preview_record(self, space: str, reference: str, version: int) -> dict[str, Any]:
        """Preview a stored record in a space at the given version."""

    def open(self, space: str, item_id: str) -> dict[str, Any]:
        """Open one workspace item by its identifier."""

    def remove(self, space: str, item_id: str) -> dict[str, bool]:
        """Remove one workspace item by its identifier and report whether it was removed."""


class DirectMailPort(Protocol):
    """The port for direct mail requests made on the owner's behalf."""

    def request(
        self,
        owner: str,
        provider: str,
        operation: str,
        body: dict[str, Any],
        current: Callable[[], bool],
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Make a direct mail request for the owner; return the result and a check that the owner is still current."""


class SelectedAttachmentPort(Protocol):
    """The port for reviewing and delivering attachments that the owner has selected."""

    def available(self, owner_current: Callable[[], bool]) -> bool:
        """Return whether selected-attachment review is available to the owner."""

    def answer_available(self) -> bool:
        """Return whether an answer based on selected attachments is available."""

    def may_deliver(self, owner: str, ticket: str) -> bool:
        """Return whether a selected attachment ticket may be delivered to the owner."""

    def request(self, operation: str, owner: str, body: dict[str, Any], owner_current: Callable[[], bool]) -> dict[str, Any]:
        """Run a selected-attachment operation for the owner and return its result."""


GROUPS_KEY = pages.GROUPS_KEY  # the input the API adds the groups under


class ConsentPort(Protocol):
    """What the API needs for the owner's consent and the index status (implemented by `consent.ConsentService`; every call is audited and single-use by request id)."""

    def state(self) -> dict[str, Any]:
        """Return the current state of the access controls."""

    def recent_access_changes(self) -> dict[str, Any]:
        """Return the recent changes to access grants."""

    def list_documents(self) -> dict[str, Any]:
        """Return the names and dates of the indexed documents."""

    def list_useful_mail(self) -> dict[str, Any]:
        """Return the mail items that ask something of the owner."""

    def list_mail_attachments(self) -> dict[str, Any]:
        """Return the facts read from mail attachments."""

    def enable(self, sources: list[str], request_id: str) -> dict[str, Any]:
        """Enable access to the given sources under a request identifier."""

    def revoke(self, grant_id: str, request_id: str) -> dict[str, Any]:
        """Revoke the access grant with this identifier under a request identifier."""

    def index_status(self) -> dict[str, Any]:
        """Return the status of the document and mail indexes."""

    def document_scan_source(self) -> str:
        """Return the source used for the document scan."""

    def document_scan_budget(self, amount: int | None = None, expected_grant: str | None = None) -> dict[str, Any]:
        """Return the document scan budget, optionally setting its amount for the expected grant."""

    def group_documents(self, found: Sequence[Any], today: date) -> list[dict[str, Any]]: ...

    def move_documents(self, folder: str) -> dict[str, Any]:
        """Move the document index to the given folder."""

    def unreadable_files(self) -> dict[str, Any]:
        """Return the summary of files that could not be read."""

    def unreadable_page(self, source: str, cursor: str | None) -> dict[str, Any]:
        """Return one page of unreadable files for a source, starting at the cursor."""

    def unreadable_file(self, file_id: str) -> dict[str, Any]:
        """Return the details of one unreadable file."""

    def unreadable_scan_input(
        self,
        file_id: str,
        page: int,
        expected_version: str,
        *,
        prepare: bool = False,
        is_owner_current: Callable[[], bool] = lambda: True,
    ) -> dict[str, Any]:
        """Return the scan input recorded for an unreadable document."""

    def search_document_ocr_drafts(self, query: str) -> dict[str, Any]:
        """Search the drafts produced by document OCR for the query."""

    def change_document_ocr_review(self, request: dict[str, Any], is_owner_current: Callable[[], bool]) -> dict[str, bool]:
        """Change the review state of a document OCR draft, if the owner is still current."""

    def retry_unreadable_file(self, file_id: str) -> dict[str, Any]:
        """Retry reading one unreadable file."""

    def fetch_scope(self) -> list[str]:
        """Return the sources that the fetch operation may use."""

    def fetch(self, query: str, filters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Fetch the items that match the query and filters."""

    def request_index_run(self) -> dict[str, Any]:
        """Request an index run and return its status."""


class HeatingSchedulePort(Protocol):
    """The port for the heating schedule: its status, arming, stopping, reading and changing."""

    def status(self) -> dict[str, Any]:
        """Return the heating schedule status."""

    def arm(self, request: dict[str, Any], *, owner: str) -> dict[str, Any]:
        """Arm the heating schedule with the request, for the owner."""

    def stop(self, expected: str, *, owner: str) -> dict[str, Any]:
        """Stop the heating schedule if it matches the expected state, for the owner."""


class HouseholdPort(Protocol):
    """UC-065 / UC-066: the owner's week and household projects (implemented by `household.Household`)."""

    def read(self, name: str) -> dict[str, Any]:
        """Read the named item."""

    def change(self, name: str, body: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Change the named item with the body, if the owner is still active."""


class OpsPort(Protocol):
    """What the API needs for the owner's actions and a device's sync (implemented by `operations.Operations`)."""

    def copy_legacy_project_group(
        self,
        payload: dict[str, Any],
        key: str,
        *,
        owner_active: Callable[[], bool],
        library_case: bool = False,
    ) -> dict[str, Any]:
        """Copy a legacy project group into the current store."""

    def act(
        self, action: str, payload: dict[str, Any], idempotency_key: str, approval_id: str | None, *, owner_active: Callable[[], bool] = lambda: True
    ) -> dict[str, Any]:
        """Run an action through the gateway and return its outcome."""

    def stop_preparation(self, request_key: str, *, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Stop a booking preparation identified by its request key."""

    def save_preparation(self, request: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Save a booking preparation request, if the owner is still active."""

    def travel_workflow(self, request: dict[str, Any], *, apply: bool, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Prepare or apply a travel workflow request, depending on the apply flag."""

    def plan_preview(self, request: dict[str, Any]) -> dict[str, Any]:
        """Preview a plan for the request without running it."""

    def plan_run(self, request: dict[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Run a plan for the request, if the owner is still active."""

    def approve(self, approval_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Approve a pending approval, if the owner is still active."""

    def approval_history(self, query: str, cursor: str | None = None) -> dict[str, Any]:
        """Return one page of approval history that matches the query."""

    def pending_approvals(self, cursor: str | None = None) -> dict[str, Any]:
        """Return one page of approvals waiting for the owner."""

    def review_approval(self, approval_id: str) -> dict[str, Any]:
        """Return the review of one approval."""

    def decline(self, approval_id: str) -> dict[str, Any]:
        """Decline a pending approval."""

    def undo(self, action_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Undo a completed action, if the owner is still active."""

    def receipts(self) -> dict[str, Any]:
        """Return the action receipts."""

    def receipt_page(self, cursor: str | None = None, action_id: str | None = None) -> dict[str, Any]:
        """Return one page of action receipts, optionally for one action."""

    def reversible_policy(self, allowed: bool | None = None) -> dict[str, bool]:
        """Read or set whether reversible actions are allowed."""

    def sync(self, device_id: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
        """Apply queued operations from a device and return the results."""

    def attention(self) -> dict[str, Any]:
        """Return the items that need the owner's attention."""

    def paperwork_deadlines(self, today: date) -> dict[str, int] | None:
        """Return the counts of paperwork deadlines as of the given date, or None when there are none."""

    def records(self, domain: str, cursor: str | None = None) -> dict[str, Any]:
        """Return one page of records in a domain."""

    def bulk_preview(self, request: dict[str, Any], *, owner: str | None = None) -> dict[str, Any]:
        """Preview a bulk action from the request without running it."""

    def bulk_execute(
        self, preview_id: str, set_digest: str, count: int, *, owner: str | None = None, owner_active: Callable[[], bool] = lambda: True
    ) -> dict[str, Any]:
        """Execute a previewed bulk action."""

    def bulk_status(self, bulk_id: str) -> dict[str, Any]:
        """Return the status of a bulk action."""

    def bulk_undo(self, bulk_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Undo a bulk action, if the owner is still active."""


class ChangesPort(Protocol):
    """What the API needs for "what changed since I last looked" (implemented by `changes.ChangeLog`)."""

    def authorization_snapshot(self) -> Callable[[], bool]:
        """Return a check that reports whether the owner's authorisation still holds."""

    def summary(self) -> dict[str, Any]:
        """Return the summary of the current state."""

    def page(self, cursor: str | None) -> dict[str, Any]:
        """Return one page starting at the cursor."""

    def seen(
        self,
        through_seq: int,
        sources_digest: str,
        receipt: str | None = None,
        *,
        owner_active: Callable[[], bool] = lambda: True,
        grants_current: Callable[[], bool] = lambda: True,
    ) -> dict[str, Any]:
        """Mark an item as seen and return the result."""


class DevicesPort(Protocol):
    """What the API needs for device pairing and revocation (implemented by `operations.DeviceOperations`)."""

    def authenticate_reply(self, message: bytes) -> tuple[str, str] | None:
        """Return the core's public key and a signature over the message, or None when signing is not set up."""

    def offer(self, by_client: str) -> dict[str, Any]:
        """Open a pairing offer for a client."""

    def pair(self, body: dict[str, Any]) -> dict[str, Any]:
        """Pair a device from the request body."""

    def listing(self) -> dict[str, Any]:
        """Return the paired devices."""

    def revoke(self, by_client: str, device_id: str) -> dict[str, Any]:
        """Revoke a paired device for a client."""

    def is_paired_owner_device(self, device_id: str) -> bool:
        """Whether the device is the owner's enrolled, unrevoked paired device."""


class ConnectorsPort(Protocol):
    """What the API needs for connectors (implemented by `connectors.ConnectorHub`)."""

    def listing(self) -> dict[str, Any]:
        """Return the connector listing."""

    def link(
        self,
        connector_id: str,
        fields: Mapping[str, str],
        *,
        owner_active: Callable[[], bool] = lambda: True,
        reads: Collection[str] | None = None,
        writes: Collection[str] | None = None,
    ) -> dict[str, Any]:
        """Link a connector using the request body."""

    def check(self, connector_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Check a connector's status, if the owner is still active."""

    def unlink(self, connector_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Unlink a connector, if the owner is still active."""

    def protect_connection(self, connector: str, path: Path, phrase: str, *, owner_active: Callable[[], bool]) -> dict[str, object]:
        """Protect a connection with a phrase at the given path, if the owner is still active."""

    def preview_protected_connection(self, path: Path, phrase: str, *, owner_active: Callable[[], bool]) -> dict[str, object]:
        """Preview a protected connection at the path with the phrase, without saving it."""

    def reconnect_protected_connection(self, path: Path, phrase: str, review: str, address: str, *, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Reconnect a protected connection using its review and address."""

    def watcher_binding(self, connector_id: str) -> str | None:
        """Return the watcher bound to a connector, or None when there is none."""

    def home_energy(self, change_at: datetime | None = None) -> dict[str, Any]:
        """Return the home energy summary, as of an optional change time."""

    def home_device_state(self) -> dict[str, Any]:
        """Return the state of the home devices."""

    def work_projects(self) -> dict[str, Any]:
        """Return the work projects summary."""

    def github_issues(self) -> dict[str, Any]:
        """Return the GitHub issues summary."""

    def travel_booking_preview(self, quote_id: str, clock: Callable[[], datetime]) -> dict[str, Any]:
        """Return the preview of a travel booking for a quote, as of the clock time."""

    def shopping_purchase_preview(self, quote_id: str, clock: Callable[[], datetime]) -> dict[str, Any]:
        """Return the preview of a shopping purchase for a quote, as of the clock time."""


class NotificationsPort(Protocol):
    """What the API needs for the owner's in-app notifications (implemented by `watchers.NotificationCenter`)."""

    def listing(self) -> dict[str, Any]:
        """Return the listing of items."""

    def read(self, item_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Read one item by its identifier, if the owner is still active."""

    def dismiss(self, item_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Dismiss one item by its identifier, if the owner is still active."""

    def set_category(self, category: str, on: bool, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Turn a category on or off for the owner, if the owner is still active."""


class XTimelinePort(Protocol):
    """Owner-confirmed metered read boundary; no task, stored credential or shared model context."""

    def preview(self, owner: str, account: str, *, owner_active: Callable[[], bool]) -> dict[str, object]:
        """Preview the owner's account before a read."""

    def read(self, owner: str, body: dict[str, str], *, owner_active: Callable[[], bool]) -> dict[str, object]:
        """Read the owner's account with the given body, if the owner is still active."""


class WebPort(Protocol):
    """What the API needs for reading a page the owner chose (implemented by `web.WebReader`)."""

    def stop_wikipedia(self, owner: str, key: str) -> dict[str, bool]:
        """Stop a Wikipedia workflow identified by its key."""

    def search_wikipedia(self, owner: str, key: str, query: str, authorized: Callable[[], bool]) -> tuple[dict[str, object], Callable[[], bool]]:
        """Search Wikipedia for the query under the key, if the authorisation still holds."""

    def hosts(self) -> dict[str, Any]:
        """Return the hosts that may be read."""

    def permission_generation(self) -> int:
        """Return the current generation number of the permissions."""

    def add(self, host: str, *, owner_active: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Add a host to the allowed hosts, if the owner is still active."""

    def remove(self, host: str, *, owner_active: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Remove a host from the allowed hosts, if the owner is still active."""

    def read(self, url: str, *, as_feed: bool = False, outline: bool = False, request_active: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Read a URL, optionally as a feed or as an outline, within the request."""


class UpdatesPort(Protocol):
    """What the API needs for updates (implemented by `updater.UpdateOperations`). A failure raises an object with a `code`."""

    def status(self) -> dict[str, Any]:
        """Return the status of the app updater."""

    def install_from(self, folder: Any, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Install an update from the folder, if the owner is still active."""

    def verify_selected_app(self, version: str) -> dict[str, Any]:
        """Verify the selected app at the given version."""

    def rollback(self, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Roll back to the previous app version, if the owner is still active."""


class BackupsPort(Protocol):
    """What the API needs for the owner's scheduled backups (implemented by `backup_schedule.BackupSchedule`)."""

    def status(self, refused: str | None = None) -> dict[str, Any]:
        """Return the status of the backup, with an optional refusal reason."""

    def configure(self, body: Mapping[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Configure the backup settings from the body, if the owner is still active."""

    def backup_now(self, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Start a backup now, if the owner is still active."""

    def verify_now(self, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Verify the latest backup now, if the owner is still active."""


class BriefingPort(Protocol):
    """What the API needs for the owner's scheduled briefing (implemented by `briefing.BriefingService`)."""

    def view(self) -> dict[str, Any]:
        """Return the backup schedule view."""

    def set_schedule(self, body: Mapping[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Set the backup schedule from the body, if the owner is still active."""


class WatchersPort(Protocol):
    """What the API needs for the source watchers (implemented by `source_watch.SourceWatchers`)."""

    def listing(self) -> dict[str, Any]:
        """Return the listing of watchers."""

    def configure(self, body: Mapping[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Configure a watcher from the body, if the owner is still active."""


class InvoiceMonitorPort(Protocol):
    """Owner-only reviewed invoice due-date monitor, no new source or action port."""

    def configure(self, body: dict[str, Any], owner: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Configure the items from the body for the owner, if the owner is still active."""

    def view(self) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Return the current view and the check that the owner is still active."""


class LocationPort(Protocol):
    """What the API needs for place reminders (implemented by `location_triggers.LocationTriggers`)."""

    def status(self) -> dict[str, Any]:
        """Return the current status."""

    def configure(self, body: Mapping[str, Any], *, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Configure the settings from the body, if the owner is still active."""


class OccasionPort(Protocol):
    """What the API needs for UC-024 occasions: the owner's dates, preferences, open commitments and closing one-offs. Drafts are never sent here."""

    def listing(self) -> dict[str, Any]:
        """Return the listing of the entries."""

    def remember_date(self, person: str, kind: str, on: date, *, yearly: bool) -> dict[str, Any]:
        """Remember an important date for a person, optionally recurring every year."""

    def remember_preference(self, person: str, preference: str) -> dict[str, Any]:
        """Remember a preference for a person."""

    def mark_done(self, memory_id: str) -> dict[str, Any]:
        """Mark a remembered occasion as done."""

    def prepare_draft(self, memory_id: str, to: list[str], subject: str, body: str) -> dict[str, Any]:
        """Prepare a draft message for an occasion, with its recipients, subject and body."""

    def drafts(self) -> dict[str, Any]:
        """Return the prepared drafts."""

    def open_draft(self, draft_id: str) -> dict[str, Any]:
        """Open one prepared draft by its identifier."""

    def edit_draft(self, draft_id: str, to: list[str], subject: str, body: str) -> dict[str, Any]:
        """Replace the recipients, subject and body of a prepared draft."""

    def preferences(self) -> dict[str, Any]:
        """Return the remembered preferences."""

    def discard_held(self, memory_id: str) -> dict[str, Any]:
        """Discard a held occasion by its memory identifier."""

    def discard_draft(self, draft_id: str) -> dict[str, Any]:
        """Discard one prepared draft by its identifier."""

    def reschedule(self, memory_id: str, on: date, expected_version: int) -> dict[str, Any]:
        """Move a remembered occasion to a new date, if the expected version matches."""

    def erases_on_done(self, memory_id: str) -> bool:
        """Return whether marking the occasion done would erase it."""

    def erases_on_discard(self, memory_id: str) -> bool:
        """Return whether discarding the occasion would erase it."""

    def repair_held(self, memory_id: str, expected_version: int, person: str, kind: str, on: date, *, yearly: bool) -> dict[str, Any]:
        """Repair a held occasion with the corrected person, kind and date, if the expected version matches."""


MEMORY_WRITES = frozenset({"remember", "correct", "set_expiry", "delete", "replace_commitment", "delete_at_version", "delete_reviewed_source"})
TRANSACTION_CHECKED_WRITES = frozenset(  # these re-check owner authority inside their own write, immediately before it takes effect (UC-024 R10)
    {"remember", "correct", "set_expiry", "delete", "replace_commitment", "delete_at_version", "delete_reviewed_source", "save"}
)
DRAFT_WRITES = frozenset({"save", "delete"})


class _OwnerCheckedWrites:
    """Wraps a store so every write checks owner authority immediately before it runs (UC-024, R10: the effect boundary).
    Reads pass through unchanged."""

    def __init__(self, store: Any, writes: frozenset[str], current: Callable[[], bool]) -> None:
        self._store = store
        self._writes = writes
        self._current = current

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._store, name)
        if name not in self._writes:
            return attribute

        def checked(*args: Any, **kwargs: Any) -> Any:
            if not self._current():
                raise CoreError("forbidden")
            if name in TRANSACTION_CHECKED_WRITES:
                kwargs.setdefault("owner_active", self._current)  # the same check runs again inside the write transaction (UC-024 R10)
            return attribute(*args, **kwargs)

        return checked


class OccasionsAdapter:
    """The occasion rules (occasions.py) over the owner's memory store; the API holds only this port."""

    def __init__(self, memory: MemoryPort, today: Callable[[], date], drafts: DraftStore | None = None) -> None:
        self._memory = memory
        self._today = today  # the owner's civil date (owner timezone), never the container's UTC date
        self._drafts = drafts

    def for_owner(self, current: Callable[[], bool]) -> OccasionsAdapter:
        """The same rules with every write checked against the requesting owner at the moment it is made."""
        drafts: Any = _OwnerCheckedWrites(self._drafts, DRAFT_WRITES, current) if self._drafts is not None else None  # a guarded store, same interface
        memory: Any = _OwnerCheckedWrites(self._memory, MEMORY_WRITES, current)
        return OccasionsAdapter(memory, self._today, drafts)

    def listing(self) -> dict[str, Any]:
        """Return the listing of the entries, using today's date."""
        return occasions.listing(self._memory, self._today())

    def remember_date(self, person: str, kind: str, on: date, *, yearly: bool) -> dict[str, Any]:
        """Remember an important date for a person through the occasions module."""
        return occasions.remember_date(self._memory, person, kind, on, yearly=yearly)

    def remember_preference(self, person: str, preference: str) -> dict[str, Any]:
        """Remember a preference for a person through the occasions module."""
        return occasions.remember_preference(self._memory, person, preference)

    def mark_done(self, memory_id: str) -> dict[str, Any]:
        """Mark a remembered occasion as done through the occasions module."""
        return occasions.mark_done(self._memory, memory_id)

    def drafts(self) -> dict[str, Any]:
        """Return the open drafts, raising not-found when drafts are not enabled."""
        if self._drafts is None:
            raise CoreError("not_found")
        active = occasions.open_ids(self._memory, self._today())
        return {"drafts": occasions.draft_list(self._drafts, active)}

    def open_draft(self, draft_id: str) -> dict[str, Any]:
        """Open one draft, raising not-found when drafts are not enabled."""
        if self._drafts is None:
            raise CoreError("not_found")
        return occasions.draft_open(self._drafts, draft_id)

    def edit_draft(self, draft_id: str, to: list[str], subject: str, body: str) -> dict[str, Any]:
        """Edit a draft's recipients, subject and body, raising not-found when drafts are not enabled."""
        if self._drafts is None:
            raise CoreError("not_found")
        try:
            return occasions.draft_edit(self._drafts, draft_id, to, subject, body)
        except ComposeError:
            raise CoreError("invalid_request") from None

    def preferences(self) -> dict[str, Any]:
        """Return the remembered preferences as a list."""
        return {"preferences": occasions.preference_list(self._memory)}

    def discard_held(self, memory_id: str) -> dict[str, Any]:
        """Discard a held occasion through the occasions module."""
        return occasions.discard_held(self._memory, memory_id)

    def erases_on_done(self, memory_id: str) -> bool:
        """Return whether marking the occasion done would erase it."""
        return occasions.erases_on_done(self._memory, memory_id)

    def erases_on_discard(self, memory_id: str) -> bool:
        """Return whether discarding the occasion would erase it."""
        return occasions.erases_on_discard(self._memory, memory_id)

    def repair_held(self, memory_id: str, expected_version: int, person: str, kind: str, on: date, *, yearly: bool) -> dict[str, Any]:
        """Repair a held occasion through the occasions module."""
        return occasions.repair_held(self._memory, memory_id, expected_version, person, kind, on, yearly=yearly)

    def discard_draft(self, draft_id: str) -> dict[str, Any]:
        """Discard a draft, raising not-found when drafts are not enabled."""
        if self._drafts is None:
            raise CoreError("not_found")
        return occasions.discard_draft(self._drafts, draft_id)

    def reschedule(self, memory_id: str, on: date, expected_version: int) -> dict[str, Any]:
        """Move a remembered occasion to a new date through the occasions module."""
        moved = occasions.reschedule(self._memory, memory_id, on, expected_version)  # committed: the date has moved
        if self._drafts is not None:
            with contextlib.suppress(OSError, ValueError, CoreError):
                # a draft follows its commitment to the new date; if it cannot, it is shown as archived in the drafts list
                occasions.relink_drafts(self._drafts, memory_id, moved["memory_id"])
        return moved

    def prepare_draft(self, memory_id: str, to: list[str], subject: str, body: str) -> dict[str, Any]:
        """A draft for one open commitment: encrypted inside Atlas and never sent from here."""
        if self._drafts is None:
            raise CoreError("not_found")
        found = occasions.find(self._memory, memory_id)
        if found is None:
            raise CoreError("not_found")
        try:
            return occasions.prepare_message(self._drafts, {"memory_id": found.memory_id}, to, subject, body)
        except ComposeError:
            raise CoreError("invalid_request") from None


class ModePort(Protocol):
    """The owner's selected model mode (`default` or `research`); kept by the composition root and read by the gateway on every call."""

    def get(self) -> str:
        """Return the owner's current model choice."""

    def set(self, mode: str) -> None:
        """Set the mode."""


class ModelChoicePort(Protocol):
    """The owner's model choice: `auto`, or one eligible local model id. Eligible means imported, verified and usable now (PRD-4-06)."""

    def get(self) -> str:
        """Return the owner's model choice."""

    def set(self, choice: str) -> None:
        """Set the owner's model choice."""

    def eligible(self) -> list[dict[str, str]]:
        """Return the local models the owner may choose from."""


FINANCE_BUDGET_LIMIT = 50
FINANCE_STATEMENT_LIMIT = 24
FINANCE_UNUSUAL_LIMIT = 20
FINANCE_MONTH_LIMIT = 12


def _budget_view(records: list[Any], txs: list[Any], month: str) -> tuple[list[dict[str, Any]], int]:
    """The month's spending against each monthly budget record, exact and in the budget's own currency."""
    keys = ("month", "category", "currency")
    lines = budget_lines(records, txs, month)
    return [
        {**{k: getattr(b, k) for k in keys}, "budget": str(b.budget), "spent": str(b.spent), "variance": str(b.variance), "state": b.state}
        for b in lines[:FINANCE_BUDGET_LIMIT]
    ], max(0, len(lines) - FINANCE_BUDGET_LIMIT)


CASH_FLOW_REFERENCES = 100
_REFERENCE = re.compile(r"[A-Za-z0-9._-]{1,128}")


def _refund_versions(records: list[Any]) -> dict[str, tuple[str, str, Decimal]]:
    """Each legacy refund record once, by record id; a record id seen with two different values is a conflict."""
    unique: dict[str, tuple[str, str, Decimal]] = {}
    for record in records:
        if record.domain != MONEY_DOMAIN or record.fields.get("kind") != "legacy_refund":
            continue
        currency, month, amount = record.fields["currency"], record.date[:7], recorded_money(record.fields["amount"])
        current = (currency, month, amount)
        if unique.setdefault(record.record_id, current) != current:
            raise CalcError("conflicting_transaction_versions")
    return unique


def _refund_totals(unique: dict[str, tuple[str, str, Decimal]]) -> dict[str, dict[str, Decimal]]:
    refunds: dict[str, dict[str, Decimal]] = {}
    for currency, month, amount in unique.values():
        values = refunds.setdefault(currency, {})
        values[month] = values.get(month, Decimal(0)) + amount
    return refunds


def _cash_flow_row(currency: str, items: list[Any], by_month_refunds: dict[str, Decimal], unique: dict[str, tuple[str, str, Decimal]]) -> dict[str, Any]:
    month = max({t.month for t in items} | by_month_refunds.keys())
    income, expense, net = cash_flow(items, month)
    returned = by_month_refunds.get(month)
    used = {t.record_id for t in items if t.month == month} | {record_id for record_id, (unit, when, _) in unique.items() if (unit, when) == (currency, month)}
    named = sorted(record_id for record_id in used if _REFERENCE.fullmatch(record_id))
    return {
        "currency": currency,
        "month": month,
        "income": str(income),
        "expense": str(expense),
        "net": str(net + returned) if returned is not None else str(net),
        **({"refunds": str(returned)} if returned is not None else {}),
        "record_ids": named[:CASH_FLOW_REFERENCES],
        **({"more_record_ids": True} if len(used) > len(named[:CASH_FLOW_REFERENCES]) else {}),
    }


def _cash_flow_view(txs: list[Any], records: list[Any]) -> dict[str, Any]:
    groups: dict[str, list[Any]] = {}
    for tx in txs:
        groups.setdefault(tx.currency, []).append(tx)
    unique = _refund_versions(records)
    refunds = _refund_totals(unique)
    currencies = sorted(groups.keys() | refunds.keys())
    rows = [_cash_flow_row(currency, groups.get(currency, []), refunds.get(currency, {}), unique) for currency in currencies[:20]]
    return {"cash_flow": rows, "more_cash_flow": len(currencies) > len(rows)} if rows else {}


def _render_statement(s: Any, excluded: list[tuple[str, str]]) -> dict[str, Any]:
    derived = ("income", "expenses", "computed_closing", "difference")
    migrated = (s.statement_id or "").startswith("legacy-stmt-")
    # A proven legacy statement includes only its exact archived debits/credits,
    # including its own transfers and refunds; other accounts do not affect it.
    partial = not s.archive_membership_verified if migrated else any(s.currency == currency and s.start <= day <= s.end for currency, day in excluded)
    state = "recorded_only" if not s.transaction_ids else ("matched" if s.matched else "differs")
    return {
        "period_start": s.start,
        "period_end": s.end,
        "currency": s.currency,
        "opening": str(s.opening),
        "closing": str(s.closing),
        **{k: None if partial else str(getattr(s, k)) for k in derived},
        "state": "archive_scope_incomplete" if partial else state,
        "transaction_count": 0 if partial else len(s.transaction_ids),
        "transaction_ids": [] if partial else list(s.transaction_ids[:200]),
        **({"statement_id": s.statement_id} if s.statement_id is not None else {}),
    }


def _statement_view(records: list[Any], txs: list[Any]) -> tuple[list[dict[str, Any]], int]:
    """Stated closing figures versus exact recorded entries, or statement-only when none exist."""
    excluded = [
        (r.fields["currency"], r.date[:10]) for r in records if r.domain == MONEY_DOMAIN and r.fields.get("kind") in ("legacy_transfer", "legacy_refund")
    ]
    checks = statement_checks(records, txs)
    return [_render_statement(s, excluded) for s in checks[-FINANCE_STATEMENT_LIMIT:]], max(0, len(checks) - FINANCE_STATEMENT_LIMIT)


class SimulatedCrash(Exception):
    """Raised by the fault injector in tests: the process 'dies' here."""


class FaultInjector:
    """Tests arm a boundary name; the pipeline 'crashes' the first time it passes it."""

    def __init__(self) -> None:
        self.armed: set[str] = set()
        self.passed: list[str] = []

    def hit(self, name: str) -> None:
        """Record that a named checkpoint was reached, and fail there if it was armed."""
        self.passed.append(name)
        if name in self.armed:
            self.armed.discard(name)
            raise SimulatedCrash(name)


class _Stop(Exception):
    def __init__(self, record: dict[str, Any]) -> None:
        super().__init__("stopped")
        self.record = record


class _StepCrashed(Exception):
    """An agent step (retrieval or drafting) raised something that is not one of the Core's own outcomes: a crashed worker, a broken adapter. Its text is never kept."""


AGENT_PREFIX = goal_workflow.AGENT_PREFIX  # the API edge reads it from here
too_vague = goal_workflow.too_vague  # and UC-004's one-essential-question rule
REPLY_WINDOW = timedelta(hours=24)  # UC-030: how long a run waits for the owner's reply before it expires
AGENT_SECONDS = 600  # an agent run (owner or background) keeps its time across a restart of the Core
STEP_POLL_SECONDS = 0.02  # how often a running agent step is checked against the task's deadline and the owner's Stop
# exceptions an agent step raises that the task path already turns into an honest end of its own (or, for SimulatedCrash, that model a process death)
_STEP_OUTCOMES: tuple[type[BaseException], ...] = (CoreError, PermissionRevoked, PolicyViolation, ModelUnavailable, SimulatedCrash)
RECOVERY_LOG_REASONS = frozenset({"requeued", "needs_attention"})  # the task.recovered vocabulary; a cancelled or expired recovery is told by its state alone


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ResearchGate:
    """Only standalone public research is enabled by shipping configuration."""

    gateway: EgressGateway | None = None
    enabled: bool = False
    synthetic_task_research: bool = False  # Never persisted, exposed in settings, or enabled by a production host.


# the gateway's refusal codes, mapped to the closed vocabulary of the `egress.decision` event
EGRESS_REASON = {
    "private_content_in_request": "leak_check",
    "provider_disabled": "provider_disabled",
    "private_context_unavailable": "leak_check",
    "provider_changed": "provider_disabled",
    "request_authorization_ended": "grant_revoked",
    "identifier_in_request": "leak_check",
    "restricted_context": "restricted_domain",
    "destination_not_allowed": "url_not_permitted",
    "unsupported_response": "url_not_permitted",
    "destination_not_public": "private_address",
    "too_many_redirects": "redirect_blocked",
    "bad_request": "length_cap",
    "unavailable": "failed",
    "network_busy": "length_cap",
}


@dataclass
class Deps:
    """The dependencies the task service needs: its store, its policy, its retriever and the other ports."""

    store: TaskStore
    policy: PolicyEngine
    retriever: Retriever
    model: ModelGateway
    sources: SourceStore
    log: SafeLog = field(default_factory=SafeLog)
    faults: FaultInjector = field(default_factory=FaultInjector)
    clock: Callable[[], datetime] = _now
    coverage: Mapping[str, CoverageProvider] = field(default_factory=dict)  # per source type: what that index reports (used only to build the API 1.1 coverage)
    retrieval_started: Callable[[], None] | None = None  # told before a question's reads, so a live source reports that question's coverage only
    research: ResearchGate = field(default_factory=ResearchGate)
    research_current: Callable[[], ResearchGate] | None = None
    health_records: Callable[[], list[Record]] | None = None  # the Health records, when this Core has a Health source (read only after the grant check)
    health_original: Callable[[str, Callable[[], bool]], dict[str, Any]] | None = None  # UC-018: one imported reading's original, under the same grant
    scope: Callable[[], list[str]] = (
        list  # the source types a question may use right now (a current grant and the platform permission; never a restricted domain)
    )
    finance_for_review: Callable[[], tuple[list[Record], dict[str, tuple[str | None, int]]]] | None = None
    finance_records: Callable[[], list[Record]] | None = None  # the Finance records, when this Core has a Finance source (read only under a current grant)
    mode: Callable[[], str] | None = None  # the owner's selected model mode now; a task records it when it is asked and keeps it (UC-L09)
    model_choice: Callable[[], str] | None = None  # the owner's model choice now ("auto" or one eligible model id); recorded and kept the same way (PRD-4-06)
    ledger: Ledger | None = None  # every item read in full (ledger.py): pages and chat are built from what it holds, under each source's grant
    # CHAT-01: whether a local model the given mode may use is imported and verifies now, before a question whose own words found nothing is planned
    model_eligible: Callable[[str | None], bool] | None = None
    personal_source_priority: Callable[[str, frozenset[str]], tuple[str, ...]] | None = None
    asked_photo: Callable[..., dict[str, Any] | None] | None = None  # CHAT-03: what was seen in a question's picture, as evidence
    chat_internet: Any = None  # the owner's "Internet for answers" switch (an object with get()); absent means off
    web_search: Callable[[str], dict[str, Any]] | None = None  # the public-only search a web_lookup runs through (TaskService.public_only_search)
    owner_client_active: Callable[[str], bool] | None = None
    paired_owner_active: Callable[[str], bool] | None = None  # PAIR-OWNER: a phone the owner paired and has not revoked
    remember: Callable[[str, str, str], str | None] | None = None  # (fact, topic, client): keeps what the owner asked Atlas to remember; returns its id
    memory_facts: Callable[[str], list[dict[str, Any]]] | None = None  # PRD-P05: current saved facts that bear on a chat question
    memory_version: Callable[[str], int | None] | None = None  # the current version of one saved fact; None once it may no longer be used
    watch_current: Callable[[str, str, str], bool] | None = None
    watch_fingerprints: Callable[[str], Mapping[str, tuple[str, str | None]] | None] | None = None
    derived_read_versions: Mapping[str, Callable[[], str]] = field(default_factory=dict)
    commit_with_grants: Callable[[dict[str, str], Callable[[], None]], frozenset[str]] | None = None
    # UC-030: the registered actions, the gateway's own proposal of one, and the state of one approval (all None without an Action Gateway)
    agent_actions: Callable[[], Mapping[str, Any]] | None = None
    agent_act: Callable[[str, dict[str, Any], str, Callable[[], bool]], Mapping[str, Any]] | None = None
    agent_approval: Callable[[str], str | None] | None = None
    agent_windows: Callable[[], list[tuple[str, str]]] | None = None  # DSK-02: the desktop session's windows, empty while it is off


def _latest_finance_spending(primary: list[Any], spending: Mapping[str, Any], month: str) -> dict[str, Any]:
    change = month_over_month(primary, month)
    has_previous = previous_month(month) in spending
    return {
        "month": month,
        "total": str(spending[month]),
        "categories": [{"category": c, "total": str(t)} for c, t in sorted(by_category(primary, month).items(), key=lambda kv: (-kv[1], kv[0]))],
        "previous_total": str(change.previous) if has_previous else None,
        "delta": str(change.delta) if has_previous else None,
        "percent": None if change.percent is None else str(change.percent),
    }


def _other_finance_currencies(txs: list[Any], others: list[str]) -> list[dict[str, str]]:
    totals = []
    for other in others[:20]:
        history = by_month(only(txs, other))
        if not history:
            continue
        latest_month = max(history)
        totals.append({"currency": other, "month": latest_month, "total": str(history[latest_month])})
    return totals


_SHARE_CONTROL = "*control"  # UC-033: a key in a share's grants that no source type can be named
MAX_TURNS, MAX_TURN_QUESTION, MAX_TURN_ANSWER, MAX_FACT_CHARS = 4, 500, 800, 500  # PRD-P04: bounded evidence, never the whole history


def _fact_line(fact: dict[str, Any]) -> str:
    topic = str(fact.get("topic") or "")
    about = f"About {topic.partition('|')[2]}: " if topic.startswith("person|") else ""
    unsure = "" if fact["confidence"] == "confirmed" else f" (the owner marked this {fact['confidence']})"
    return f"{about}{fact['text'][:MAX_FACT_CHARS]}{unsure}"


MAX_CHAT_PHOTOS = 4  # pictures of one conversation the model is told about, the newest first


def _merged(reads: list[Retrieved]) -> Retrieved:
    """Several gated reads as one: each passage once, in read order; every searched and capped source stays named."""
    unique: dict[str, dict[str, Any]] = {}
    for found in reads:
        for passage in found.passages:
            unique.setdefault(json.dumps(passage["evidence"], sort_keys=True), passage)
    return Retrieved(
        list(unique.values()),
        max(found.excluded_sensitive for found in reads),
        tuple(dict.fromkeys(kind for found in reads for kind in found.searched_types)),
        tuple(dict.fromkeys(kind for found in reads for kind in found.capped_types)),
    )


class _StillWriting(Exception):
    """The local model has not finished this wording yet. The page is served without it."""


class _Written:
    """Insight wording by its exact facts, in memory only. A page never waits longer than `patience` for the model: the first request starts the
    wording, and a later one with the same facts gets it. The caller checks the grants on every call, before and after."""

    def __init__(self, patience: float = 0.35, keep: int = 32) -> None:
        self._patience, self._keep = patience, keep
        self._lock = threading.Lock()
        self._work: dict[Any, Future[str]] = {}

    def get(self, key: Any, write: Callable[[], str]) -> str:
        """The wording for `key`: finished, or raised as _StillWriting while the model works. A failure is raised once and then tried again."""
        with self._lock:
            work = self._work.get(key)
            if work is None:
                work = self._work[key] = Future()
                while len(self._work) > self._keep:
                    self._work.pop(next(iter(self._work)))
                threading.Thread(target=self._run, args=(work, write), daemon=True, name="atlas-insight").start()
        try:
            return work.result(self._patience)
        except FutureTimeout:
            raise _StillWriting from None
        except Exception:
            with self._lock:
                if self._work.get(key) is work:
                    del self._work[key]
            raise

    @staticmethod
    def _run(work: Future[str], write: Callable[[], str]) -> None:
        try:
            work.set_result(write())
        except BaseException as error:  # noqa: BLE001 - handed to the request that reads it
            work.set_exception(error)


WORK_WORDS = 120  # the longest query or title one step of a question's work shows
WORK_ITEMS = 6  # the items named as being read; the search rows carry the counts


def _permitted_reader(d: Any, token: PermitToken) -> Callable[[], frozenset[str]]:
    """Return a function giving the source types the token still permits now."""

    def permitted() -> frozenset[str]:
        now = d.clock()
        return frozenset() if now >= token.expires_at else d.policy.revalidate(token, now)[0]

    return permitted


def _prune_revoked_coverage(coverage: list[dict[str, Any]], still_permitted: frozenset[str], stale: Any) -> None:
    for entry in coverage:
        if entry["source_type"] not in still_permitted:
            entry.update(total=0, searched=0, complete=False)
            entry.pop("coverage_limited", None)
            entry.pop("listing_limit", None)
            entry.pop("coverage_window", None)
        elif entry["source_type"] in stale:
            entry["complete"] = False


def _search_state(results: list[dict[str, Any]], coverage: list[dict[str, Any]]) -> str:
    incomplete = any(not c["complete"] for c in coverage)
    return ("partial" if results else "partial_no_results") if incomplete else ("results" if results else "no_results")


def _is_bounded(results: list[dict[str, Any]], found: list[dict[str, Any]], still_permitted: frozenset[str]) -> bool:
    populations: dict[str, int] = {}
    for passage in found:
        kind = passage["evidence"]["source_type"]
        if kind in still_permitted:
            populations[kind] = populations.get(kind, 0) + 1
    return bool(results) and (len(results) >= LIBRARY_LIMIT or any(n >= PER_SOURCE_RESULT_LIMIT for n in populations.values()))


def _goal_refs(found: list[dict[str, Any]], results: list[dict[str, Any]], still_permitted: frozenset[str]) -> list[dict[str, Any]]:
    visible = {row["source_id"] for row in results}
    return [p["evidence"] for p in found if p["evidence"]["source_id"] in visible and p["evidence"]["source_type"] in still_permitted]


@dataclass(frozen=True)
class _DraftRound:
    """The fixed inputs of one answer-writing round: the question, its ranked passages and chat context, and the model choice."""

    question: str
    ranked: list[dict[str, Any]]
    facts: Any
    turns: Any
    mode: Any
    priority: str | None
    choice: Any


def _finance_empty(txs: list[Any], blank: dict[str, Any], records: list[Any], statements: list[dict[str, Any]], omitted_statements: int) -> dict[str, Any]:
    return {
        "state": "empty",
        **blank,
        "transaction_count": len(txs),
        "statements": statements,
        **_cash_flow_view(txs, records),
        **({"omitted_counts": {"statements": omitted_statements}} if omitted_statements else {}),
    }


def _finance_unusual_rows(unusual_rows: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "record_id": u.record_id,
            "day": u.day,
            "category": u.category,
            "currency": u.currency,
            "amount": format(u.amount, "f"),
            "typical": format(u.typical, "f"),
        }
        for u in unusual_rows[-FINANCE_UNUSUAL_LIMIT:]
    ]


def _empty_draft_metadata() -> tuple[list[dict[str, Any]], int, dict[str, Any], list[dict[str, Any]], int]:
    """Typed empty metadata for the planner-completed reply fast path."""
    return [], 0, {"capped": set(), "excluded": 0}, [], 0


class TaskService:
    """Runs the owner's tasks: practice, submission, cancellation, expiry, handoffs and receipts."""

    def __init__(self, deps: Deps) -> None:
        self._written = _Written()
        self._d = deps
        labels = self._labels = SourceLabels(deps.sources)
        self._retrieval, self._builder = GatedRetrieval(labels), ContextBuilder(labels)
        self._model = GatedModel(deps.model, labels, deps.policy, deps.clock)
        self._practice = PracticeSessions(PracticeCoach(deps.sources, deps.policy, deps.model, deps.clock))

    def practice(self, owner: str, body: dict[str, Any] | None, owner_current: Callable[[], bool]) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Handle a practice request for the owner, refusing if the owner is no longer current."""
        if not owner_current():
            raise CoreError("forbidden")
        return self._practice.view(owner) if body is None else self._practice.request(owner, body, owner_current)

    # -- submitting, cancelling, recovering ------------------------------------------------------------------------------------------------
    def device_may_list_documents(self) -> bool:
        """Whether a paired (non-owner) device may list the indexed document names: the policy names the document index source."""
        rules = load_rules()
        return rules.device_may_ask([rules.raw["document_index_source"]])

    def device_may_ask(self, sources: list[str]) -> bool:
        """Whether a paired (non-owner) device may put a task over these sources: the policy data names the device ceiling."""
        return load_rules().device_may_ask(sources)

    def creator(self, task_id: str) -> str | None:
        """Return the owner who created a task, or None when the task has no creator."""
        return self._d.store.creator(task_id)

    def submit(
        self, request: dict[str, Any], client: str | None = None, *, watched: dict[str, Any] | None = None, changed: dict[str, str] | None = None
    ) -> tuple[dict[str, Any], bool]:
        """Submit a task request: check its source scope against the policy, then store and start it."""
        d, now = self._d, self._d.clock()
        decision, token = d.policy.decide(request["source_scope"], now, talk=True)  # no source named: the model answers, reading nothing
        initial: dict[str, Any] | None = {"watched_review": watched} if watched is not None else None
        if request.get("_specialist") is True:
            if client is None or token is None or token.permitted != frozenset(request["source_scope"]):
                raise CoreError("source_denied")
            if len(token.permitted) > ask_workforce.MAX_SOURCES:
                raise CoreError("invalid_request")
            initial = {
                "specialist_grants": {kind: list(grant) for kind, grant in token.grants.items()},
                "specialist_receipt": ask_workforce.planned_receipt(token.permitted),
            }
            if changed:  # UC-030: the items a background event is about, as ids and versions only
                initial["background_refs"] = changed
        if marks := self._conversation_start(request, client):
            initial = {**(initial or {}), "conversation": marks}
        sent = bool(request.get("photo"))
        if photo := self._photo_of(request, marks):
            initial = {**(initial or {}), "photos": photo, "photo_sent": sent}
        record, created = d.store.create(request, decision, now, client, initial=initial)
        task_id = record["task_id"]
        if not created:
            return record, False
        d.log.emit("task.created", "service", task_id)
        d.log.emit(
            "policy.decision",
            "policy",
            task_id,
            decision=decision["decision"],
            reason_code=decision["reason_code"],
            count=len(decision["permitted_source_types"]),
        )
        self._to(
            task_id, "policy_checked", step="policy_checked", data=self._model_selection(d) or None
        )  # UC-L09: the model mode and choice selected when the task was asked; they are kept for every model call of this task, retries and recovery included
        if token is None:
            self._deny(task_id, request["source_scope"], decision["denied"])
        else:
            self._to(task_id, "queued")
        return d.store.record(task_id), True

    # -- conversations (PRD-P04, PRD-P05) ----------------------------------------------------------------------------------------
    def _conversation_start(self, request: dict[str, Any], client: str | None) -> dict[str, Any] | None:
        """The conversation a new question belongs to. A follow-up names an earlier task of the same client; a temporary conversation and an ordinary one
        never continue each other. A first, ordinary question carries no mark."""
        previous, temporary = request.get("follow_up_of"), bool(request.get("temporary"))
        if previous is None:
            return {"temporary": True} if temporary else None
        earlier = self._conversation_of(previous)
        shared: str | None = None
        if self._d.store.creator(previous) != client:
            if client is not None and self._controlled_row(previous, client) is not None:
                shared = previous  # UC-033: the device continues the conversation of the one task shared with it
            elif not (earlier.get("shared") and self._d.store.creator(earlier["shared"]) == client):
                raise CoreError("not_found")  # the owner may continue what their own device added to a shared conversation
        if bool(earlier.get("temporary")) != temporary:
            raise CoreError("invalid_request")
        marks = {"id": earlier.get("id", previous), "previous": previous, "temporary": temporary}
        return marks | ({"shared": shared} if shared else {})

    def _photo_of(self, request: dict[str, Any], marks: dict[str, Any] | None) -> list[str]:
        """CHAT-03: what was seen in the picture sent with this question, then in the last pictures of the conversation it continues."""
        previous = None if (marks or {}).get("shared") else (marks or {}).get("previous")  # a device is handed one shared turn, not its pictures
        earlier = [] if previous is None else self._d.store.checkpoint(previous)[1].get("photos") or []
        photo = request.pop("photo", None)
        return list(dict.fromkeys([*([str(photo)] if photo else []), *earlier]))[:MAX_CHAT_PHOTOS]

    def _with_photos(self, token: PermitToken, photos: list[str], result: Retrieved, *, now: bool) -> Retrieved:
        """The conversation's own pictures come before anything that was searched. The one sent with this question is named as such, the others as earlier ones."""
        ask = self._d.asked_photo
        found = [] if ask is None else [ask(photo, token.permitted, earlier=at > 0 or not now) for at, photo in enumerate(photos)]
        seen = [passage for passage in found if passage is not None]
        return _merged([Retrieved(seen, 0, (), ()), result]) if seen else result

    def _conversation_of(self, task_id: str) -> dict[str, Any]:
        return dict(self._d.store.checkpoint(task_id)[1].get("conversation") or {})

    def conversation_marks(self, task_id: str) -> dict[str, Any]:
        """API 1.1: the conversation identity and whether it is temporary, for a task that has either."""
        marks = self._conversation_of(task_id)
        out: dict[str, Any] = {"conversation_id": marks["id"]} if "id" in marks else {}
        if marks.get("temporary"):
            out["temporary"] = True
        return out

    def is_temporary(self, task_id: str) -> bool:
        """Return whether a task's conversation is temporary."""
        return bool(self._conversation_of(task_id).get("temporary"))

    def _uses_memory(self, task_id: str) -> bool:
        """Saved facts are for the owner's own ordinary questions only, asked on the Mac or on a phone the owner paired and has not revoked: never a
        watched review or a temporary conversation."""
        d = self._d
        creator = d.store.creator(task_id)
        if not creator or not any(active is not None and active(creator) for active in (d.owner_client_active, d.paired_owner_active)):
            return False
        return not self.is_temporary(task_id) and "watched_review" not in d.store.checkpoint(task_id)[1]

    def _facts_current(self, used: list[list[Any]]) -> bool:
        version = self._d.memory_version
        return not used or (version is not None and all(version(memory_id) == number for memory_id, number in used))

    def _turn_answer(self, task_id: str, token: PermitToken) -> str | None:
        """An earlier answer, only if everything it was built from may still be used: the saved facts unchanged, the earlier turns it saw still
        kept, and its sources unchanged and permitted to this question."""
        d = self._d
        saved = d.store.checkpoint(task_id)[1]
        if d.store.record(task_id)["state"] not in ("completed", "partially_completed") or not self._facts_current(saved.get("context_facts", [])):
            return None
        try:
            for ancestor in saved.get("context_turns", []):
                if self.answer(ancestor)["answer"] != d.store.answer(ancestor)["answer"]:
                    return None
            envelope = self.answer(task_id)
        except CoreError:
            return None
        if envelope["answer"] != d.store.answer(task_id)["answer"] or not self._used_types(task_id, envelope) <= token.permitted:
            return None
        return str(envelope["answer"])

    def _earlier_turns(self, task_id: str, token: PermitToken) -> list[tuple[str, str, str]]:
        """The bounded preceding turns, oldest first, as (task_id, question, answer). The answer is empty when it may not be reused."""
        marks = self._conversation_of(task_id)
        return self._turns_before(marks.get("previous"), self._d.store.creator(task_id), token, shared=marks.get("shared"))

    def conversation_turns(self, previous: str, client: str) -> tuple[tuple[str, str], ...]:
        """PRD-4-06 / UC-L09: the earlier turns a question about an attached file continues, under the same rules as an ordinary follow-up: the caller's
        own conversation, and an answer only while its facts and sources are still permitted and unchanged."""
        d = self._d
        if d.store.creator(previous) != client:
            raise CoreError("not_found")
        _, token = d.policy.decide(tuple(load_rules().raw["source_types"]), d.clock())
        if token is None:
            return ()
        return tuple((question, answer) for _, question, answer in self._turns_before(previous, client, token))

    def _turns_before(self, previous: str | None, creator: str | None, token: PermitToken, *, shared: str | None = None) -> list[tuple[str, str, str]]:
        d = self._d
        out: list[tuple[str, str, str]] = []
        while previous is not None and len(out) < MAX_TURNS:
            try:
                question = d.store.objective(previous)
            except CoreError:
                break  # the owner deleted it: nothing older is carried forward either
            marks = self._conversation_of(previous)
            foreign = d.store.creator(previous) != creator
            handed = foreign and previous == shared and creator is not None and self._controlled_row(previous, creator) is not None
            added = foreign and marks.get("shared") is not None and d.store.creator(marks["shared"]) == creator
            if foreign and not (handed or added):
                break
            answer = self._turn_answer(previous, token) or ""
            out.append((previous, question[:MAX_TURN_QUESTION], answer[:MAX_TURN_ANSWER]))
            previous = None if handed else marks.get("previous")  # a device is given the one shared turn, nothing older
        return out[::-1]

    def _owner_memory_facts(self, task_id: str, question: str, turns: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
        d = self._d
        if d.memory_facts is not None and self._uses_memory(task_id):
            asked = " . ".join([question, *(earlier for _, earlier, _ in turns)])
            # Only the owner's own statements and corrections. A fact citing a source only ranks that source's passages: the source itself is the evidence.
            return [fact for fact in d.memory_facts(asked) if (fact.get("provenance") or {}).get("kind") in OWNER_KINDS]
        return []

    def _inherited_context(self, used: list[list[Any]], turns: list[tuple[str, str, str]]) -> tuple[list[Any], list[Any]]:
        """Facts and turns carried over from the answered earlier turns, each listed once."""
        d = self._d
        answered = [turn for turn in turns if turn[2]]
        inherited_facts, inherited_turns = list(used), []
        for previous, _, _ in answered:
            saved = d.store.checkpoint(previous)[1]
            inherited_facts += [item for item in saved.get("context_facts", []) if item not in inherited_facts]
            inherited_turns += [item for item in [*saved.get("context_turns", []), previous] if item not in inherited_turns]
        return inherited_facts, inherited_turns

    def _chat_context(self, task_id: str, token: PermitToken, question: str) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...], dict[str, Any]]:
        """What the local model is given besides passages, and what is recorded about it (ids and versions only, never the text)."""
        turns = self._earlier_turns(task_id, token)
        facts = self._owner_memory_facts(task_id, question, turns)
        used = [[fact["memory_id"], fact["version"]] for fact in facts]
        inherited_facts, inherited_turns = self._inherited_context(used, turns)
        record: dict[str, Any] = {}
        if used or turns:
            record = {
                "used_facts": used,
                "used_turns": [previous for previous, _, _ in turns],
                "context_facts": inherited_facts,
                "context_turns": inherited_turns,
            }
        kept = self._d.store.checkpoint(task_id)[1].get("kept_facts", [])
        lines = tuple(
            ("Saved just now because the owner asked; confirm it in a few words: " if fact["memory_id"] in kept else "") + _fact_line(fact) for fact in facts
        )
        lines += goal_workflow.told(self._d.store.checkpoint(task_id)[1].get("agent"))
        return lines, tuple((asked, answer) for _, asked, answer in turns), record

    def _with_previous_question(self, task_id: str, token: PermitToken, result: Retrieved) -> Retrieved:
        """A follow-up such as "what about the second one?" names nothing to search for: the previous question is searched too, under the same grants."""
        d = self._d
        previous = self._conversation_of(task_id).get("previous")
        if previous is None:
            return result
        try:
            earlier = d.store.objective(previous)
        except CoreError:
            return result
        read = self._retrieval.fetch(token, d.retriever, earlier, d.clock(), d.policy, d.clock)
        seen = {(p["evidence"]["source_id"], p["evidence"]["span"]["start"], p["evidence"]["span"]["end"]) for p in result.passages}
        extra = [p for p in read.passages if (p["evidence"]["source_id"], p["evidence"]["span"]["start"], p["evidence"]["span"]["end"]) not in seen]
        return Retrieved(
            [*result.passages, *extra[: skill_calls.MAX_NEW_PASSAGES]],
            max(result.excluded_sensitive, read.excluded_sensitive),
            tuple(dict.fromkeys([*result.searched_types, *read.searched_types])),
            tuple(dict.fromkeys([*result.capped_types, *read.capped_types])),
        )

    def _deny(self, task_id: str, requested: list[str], denied: list[dict[str, str]]) -> None:
        """End a task whose sources are not permitted, saying what actually happened: before retrieval 'nothing was searched'; after retrieval but before a draft the task 'was
        stopped, no answer produced'; once a draft or answer existed it is 'withheld'."""
        step, data = self._d.store.checkpoint(task_id)
        rank = STEPS.index(step)
        attempted = frozenset(data.get("retrieval_started", []))
        # CONFIRMED means retrieved content from that source type is durably recorded (it appears in the saved passages). The marker alone proves only that a search was attempted:
        # a source that returned nothing, or whose passages were never saved, stays 'attempted'; it is never promoted to confirmed.
        confirmed = frozenset(p["evidence"]["source_type"] for p in data.get("passages", []))
        if rank < STEPS.index("retrieved") and not attempted:
            envelope = denied_envelope(task_id, requested, denied)
        elif rank < STEPS.index("drafted"):
            envelope = stopped_envelope(task_id, denied, confirmed, attempted)
        else:
            envelope = withheld_envelope(task_id, denied, confirmed, attempted)
        self._to(
            task_id, "failed", reason="denied", events=[{"type": "error", "error": user_error("source_denied", task_id)}], answer=envelope
        )  # the safe answer commits with the state

    def cancel(self, task_id: str) -> dict[str, Any]:
        """Cancel a task immediately and return its record."""
        return self._d.store.request_cancel(task_id, self._d.clock())  # an immediate cancellation and its event commit together

    def recover(self) -> list[tuple[str, str]]:
        """Run once at start-up, before serving: interrupted tasks resume from their checkpoint or end as needs-attention."""
        done = self._d.store.recover(self._d.clock())
        for task_id, action in done:  # the state events were written in the same transactions as the recovery transitions
            reason = {"reason_code": action} if action in RECOVERY_LOG_REASONS else {}
            self._d.log.emit("task.recovered", "tasks", task_id, state_to=self._d.store.record(task_id)["state"], **reason)
        return done

    def expire_due(self) -> list[str]:
        """Expire the tasks that are due and return their identifiers."""
        return self._d.store.expire_due(self._d.clock())

    # -- running -----------------------------------------------------------------------------------------------------------------------------
    def run(self, task_id: str) -> dict[str, Any]:
        """Run a queued task to a terminal state, or resume one that recovery queued again. Returns the task as it ends.

        A crashed agent step is retried from the task's durable checkpoint while the task has retries (`budget.max_retries`) and time left, the
        same rule as recovery after a restart; then it ends as needs-attention. A step still running at the deadline ends the task as expired,
        and the owner's Stop ends it as cancelled. Nothing of this is ever reported as completed."""
        while True:
            try:
                return self._run_once(task_id)
            except _StepCrashed:
                if not self._after_crash(task_id):
                    return self._d.store.record(task_id)

    def _after_crash(self, task_id: str) -> bool:
        """Decide what a crashed step means. Returns True when the task was queued again to be retried now."""
        d, now = self._d, self._d.clock()
        record = d.store.record(task_id)
        if record["state"] in TERMINAL:
            return False
        if record["cancel_requested"]:
            self._to(task_id, "cancelled", reason="cancelled", events=[{"type": "error", "error": user_error("task_cancelled", task_id)}])
            return False
        if now >= datetime.fromisoformat(record["deadline"]):
            self._to(task_id, "expired", reason="expired", events=[{"type": "error", "error": user_error("task_expired", task_id)}])
            return False
        if record["attempt"] < record["budget"]["max_retries"]:
            self._to(task_id, "queued")  # from its checkpoint: what was already retrieved or drafted is reused, nothing has an outside effect
            d.log.emit("task.recovered", "tasks", task_id, reason_code="requeued", state_to="queued")
            return True
        self._fail(task_id, "needs_attention")
        d.log.emit("task.recovered", "tasks", task_id, reason_code="needs_attention", state_to="failed")
        return False

    def _step(self, task_id: str, work: Callable[[], Any]) -> Any:
        """Run one agent step under the orchestrator's supervision: bounded by the task's deadline, stopped by the owner's Stop, a crash classified."""
        d = self._d
        deadline = datetime.fromisoformat(d.store.record(task_id)["deadline"])
        done = supervise(
            work, deadline=deadline, cancelled=lambda: d.store.stopping(task_id), clock=d.clock, poll=STEP_POLL_SECONDS, name=f"atlas-step-{task_id}"
        )
        if done.kind == "ok":
            return done.value
        if done.kind == "cancelled":
            self._to(task_id, "cancelled", reason="cancelled", events=[{"type": "error", "error": user_error("task_cancelled", task_id)}])
            raise _Stop(d.store.record(task_id))
        if done.kind == "expired":
            self._to(task_id, "expired", reason="expired", events=[{"type": "error", "error": user_error("task_expired", task_id)}])
            raise _Stop(d.store.record(task_id))
        error = done.error
        if isinstance(error, _STEP_OUTCOMES) or not isinstance(error, Exception):
            raise error  # type: ignore[misc]  # the task path's own outcomes, handled where they always were
        raise _StepCrashed from None

    def _run_once(self, task_id: str) -> dict[str, Any]:
        try:
            return self._run(task_id)
        except _Stop as stop:
            return stop.record
        except (
            PermissionRevoked
        ) as revoked:  # a grant was revoked after the task started: stop before anything more is read or sent, and say what actually happened
            record = self._d.store.record(task_id)
            self._deny(task_id, record["source_scope"], revoked.denied)
            return self._d.store.record(task_id)
        except PolicyViolation:  # a retriever or a caller tried to go around the policy: the task ends, nothing it found is used
            self._fail(task_id, "needs_attention")
            return self._d.store.record(task_id)
        except CoreError as error:
            record = self._d.store.record(task_id)
            if (
                error.code == "conflict" and record["state"] in TERMINAL
            ):  # cancelled or expired by someone else between two steps: that outcome stands, nothing is overwritten
                return record
            raise

    def _run(self, task_id: str) -> dict[str, Any]:
        d = self._d
        record = d.store.record(task_id)
        if record["state"] in TERMINAL:
            return record
        if record["state"] != "queued":
            raise CoreError("conflict")
        self._to(task_id, "running")
        step, data = d.store.checkpoint(task_id)
        done = STEPS.index(step)
        self._catch_up(task_id, done)
        decision, token = self._token(task_id, record["source_scope"])
        if "specialist_grants" in data and data["specialist_grants"] != {kind: list(grant) for kind, grant in token.grants.items()}:
            self._deny(task_id, record["source_scope"], _denied_now(decision, frozenset(data["specialist_grants"])))
            return d.store.record(task_id)
        if "watched_review" in data and not self._watch_allowed(data["watched_review"]):
            self._fail(task_id, "needs_attention")
            return d.store.record(task_id)
        self._revalidate(task_id, record["source_scope"], decision, token, data, done)
        question = d.store.objective(task_id)
        if "owner_reply" in data:
            question = f"{question}: {data['owner_reply']}"  # UC-030: the reply completes the request the run asked about
        passages = data["passages"] if done >= STEPS.index("retrieved") else self._retrieve(task_id, token, question)
        if done < STEPS.index("drafted"):
            self._draft(task_id, token, question, passages)
        envelope = d.store.answer(task_id) if done >= STEPS.index("verified") else self._verify(task_id, record, passages, decision["denied"])
        return self._finish(task_id, envelope)

    def _catch_up(self, task_id: str, done: int) -> None:
        """A resumed task walks through the states it had already reached (nothing is recomputed) so the lifecycle stays strict."""
        for state in ("retrieved", "drafted", "verified")[: max(0, done - 1)]:
            self._to(task_id, state)

    def _token(self, task_id: str, scope: list[str]) -> tuple[dict[str, Any], PermitToken]:
        decision, token = self._d.policy.decide(scope, self._d.clock(), talk=True)  # decided again now: a grant may have been revoked since the task was made
        if token is None:
            self._deny(task_id, scope, decision["denied"])
            raise _Stop(self._d.store.record(task_id))
        return decision, token

    def _revalidate(self, task_id: str, scope: list[str], decision: dict[str, Any], token: PermitToken, data: dict[str, Any], done: int) -> None:
        """Work saved under an earlier permission (retrieved passages, a draft's citations, a verified answer) is used only if every source it touches is still permitted now.
        If any is not (a grant was revoked while another stayed), the task fails closed: nothing saved is reused and the stale answer is replaced."""
        d, now = self._d, self._d.clock()
        touched = {p["evidence"]["source_type"] for p in data.get("passages", [])} | {c["evidence"]["source_type"] for c in data.get("citations", [])}
        if done >= STEPS.index("verified"):
            touched |= _cited_types(d.store.answer(task_id))
        revoked = frozenset(
            touched - self._valid_types(data, token, now)
        )  # same grant identity and ceiling as at retrieval, and every saved item still covered
        if revoked:
            self._deny(task_id, scope, _denied_now(decision, revoked))
            raise _Stop(d.store.record(task_id))

    def _valid_types(self, data: dict[str, Any], token: PermitToken, now: datetime) -> frozenset[str]:
        """The source types whose SAVED material may still be used under this token. A type qualifies only if the token's grant for it has the same identity and ceiling as the one the
        material was retrieved under (a revoke and re-grant, or a changed ceiling, never lets old data through, broader or not), and every saved passage of that type still has a
        trusted label (re-read from the source store) that the current ceiling covers. A missing binding or label fails closed."""
        bound = data.get("grant_binding", {})
        passages = data.get("passages", [])
        ok = set()
        for source_type in token.permitted:
            same = source_type in bound and tuple(bound[source_type]) == token.grants[source_type]
            if not same:
                continue
            owned = (p for p in passages if p["evidence"]["source_type"] == source_type)
            covered = all(token.allows_item(source_type, label, now) for label in self._labels.exact_batch(owned))
            if covered:
                ok.add(source_type)
        return frozenset(ok)

    def _boundary(self, task_id: str) -> None:
        d, now = self._d, self._d.clock()
        record = d.store.record(task_id)
        if record["cancel_requested"]:
            self._to(task_id, "cancelled", reason="cancelled", events=[{"type": "error", "error": user_error("task_cancelled", task_id)}])
            raise _Stop(d.store.record(task_id))
        if now >= datetime.fromisoformat(record["deadline"]):
            self._to(task_id, "expired", reason="expired", events=[{"type": "error", "error": user_error("task_expired", task_id)}])
            raise _Stop(d.store.record(task_id))

    def _retrieve(self, task_id: str, token: PermitToken, question: str) -> list[dict[str, Any]]:
        d = self._d
        self._boundary(task_id)
        d.faults.hit("before:retrieved")
        if d.retrieval_started is not None:
            d.retrieval_started()
        _, prior = d.store.checkpoint(task_id)
        if "watched_review" in prior:
            d.store.note(task_id, {"retrieval_started": [prior["watched_review"]["source"]]}, d.clock())
            d.faults.hit("after:attempt")
            result = self._step(task_id, lambda: self._watch_passages(prior["watched_review"], token))
        elif "chat_team" in prior:
            # An ordinary chat team retries its validated, source-scoped plan; it must not
            # turn the full permission scope into a search of every connected source.
            result = self._ordinary_retrieve(task_id, token, question)
        elif "specialist_grants" in prior and self._is_errand(task_id):
            d.store.note(task_id, {"retrieval_started": sorted(token.permitted)}, d.clock())
            d.faults.hit("after:attempt")
            result = self._agent_retrieve(task_id, token, question)
        elif "specialist_grants" in prior:
            d.store.note(task_id, {"retrieval_started": sorted(token.permitted)}, d.clock())
            d.faults.hit("after:attempt")
            result = self._workforce_retrieve(task_id, token, question, self._plan(task_id, token, question))
        else:
            # Ordinary owner chat records only the sources the model actually selected.
            result = self._ordinary_retrieve(task_id, token, question)
        result = self._with_photos(token, prior.get("photos") or [], result, now=bool(prior.get("photo_sent")))
        d.log.emit("retrieval.finished", "gate", task_id, count=len(result.passages))
        d.faults.hit("mid:retrieved")
        binding = {
            t: list(g) for t, g in token.grants.items()
        }  # the grant (identity, ceiling) this material was retrieved under: kept with it, never overwritten
        coverage = (
            build_coverage(result.searched_types, {}, d.clock())
            if "watched_review" in prior
            else self._retrieval_coverage(token, result.searched_types, result.capped_types)
        )
        self._commit_restricted(
            binding,
            set(result.searched_types) | {p["evidence"]["source_type"] for p in result.passages},
            lambda: self._to(
                task_id,
                "retrieved",
                step="retrieved",
                data={
                    "passages": result.passages,
                    "excluded_sensitive": result.excluded_sensitive,
                    "grant_binding": binding,
                    "coverage": coverage,
                    "coverage_types": list(result.searched_types),
                    "capped_types": list(result.capped_types),
                },
            ),
        )
        d.faults.hit("after:retrieved")
        return result.passages

    def _commit_restricted(self, recorded: dict[str, Any], used: set[str], commit: Callable[[], None]) -> None:
        """A grant that ended before persistence cannot be used to store its derived task result."""
        gate = self._d.commit_with_grants
        restricted = used & {MONEY_DOMAIN, HEALTH_DOMAIN}
        if gate is None or not restricted:
            commit()
            return
        bindings = {source: recorded[source][0] for source in restricted if recorded.get(source)}
        missing = restricted - bindings.keys()
        if not missing:
            missing = set(gate(bindings, commit))
        if missing:
            raise PermissionRevoked([{"source_type": source, "reason_code": "grant_revoked"} for source in sorted(missing)])

    def _watch_allowed(self, watched: dict[str, Any]) -> bool:
        current = self._d.watch_current
        return current is not None and current(watched["source"], watched["grant"], watched["rule"])

    def enqueue_watch_review(self, source: str, grant: str, rule: str, raw_refs: dict[str, str], day: str) -> None:
        """Queue a watch review for a source, grant and rule, if the policy allows it."""
        d = self._d
        watched = {"source": source, "grant": grant, "rule": rule, "refs": raw_refs}
        _, permit = d.policy.decide([source], d.clock())
        if permit is None or permit.grants[source][0] != grant or not self._watch_allowed(watched):
            return
        key = hashlib.sha256(f"{source}:{grant}".encode()).hexdigest()[:32]
        self.submit(
            {
                "objective": WATCH_REVIEW_QUESTION,
                "source_scope": [source],
                "budget": {"max_seconds": 180, "max_retries": 1},
                "idempotency_key": f"highlights-watch-{day}-{key}",
            },
            watched=watched,
        )

    def _watch_passages(self, watched: dict[str, Any], token: PermitToken) -> Retrieved:
        d, source = self._d, watched["source"]
        read = d.watch_fingerprints
        if read is None or not self._watch_allowed(watched) or source not in token.permitted:
            raise PolicyViolation("watch_no_longer_permitted")
        refs = watched["refs"]
        initial = read(source)
        if initial is None:
            raise PolicyViolation("watch_source_unavailable")
        passages = self._item_passages(source, refs, token, initial, lambda: self._watch_allowed(watched))
        final = read(source)
        if final is None or not self._watch_allowed(watched):
            raise PolicyViolation("watch_no_longer_permitted")
        confirmed = [p for p in passages if final.get(p["evidence"]["source_id"], ("", None))[0] == refs[p["evidence"]["source_id"]]]
        return Retrieved(confirmed, searched_types=(source,))

    def _item_passages(
        self, source: str, refs: Mapping[str, str], token: PermitToken, prints: Mapping[str, tuple[str, str | None]], allowed: Callable[[], bool]
    ) -> list[dict[str, Any]]:
        """An excerpt of each named item whose version is still the one noticed, within the token's sensitivity ceiling."""
        d = self._d
        passages: list[dict[str, Any]] = []
        for ident, expected in refs.items():
            if prints.get(ident, ("", None))[0] != expected or not allowed():
                continue
            stored = d.sources.get(ident)
            if stored is None or stored.source_type != source or not stored.text:
                continue
            if not token.allows_item(source, self._labels.of_source(stored), d.clock()):
                continue
            end = min(len(stored.text), WATCH_EXCERPT_LIMIT)
            evidence = {
                "source_id": ident,
                "version_sha256": stored.version_sha256,
                "source_type": source,
                "locator": {"kind": "span_only"},
                "span": {"start": 0, "end": end},
            }
            passages.append({"evidence": evidence, "text": stored.text[:end]})
        return passages

    def _ordinary_retrieve(self, task_id: str, token: PermitToken, question: str) -> Retrieved:
        """The model decides whether personal sources are needed before any source is read.

        For the active local owner, the planner runs first and selects only relevant permitted sources.
        A plan with no lookup means no retrieval. A plan that could not be read is asked for once more; if it still cannot be read, the owner's
        own words are looked up in the saved indexes of the permitted sources. A paired device is planned the same way within its own grants.
        """
        d = self._d

        def read(query: str, only: str | None = None) -> Retrieved:
            # grants re-checked immediately before each source is read
            return self._step(task_id, lambda: self._retrieval.fetch(token, d.retriever, query, d.clock(), d.policy, d.clock, only=only))

        creator = d.store.creator(task_id)

        def own_words() -> Retrieved:
            d.store.note(task_id, {"retrieval_started": sorted(token.permitted)}, d.clock())
            d.faults.hit("after:attempt")
            return self._step(
                task_id,
                lambda: self._with_previous_question(task_id, token, self._retrieval.fetch(token, d.retriever, question, d.clock(), d.policy, d.clock)),
            )

        # A paired phone is planned like the owner: the plan only narrows what its own grants permit. Actions and memory stay owner-only.
        if not creator or not self._can_plan(task_id):
            return own_words()

        # Intent and source selection precede retrieval. The planner receives no document passages.
        queries = self._plan(task_id, token, question)
        if self._becomes_errand(task_id, token):
            return self._agent_retrieve(task_id, token, question)
        _, saved = d.store.checkpoint(task_id)
        plan = saved.get("chat_plan", {})
        if plan.get("team") is True and len(queries) > 1:
            # Only an explicit multi-source plan earns specialist analysis. Keep the full
            # grant snapshot for revocation checks, but retry through this scoped planner path.
            d.store.note(
                task_id,
                {
                    "chat_team": True,
                    "specialist_grants": {kind: list(grant) for kind, grant in token.grants.items()},
                },
                d.clock(),
            )
        ledger = d.ledger is not None and bool(plan.get("ledger"))
        if ledger and plan["ledger"]["all"]:  # every one of something: from the whole ledger, not from the best search hits
            d.store.note(task_id, {"retrieval_started": sorted(token.permitted)}, d.clock())
            d.faults.hit("after:attempt")
            return self._step(task_id, lambda: self._with_ledger(task_id, token, question, queries, Retrieved([])))
        if queries:
            # Durable marker immediately before the selected reads, never for sources the model did not choose.
            d.store.note(task_id, {"retrieval_started": sorted(queries)}, d.clock())
            d.faults.hit("after:attempt")
        if not queries:
            # A plan that chose no source reads nothing. One that could not be read, even on the second try, decided nothing, so the
            # owner's own words are looked up in the saved indexes: an answer does not go missing because of a garbled reply.
            if ledger:
                return self._step(task_id, lambda: self._with_ledger(task_id, token, question, queries, Retrieved([])))
            return Retrieved([]) if plan.get("proposed") else own_words()
        found = _merged([read(query, source) for source, asked in sorted(queries.items()) for query in asked.split(chat_plan.BETWEEN)])
        if not found.passages:  # the owner's own words, when the model's find nothing
            found = _merged([found, *(read(question, source) for source in sorted(queries))])
        return self._step(task_id, lambda: self._with_ledger(task_id, token, question, queries, found))

    @staticmethod
    def _model_selection(d: Any) -> dict[str, str]:
        """What the owner selected when a task is asked: the model mode and the model choice, each only when this Core reports it."""
        out: dict[str, str] = {}
        if d.mode is not None:
            out["model_mode"] = d.mode()
        if d.model_choice is not None:
            out["model_choice"] = d.model_choice()
        return out

    def _can_plan(self, task_id: str) -> bool:
        eligible = self._d.model_eligible
        return eligible is None or eligible(self._d.store.checkpoint(task_id)[1].get("model_mode"))

    def _plan(self, task_id: str, token: PermitToken, question: str) -> dict[str, str]:
        """The model's source selections for the chat. It sees no passages; chat_plan checks its decision. Empty or rejected plans select no sources. A plan is stored once so a retry repeats no planning or retrieval decision."""
        d = self._d
        _, prior = d.store.checkpoint(task_id)
        if "chat_plan" in prior:
            return dict(prior["chat_plan"]["queries"])
        text = ""
        try:
            asked = tuple((before, "") for _, before, _ in self._earlier_turns(task_id, token))
            context = self._builder.build(token, question, [], d.clock(), purpose="plan", turns=asked)
            text = self._step(task_id, lambda: self._plan_call(task_id, token, context)).text
        except (ModelUnavailable, RuntimeFailure):
            text = ""  # no model, or the model failed: the plan is optional, so the reads still run with the owner's question
            d.store.note(task_id, {"plan_refused": True}, d.clock())
        except _StepCrashed:
            # an unclassified planning error: the plan is optional, so it degrades to no plan and the direct search answer stands (not a crash of the task)
            text = ""
        plan = chat_plan.validate(text, token.permitted, question)
        if text and plan.reason == "not_a_plan":  # one more try for a garbled reply, so a personal question is not answered as if there were nothing to read
            with contextlib.suppress(ModelUnavailable, RuntimeFailure, _StepCrashed):  # the first, rejected plan stands
                plan = chat_plan.validate(self._step(task_id, lambda: self._plan_call(task_id, token, context)).text, token.permitted, question)
        d.store.note(
            task_id,
            {
                "chat_plan": {
                    "queries": plan.queries,
                    "proposed": plan.proposed,
                    "reason": plan.reason,
                    "named": list(plan.named),
                    "team": plan.team,
                    "ledger": plan.ledger,
                    "errand": plan.errand,
                    "reply": plan.reply,
                }
            },
            d.clock(),
        )
        self._keep_asked(task_id, plan.remember)
        return plan.queries

    def _becomes_errand(self, task_id: str, token: PermitToken) -> bool:
        """UC-004 / UC-030: a chat message that asks for something to be done becomes an errand: the same step plan, checks, approvals, receipt and pause as one
        started as such. Only for the owner on this Mac, and only where actions exist. Marked in the task, so a restart resumes it as an errand."""
        d = self._d
        saved = d.store.checkpoint(task_id)[1]
        creator = d.store.creator(task_id)
        if creator is None or d.owner_client_active is None or not d.owner_client_active(creator):
            return False
        if not token.permitted or not saved.get("chat_plan", {}).get("errand") or d.agent_act is None or len(token.permitted) > ask_workforce.MAX_SOURCES:
            return False
        if "errand" not in saved:
            grants = {kind: list(grant) for kind, grant in token.grants.items()}
            d.store.note(
                task_id, {"errand": True, "specialist_grants": grants, "specialist_receipt": ask_workforce.planned_receipt(token.permitted)}, d.clock()
            )
        return True

    def _is_errand(self, task_id: str) -> bool:
        d = self._d
        return d.store.record(task_id)["idempotency_key"].startswith(goal_workflow.AGENT_PREFIX) or "errand" in d.store.checkpoint(task_id)[1]

    def _keep_asked(self, task_id: str, facts: tuple[tuple[str, str], ...]) -> None:
        """PRD-P05: "Remember that ..." in the chat. Only the owner's own ordinary chat keeps a fact; a temporary chat, a paired device and a stopped task do not."""
        d = self._d
        creator = d.store.creator(task_id)
        if not facts or d.remember is None or creator is None or not self._uses_memory(task_id):
            return
        if d.owner_client_active is None or not d.owner_client_active(creator) or d.store.stopping(task_id):
            return
        kept = [made for fact, topic in facts if (made := d.remember(fact, topic, creator)) is not None]
        d.store.note(task_id, {"kept_facts": kept}, d.clock())  # ids only

    def _plan_call(self, task_id: str, token: PermitToken, context: ModelContext) -> Any:
        """The planning model call. A runtime failure is an unavailable model for the plan (ModelUnavailable is a step outcome; a RuntimeFailure would be read as a crash and retried)."""
        saved = self._d.store.checkpoint(task_id)[1]
        mode = saved.get("model_mode")  # UC-L09: the mode the task was asked under plans it too
        try:
            with task_mode(mode, choice=saved.get("model_choice")):
                return self._model.plan(token, context, self._d.clock())
        except RuntimeFailure:
            raise ModelUnavailable("plan_runtime_failure") from None

    def _specialist_notes(self, task_id: str, token: PermitToken, question: str, passages: list[dict[str, Any]]) -> tuple[tuple[str, str], ...]:
        """A question the planner says must combine sources, too long for the writer to hold whole: each specialist works out its own part with the local model, in its own context that holds only its own source's
        passages. They take turns, because one Mac holds one model. A specialist that fails is left out; the writer still has every passage. The notes
        are drafts for the writer only: they are not stored, not shown and never evidence."""
        d = self._d
        saved = d.store.checkpoint(task_id)[1]
        if "specialist_grants" not in saved:
            return ()
        notes: list[tuple[str, str]] = []
        working: list[dict[str, Any]] = []
        for source, role in ask_workforce.thinkers(saved.get("chat_plan"), passages):
            self._boundary(task_id)
            working.append({"source_type": source, "role": role, "done": False})
            d.store.note(task_id, {"specialist_work": working}, d.clock())  # who is at work, never what was found
            own = [item for item in passages if item["evidence"]["source_type"] == source]
            context = self._builder.build(token, question, own, d.clock(), "specialist")
            try:
                text = self._draft_step(task_id, token, context, saved.get("model_mode"), None, saved.get("model_choice"), live=False).text.strip()
            except (ModelUnavailable, RuntimeFailure, _StepCrashed):
                text = ""
            working[-1]["done"] = True
            d.store.note(task_id, {"specialist_work": working}, d.clock())
            if text and not skill_calls.looks_like_call(text):
                notes.append((f"{role.capitalize()} ({source})", text))
        return tuple(notes)

    def _workforce_retrieve(self, task_id: str, token: PermitToken, question: str, queries: Mapping[str, str] | None = None) -> Retrieved:
        d = self._d
        owner = d.store.creator(task_id)
        if owner is None:
            raise PolicyViolation("missing_workflow_owner")

        def stopped() -> bool:
            return d.store.stopping(task_id) or (d.owner_client_active is not None and not d.owner_client_active(owner))

        def read(source: str) -> Retrieved:
            # each source is read with its planned query (chat_plan); the owner's question when no plan was accepted
            def one(query: str) -> Retrieved:
                return self._retrieval.fetch(token, d.retriever, query, d.clock(), d.policy, d.clock, only=source, stopped=stopped)

            planned = (queries or {}).get(source)
            if planned is None:
                return one(question)
            queries_here = planned.split(chat_plan.BETWEEN)
            if len(queries_here) == 1:
                return one(planned)
            found = _merged([one(query) for query in queries_here])
            return found if found.passages else _merged([found, one(question)])  # the owner's own words, when several planned searches find nothing

        deadline = min(datetime.fromisoformat(d.store.record(task_id)["deadline"]), token.expires_at)
        gathered, rows = ask_workforce.collect(owner, token.permitted, deadline, d.clock, stopped, read)
        self._boundary(task_id)
        current, denied = d.policy.revalidate(token, d.clock())
        if current != token.permitted or denied:
            raise PermissionRevoked(denied)
        if stopped():
            raise PolicyViolation("workflow_owner_changed")
        if rows:
            unsearched = [{"source_type": row["source_type"], "reason_code": "specialist_" + str(row["state"])} for row in rows if row["state"] != "completed"]
            d.store.note(task_id, {"specialist_receipt": rows, "specialist_unsearched": unsearched}, d.clock())  # a partial answer names what was not searched
        if gathered is None:
            self._fail(task_id, "needs_attention")
            raise _Stop(d.store.record(task_id))
        return gathered

    def _agent_plan(self, task_id: str, token: PermitToken, question: str) -> dict[str, Any]:
        """The step plan, proposed once from the owner's words alone (no passages) and stored, so a restart never plans again. A background
        run plans within its smaller step limit (UC-030 resource priority)."""
        d = self._d
        _, prior = d.store.checkpoint(task_id)
        if "agent" in prior:
            return dict(prior["agent"])
        key = d.store.record(task_id)["idempotency_key"]
        background = goal_workflow.is_background(key)
        if not background and "owner_reply" not in prior and self._conversation_of(task_id).get("previous") is None and goal_workflow.too_vague(question):
            asked = goal_workflow.recommendation({"accepted": False, "steps": []}, [])
            d.store.note(task_id, {"essential_question": True, "recommendation": asked}, d.clock())
            d.store.wait_for_owner(task_id, d.clock(), d.clock() + REPLY_WINDOW)  # one essential question: nothing is read, planned or changed
            raise _Stop(d.store.record(task_id))
        limit = goal_workflow.MAX_BACKGROUND_STEPS if background else goal_workflow.MAX_AGENT_STEPS
        text = ""
        try:
            windows = d.agent_windows() if d.agent_windows is not None else []
            context = self._builder.build(token, question, [], d.clock(), purpose="agent_plan", windows=windows)
            text = self._step(task_id, lambda: self._plan_call(task_id, token, context)).text
        except (ModelUnavailable, RuntimeFailure):
            text = ""  # no plan: only the permitted sources are read
        actions = d.agent_actions() if d.agent_actions is not None else {}
        agent = goal_workflow.agent_plan(text, token.permitted, actions, task_id, question, d.clock().date().isoformat(), limit)
        d.store.note(task_id, {"agent": agent}, d.clock())
        return agent

    def _background_passages(self, token: PermitToken, refs: Any, read_prints: Any, passages: list[dict[str, Any]], searched: set[str]) -> None:
        """UC-030: adds the changed items' passages for each permitted source, in place (the planner never sees their text)."""
        for source in sorted(token.permitted):
            current = read_prints(source)
            passages.extend([] if current is None else self._item_passages(source, refs, token, current, lambda: True))
            searched.add(source)

    def _agent_retrieve(self, task_id: str, token: PermitToken, question: str) -> Retrieved:
        """Run the planned steps: reads through the gate, actions through the Action Gateway as the owner's request. Progress is saved after
        every step; an action's idempotency key is its task and step, so a resumed run cannot do it twice."""
        d = self._d
        agent = self._agent_plan(task_id, token, question)
        owner = d.store.creator(task_id)
        if owner is None:
            raise PolicyViolation("missing_workflow_owner")

        def active() -> bool:
            return d.owner_client_active is None or d.owner_client_active(owner)

        _, prior = d.store.checkpoint(task_id)
        passages: list[dict[str, Any]] = list(prior.get("passages", []))
        searched, capped = set(prior.get("agent_searched", [])), set(prior.get("agent_capped", []))
        excluded = [int(prior.get("excluded_sensitive", 0))]
        binding = {kind: list(grant) for kind, grant in token.grants.items()}
        refs, read_prints = prior.get("background_refs"), d.watch_fingerprints
        if refs and read_prints is not None and not passages:  # UC-030: the changed items themselves; the planner never sees their text
            self._background_passages(token, refs, read_prints, passages, searched)

        def search(source: str, query: str) -> None:
            read = self._step(task_id, lambda: self._retrieval.fetch(token, d.retriever, query, d.clock(), d.policy, d.clock, only=source))
            known = {json.dumps(p["evidence"], sort_keys=True) for p in passages}
            passages.extend(p for p in read.passages if json.dumps(p["evidence"], sort_keys=True) not in known)
            searched.update(read.searched_types)
            capped.update(read.capped_types)
            excluded[0] += read.excluded_sensitive

        def act(index: int, action: str, payload: dict[str, Any]) -> Mapping[str, Any]:
            if not active() or d.agent_act is None:
                raise PolicyViolation("workflow_owner_changed")
            key = f"{goal_workflow.AGENT_PREFIX}{task_id}-{index}"
            return d.agent_act(action, payload, key, lambda: active() and not d.store.stopping(task_id))

        def save() -> None:
            rows = _receipt_rows(d.store, task_id, agent)
            data = {
                "agent": agent,
                "recommendation": goal_workflow.recommendation(agent, sorted(searched)),
                "passages": passages,
                "grant_binding": binding,
                "agent_searched": sorted(searched),
                "agent_capped": sorted(capped),
                "excluded_sensitive": excluded[0],
                "specialist_receipt": rows,
            }
            self._commit_restricted(binding, searched, lambda: d.store.note(task_id, data, d.clock()))
            d.faults.hit("agent:saved")

        background = goal_workflow.is_background(d.store.record(task_id)["idempotency_key"])

        def hold() -> bool:
            """Paused by the owner, or a background run yielding to an owner request that is waiting (resource priority)."""
            return d.store.is_paused(task_id) or (background and d.store.has_queued(foreground=True))

        if goal_workflow.run_agent_steps(agent, search=search, act=act, boundary=lambda: self._boundary(task_id), save=save, hold=hold):
            save()  # what is done stays; the task goes back to the queue, without using a retry, until it is resumed
            self._to(task_id, "queued")
            raise _Stop(d.store.record(task_id))
        return Retrieved(passages, excluded[0], tuple(sorted(searched)), tuple(sorted(capped)))

    def set_agent_paused(self, task_id: str, owner: str, paused: bool) -> dict[str, Any]:
        """UC-030: the owner pauses an agent run at its next step boundary, or resumes it. Its plan and progress are kept."""
        d = self._d
        if d.store.creator(task_id) != owner or not self._is_errand(task_id):
            raise CoreError("not_found")
        record = d.store.set_paused(task_id, paused, d.clock())
        return {"task_id": task_id, "state": record["state"], "paused": d.store.is_paused(task_id)}  # the run's state only: no plan, question or source text

    def reply_to_agent_run(self, task_id: str, owner: str, answer: str) -> dict[str, Any]:
        """UC-030: the owner answers the question a waiting run asked; the run is queued again. Returns the run's state only."""
        d = self._d
        if d.store.creator(task_id) != owner or not self._is_errand(task_id):
            raise CoreError("not_found")
        budget = d.store.record(task_id)["budget"]["max_seconds"]
        record = d.store.owner_replied(task_id, answer.strip(), d.clock(), d.clock() + timedelta(seconds=budget))
        return {"task_id": task_id, "state": record["state"], "paused": d.store.is_paused(task_id)}

    def start_background(self, event: Any, owner: str, permitted: frozenset[str], changed: dict[str, str] | None = None) -> tuple[dict[str, Any], bool] | None:
        """UC-030: a permitted background event starts one agent run over its own source only. The same event always maps to the same task
        (its idempotency key), so a repeated event never runs twice. Returns None when the event is not admitted."""
        goal = goal_workflow.background_goal(event, permitted)
        if goal is None:
            return None
        request = {
            "objective": goal["question"],
            "source_scope": goal["scope"],
            "budget": {"max_seconds": AGENT_SECONDS, "max_retries": 1},
            "idempotency_key": goal["key"],
            "_specialist": True,
        }
        validate("TaskRequest", {k: v for k, v in request.items() if k != "_specialist"}, "1.1")
        return self.submit(request, owner, changed=changed)

    def _agent_progress(self, agent: Mapping[str, Any]) -> list[dict[str, Any]]:
        """The steps as the owner sees them. A held step shows what has since become of its approval."""
        rows = goal_workflow.agent_scrubbed(agent)["steps"]
        settled = {"used": "done", "failed": "failed", "withdrawn": "declined", "expired": "expired"}
        for row in rows:
            if row.get("action_id") is None:
                row.pop("action_id", None)
            if row["state"] == "held" and self._d.agent_approval is not None:
                row["state"] = settled.get(self._d.agent_approval(row["approval_id"]) or "", "held")
        return rows

    def _receipt_permit(self, task_id: str, record: Mapping[str, Any], data: Mapping[str, Any]) -> Any:
        """The live permit whose grants match the task's bindings. Anything else is not found."""
        d = self._d
        bindings = data.get("specialist_grants")
        _, permit = d.policy.decide(record["source_scope"], d.clock())
        if not bindings or permit is None or bindings != {kind: list(grant) for kind, grant in permit.grants.items()}:
            raise CoreError("not_found")
        return permit

    @staticmethod
    def _receipt_rows(record: Mapping[str, Any], data: Mapping[str, Any]) -> list[dict[str, Any]]:
        rows = data.get("specialist_receipt", [])
        if record["state"] in TERMINAL:
            replacement = {"cancelled": "cancelled", "expired": "expired"}.get(record["state"], "skipped")
            rows = [{**row, "state": replacement} if row["state"] == "queued" else row for row in rows]
        return rows

    def _receipt_steps(self, task_id: str, data: Mapping[str, Any]) -> dict[str, Any]:
        d = self._d
        steps = {"steps": self._agent_progress(data["agent"]), "paused": d.store.is_paused(task_id)} if "agent" in data else {}
        if not steps and data.get("essential_question"):
            steps = {"steps": [], "paused": d.store.is_paused(task_id)}  # waiting for the owner: nothing is planned yet
        if "recommendation" in data:
            steps["recommendation"] = data["recommendation"]
        return steps

    def specialist_receipt(self, task_id: str, owner: str) -> dict[str, Any]:
        """Return the receipt of a specialist task for its owner, if the owner created the task."""
        d = self._d
        if d.store.creator(task_id) != owner or (d.owner_client_active is not None and not d.owner_client_active(owner)):
            raise CoreError("not_found")
        record = d.store.record(task_id)
        _, data = d.store.checkpoint(task_id)
        permit = self._receipt_permit(task_id, record, data)
        rows = self._receipt_rows(record, data)
        current, denied = d.policy.revalidate(permit, d.clock())
        if current != permit.permitted or denied or (d.owner_client_active is not None and not d.owner_client_active(owner)):
            raise CoreError("not_found")
        steps = self._receipt_steps(task_id, data)
        return {"task_id": task_id, "state": record["state"], "specialists": rows, **steps}

    def _retrieval_coverage(self, token: PermitToken, types: tuple[str, ...], capped: tuple[str, ...] = ()) -> dict[str, Any]:
        d = self._d

        def guarded(source_type: str) -> CoverageProvider:
            def read() -> Mapping[str, Any]:
                permitted, denied = d.policy.revalidate(token, d.clock())
                if source_type not in permitted or denied:
                    raise PermissionRevoked(denied)
                report = dict(d.coverage[source_type]())
                if source_type in capped:  # PRD-Q09: this search hit its result limit, so the source is reported partial, never complete
                    report["result_limited"] = True  # not `coverage_limited`: an unfinished scan must still read as indexing
                return report

            return read

        return build_coverage(types, {name: guarded(name) for name in types if name in d.coverage}, d.clock())

    def _no_evidence(self, task_id: str) -> None:
        """Nothing usable was found and the model has no reply to give (none is installed, items were held back, or its reply stated what it cannot know). The 'draft' is a fixed plain statement with no citation
        and no source content, and the answer is marked partial and unverified, so nothing reads as an answer from sources."""
        installed = self._d.model_eligible is None or self._d.model_eligible(None)
        payload = {
            "draft": NO_EVIDENCE_TEXT if installed else NO_MODEL_TEXT,
            "citations": [],
            "truncated": False,
            "language": vars(LanguageIn()),
            "partial": True,
            "call_metrics": [],
        }
        self._to(task_id, "drafted", step="drafted", data=payload)
        self._d.faults.hit("after:drafted")

    def _prioritize_personal_sources(self, task_id: str, question: str, passages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A current owner's exact saved topic may rank a passage already retrieved under the task permit."""
        d = self._d
        creator = d.store.creator(task_id)
        if not creator or d.personal_source_priority is None or d.owner_client_active is None or not d.owner_client_active(creator):
            return passages
        if self.is_temporary(task_id):  # PRD-P05 temporary chat: a temporary conversation reads no memory, not even to rank
            return passages
        ids = frozenset(p["evidence"]["source_id"] for p in passages)
        order = d.personal_source_priority(question, ids)
        if not order or not d.owner_client_active(creator):
            return passages
        priority = {source: number for number, source in enumerate(order) if source in ids}
        return sorted(passages, key=lambda p: priority.get(p["evidence"]["source_id"], len(order)))

    def _answer_with_web(  # noqa: PLR0913 - one named input per source
        self,
        task_id: str,
        token: PermitToken,
        context: ModelContext,
        answer: Any,
        mode: str | None,
        priority: str | None,
        choice: str | None,
        facts: tuple[str, ...],
    ) -> tuple[Any, ModelContext, list[dict[str, float]], int]:
        """web_lookup: the model may ask for a public lookup (at most two); each one runs through the personal-data filter, then the owner's switch,
        then the public-only search, and its result goes back to the model as one line. Returns the answer, the context carrying the result lines,
        the metrics of the answers this loop replaced, and the number of lookups. A reply that is not a call is returned unchanged."""
        d = self._d
        if not chat_web_tool.looks_like_call(answer.text):
            return answer, context, [], 0
        latest = [answer]
        replaced: list[dict[str, float]] = []

        def ask(lines: tuple[str, ...]) -> str:
            replaced.append(dict(latest[0].metrics or {}))  # the answer this round replaces is counted here; the last one is counted by the skill loop
            nxt = self._draft_step(task_id, token, replace(context, web=lines), mode, priority, choice)
            latest[0] = nxt
            return nxt.text

        search = d.web_search if d.web_search is not None else chat_web_tool.no_search
        private = [
            *(p["text"] for p in context.passages),
            *facts,
            *(text for turn in context.turns for text in turn),
            *(text for note in context.notes for text in note),
        ]
        outcome = chat_web_tool.answer(
            answer.text,
            ask,
            chat_web_tool.enabled_switch(d.chat_internet),
            search,
            personal_values=facts,
            question=context.question,
            private_text=private,
        )
        final = latest[0] if outcome.text == latest[0].text else replace(latest[0], text=outcome.text, citations=())
        if not outcome.rounds and final is answer:
            return answer, context, [], 0
        return final, replace(context, web=outcome.lines), replaced, outcome.rounds

    def _answer_with_skills(
        self, task_id: str, token: PermitToken, rnd: _DraftRound, context: Any, answer: Any
    ) -> tuple[Any, Any, list[dict[str, Any]], int, dict[str, Any], list[dict[str, Any]]]:
        """Let the model call its allowed skills in turn (at most MAX_CALLS rounds), then return the final answer and its bookkeeping."""
        d = self._d
        question, ranked, facts, turns = rnd.question, rnd.ranked, rnd.facts, rnd.turns
        mode, priority, choice = rnd.mode, rnd.priority, rnd.choice
        measured = [dict(answer.metrics or {})]  # one entry per answer-writing model call, numbers only
        added: list[dict[str, Any]] = []
        calls = 0
        limits: dict[str, Any] = {"capped": set(), "excluded": 0}  # what the model's own searches hit (PRD-Q09) or left out (sensitive items)
        for _ in range(skill_calls.MAX_CALLS):
            call = skill_calls.parse_model_text(answer.text)
            if call is None:
                if skill_calls.looks_like_call(answer.text):
                    answer = skill_calls.refused_answer(answer)  # asked for a skill that cannot run: never shown as the answer
                break
            found = self._run_skill(task_id, token, call, [*context.passages, *added], limits)
            if found is None:
                answer = skill_calls.refused_answer(answer)
                break
            added += found
            calls += 1
            context = replace(
                self._builder.build(token, question, self._prioritize_personal_sources(task_id, question, ranked + added), d.clock(), facts=facts, turns=turns),
                web_tool=context.web_tool,
                web=context.web,
            )
            answer = self._draft_step(task_id, token, context, mode, priority, choice)
            measured.append(dict(answer.metrics or {}))
        if skill_calls.looks_like_call(answer.text):
            answer = skill_calls.refused_answer(answer)  # still asked for after the last allowed round: never shown as the answer
        return answer, context, added, calls, limits, measured

    def _draft_setup(self, task_id: str, token: PermitToken, question: str, passages: list[dict[str, Any]]) -> tuple[Any, ...] | None:
        d = self._d
        facts, turns, chat_record = self._chat_context(task_id, token, question)
        background = d.store.record(task_id)["idempotency_key"].startswith("highlights-")
        planned = d.store.checkpoint(task_id)[1].get("chat_plan", {})
        talk = not passages and not background and bool(planned.get("proposed")) and not planned.get("queries")
        alone = talk or (not passages and not facts and not any(answer for _, answer in turns))
        if alone and (background or not self._can_plan(task_id) or d.store.checkpoint(task_id)[1].get("excluded_sensitive")):
            self._no_evidence(task_id)
            return None
        ranked = self._prioritize_personal_sources(task_id, question, passages)
        purpose = "talk" if talk else "reply" if alone else "answer"
        context = self._builder.build(token, question, ranked, d.clock(), purpose, facts=facts, turns=turns)
        context = replace(context, coverage=d.store.checkpoint(task_id)[1].get("unread", ""))
        d.log.emit("model.requested", "gate", task_id, count=len(context.passages))
        return facts, turns, chat_record, background, planned, talk, alone, ranked, context

    def _draft(self, task_id: str, token: PermitToken, question: str, passages: list[dict[str, Any]]) -> None:
        d = self._d
        self._boundary(task_id)
        d.faults.hit("before:drafted")
        if listed := d.store.checkpoint(task_id)[1].get("ledger_answer"):
            return self._draft_listed(task_id, token, listed, passages)
        setup = self._draft_setup(task_id, token, question, passages)
        if setup is None:
            return
        facts, turns, chat_record, background, planned, talk, alone, ranked, context = setup
        try:
            saved = d.store.checkpoint(task_id)[1]
            if saved.get("plan_refused") and "specialist_grants" not in saved:
                raise ModelUnavailable("plan_refused")  # a question the model just refused to plan is not put to it again
            mode, choice = saved.get("model_mode"), saved.get("model_choice")
            priority = "background" if background else None
            # helpers cost one model call each, in turn: only when the writer cannot hold everything does a helper add anything
            notes = self._specialist_notes(task_id, token, question, ranked) if context.truncated and not (alone or background) else ()
            context = replace(context, notes=notes, web_tool=chat_web_tool.enabled(d.chat_internet))  # web_lookup: only while the owner's switch is on
            ready = str(planned.get("reply") or "") if talk else ""  # already answered while it decided: not asked a second time
            added, calls, limits, measured, web_calls = _empty_draft_metadata()
            if ready:
                # The planner has already produced the complete conversational reply. Do not
                # wake web tools, specialist agents or a second model pass for a turn that
                # explicitly selected no personal sources and requested no action.
                answer = ModelAnswer(ready)
            else:
                answer = self._draft_step(task_id, token, context, mode, priority, choice)
                answer, context, web_measured, web_calls = self._answer_with_web(task_id, token, context, answer, mode, priority, choice, facts)
                rnd = _DraftRound(question, ranked, facts, turns, mode, priority, choice)
                answer, context, added, calls, limits, measured = self._answer_with_skills(task_id, token, rnd, context, answer)
                measured = [*web_measured, *measured]
            answer = self._fully_cited(answer, context, added)
            answer = self._standing(task_id, answer, context, added) or answer  # one sentence that cannot be proven never takes the rest with it
            if not background and not self._would_hold(task_id, answer, context, added):
                answer = self._second_try(task_id, token, context, added, _DraftRound(question, ranked, facts, turns, mode, priority, choice), answer, measured)
        except ModelUnavailable:
            if alone:
                return self._no_evidence(task_id)
            self._fail(task_id, "model_unavailable")
            raise _Stop(d.store.record(task_id)) from None
        alone = alone and not added
        reply = self._is_reply(answer, context, facts, turns, talk=talk, alone=alone)
        if alone and not reply:
            return self._no_evidence(task_id)
        d.faults.hit("mid:drafted")
        payload = {**self._draft_payload(task_id, token, answer, context, added, calls, limits), **chat_record, "call_metrics": measured}
        if reply:
            # talk: the message needed no record, so nothing about it is unfinished
            payload |= {"reply": True, "talk": talk and alone, "partial": payload.get("partial", False) or (alone and not talk)}
        if web_calls:
            payload["web_calls"] = web_calls  # a count only, never the query words or the result text
        self._commit_restricted(
            {source: list(grant) for source, grant in token.grants.items()},
            {p["evidence"]["source_type"] for p in ranked},
            lambda: self._to(task_id, "drafted", step="drafted", data=payload),
        )
        d.faults.hit("after:drafted")

    def _second_try(
        self,
        task_id: str,
        token: PermitToken,
        context: ModelContext,
        added: list[dict[str, Any]],
        rnd: _DraftRound,
        first: ModelAnswer,
        measured: list[dict[str, Any]],
    ) -> ModelAnswer:
        """One more draft, told only that the first did not match; the first stands when the second does no better."""
        second = self._fully_cited(self._draft_step(task_id, token, replace(context, again=True), rnd.mode, rnd.priority, rnd.choice), context, added)
        measured.append(dict(second.metrics or {}))
        standing = None if skill_calls.looks_like_call(second.text) else self._standing(task_id, second, context, added, last=True)
        return standing or first

    def _draft_listed(self, task_id: str, token: PermitToken, listed: Mapping[str, Any], passages: list[dict[str, Any]]) -> None:
        """The draft of a question for all of something: the list code wrote from the ledger, citing the exact words behind it."""
        d = self._d
        payload = {
            "draft": listed["text"],
            "citations": [{"evidence": evidence} for evidence in listed["evidence"]],
            "truncated": False,
            "language": vars(LanguageIn()),
            "partial": "unread" in d.store.checkpoint(task_id)[1],
            "call_metrics": [],
        }
        self._commit_restricted(
            {source: list(grant) for source, grant in token.grants.items()},
            {p["evidence"]["source_type"] for p in passages},
            lambda: self._to(task_id, "drafted", step="drafted", data=payload),
        )
        d.faults.hit("after:drafted")

    @staticmethod
    def _is_reply(answer: Any, context: ModelContext, facts: tuple[str, ...], turns: tuple[tuple[str, str], ...], *, talk: bool, alone: bool) -> bool:
        """Whether the draft is shown as the model's own words, with no record behind it."""
        question = context.question
        if talk and alone:
            return bool(talk_reply(answer.text, [question, *context.web, *facts, *(text for turn in turns for text in turn)]))
        if alone:
            return bool(plain_reply(answer.text, [question, *context.web]))
        return not answer.citations and says_not_found(answer.text, question)

    @staticmethod
    def _fully_cited(answer: Any, context: ModelContext, added: list[dict[str, Any]]) -> Any:
        """The answer with the exact line behind every figure it states, when the model left one or all of them out. A reply that only says nothing was
        found states no record, so it is given none."""
        if not answer.citations and says_not_found(answer.text, context.question):
            return answer
        return replace(answer, citations=with_missing_citations(answer.text, answer.citations, [*context.passages, *added]))

    def _standing(self, task_id: str, answer: Any, context: ModelContext, added: list[dict[str, Any]], *, last: bool = False) -> Any:
        """The answer as it stands, or without the sentences its sources do not prove; None when it does not hold either way."""
        if self._would_hold(task_id, answer, context, added):
            return answer
        text = standing(answer.text, lambda said: self._would_hold(task_id, replace(answer, text=said), context, added), last=last)
        if text is None:
            return None
        self._d.log.emit("answer.shortened", "answer", task_id)  # content-free: that sentences without proof were left out, never which
        return replace(answer, text=text)

    def _would_hold(self, task_id: str, answer: Any, context: ModelContext, added: list[dict[str, Any]]) -> bool:
        """Whether this draft would be shown to the owner, by the same check that decides the saved answer."""
        scope = self._d.store.record(task_id)["source_scope"]
        evidence = [p["evidence"] for p in [*context.passages, *added]]
        if not evidence or (not answer.citations and says_not_found(answer.text, context.question)):
            return True  # no record is stated: the checks for a reply without records decide
        item = AnswerInput(task_id, answer.text, list(answer.citations), scope, [], evidence, False, False, answer.language)
        return holds(build_envelope(item, self._d.sources))

    def _draft_payload(
        self, task_id: str, token: PermitToken, answer: Any, context: ModelContext, added: list[dict[str, Any]], calls: int, limits: dict[str, Any]
    ) -> dict[str, Any]:
        """The draft's stored payload: the answer, citations, skill passages, excluded and capped counts, coverage and the model identity."""
        d = self._d
        payload = {
            "draft": answer.text,
            "citations": list(answer.citations),
            "truncated": context.truncated or answer.trimmed,
            "language": vars(answer.language),
        }
        if calls:
            payload["skill_passages"] = added  # passages the model asked for; verification checks citations against them too
            payload["skill_calls"] = calls  # a count only, never the query words
        if limits["excluded"]:
            payload["excluded_sensitive"] = int(d.store.checkpoint(task_id)[1].get("excluded_sensitive", 0)) + limits["excluded"]
        if limits["capped"]:  # a source the model's search hit its limit on is partial in the coverage the answer is made under, never complete
            saved = d.store.checkpoint(task_id)[1]
            covered = set(saved.get("coverage_types", [])) | limits["capped"]
            capped = limits["capped"] | set(saved.get("capped_types", []))  # the first search's limits stay reported
            payload["coverage"] = self._retrieval_coverage(token, tuple(sorted(covered)), tuple(sorted(capped)))
        agent = d.store.checkpoint(task_id)[1].get("agent")
        saved = d.store.checkpoint(task_id)[1]
        if "unread" in saved and saved.get("chat_plan", {}).get("ledger"):
            payload["partial"] = True  # asked about things the ledger has not finished reading: never presented as everything
        if agent is not None and goal_workflow.agent_incomplete(agent):
            payload["partial"] = True  # a step is held, failed or unplanned: never presented as the whole request done
        if answer.identity is not None:
            payload["model"] = dict(zip(("model_id", "role", "runtime"), answer.identity, strict=True))  # which local model wrote it (content-free)
            if answer.route_reason in ("primary_model", "deep_model", "fallback_model", "memory_fallback"):
                payload["model"]["route_reason"] = answer.route_reason
            if getattr(answer, "version", None) is not None:
                payload["model"]["version"] = answer.version  # PRD-4-06: the manifest revision that ran, closed form only
        return payload

    def _draft_step(
        self, task_id: str, token: PermitToken, context: ModelContext, mode: str | None, priority: str | None, choice: str | None = None, *, live: bool = True
    ) -> Any:
        """One model call for the draft or for one specialist's notes (`live` false: never shown as it is written), supervised as an agent step. UC-L09: the task's own mode and model choice are set inside the step's thread."""
        d = self._d

        def draft() -> Any:
            # live preview: only the first attempt streams, so a retry never appends a second answer after a discarded one; the checks decide the final
            sink = None if not live or d.store.streamed(task_id) else (lambda text: d.store.append_partial(task_id, text))
            with task_mode(mode, priority=priority, choice=choice), partial_answers(sink):
                return self._model.generate(token, context, d.clock())

        return self._step(task_id, draft)

    def _run_skill(
        self, task_id: str, token: PermitToken, call: skill_registry.Call, known: list[dict[str, Any]], limits: dict[str, Any]
    ) -> list[dict[str, Any]] | None:
        """Run one skill the model asked for. Returns the new passages it adds, or None when the call cannot run (refused, not wired).
        Only search-sources is wired; read-passage needs the task id, which the model is not given, so it is refused as not wired."""
        handlers = {"search-sources": lambda args: self._skill_search(task_id, token, args["query"], known, limits)}
        try:
            return list(skill_registry.dispatch(call, handlers))
        except skill_registry.CallRefused:
            return None

    def _skill_search(self, task_id: str, token: PermitToken, query: str, known: list[dict[str, Any]], limits: dict[str, Any]) -> list[dict[str, Any]]:
        """search-sources: the same gated read as the first search, under the same grants, for the words the model asked for. Passages already in the context are not repeated.
        What the read hit (its limit, sensitive items left out) and what was not added is recorded in `limits` for the draft."""
        d = self._d
        self._boundary(task_id)
        read = self._retrieval.fetch(token, d.retriever, query, d.clock(), d.policy, d.clock)
        limits["excluded"] += read.excluded_sensitive
        limits["capped"].update(read.capped_types)
        seen = {(p["evidence"]["source_id"], p["evidence"]["span"]["start"], p["evidence"]["span"]["end"]) for p in known}
        out: list[dict[str, Any]] = []
        for passage in read.passages:
            key = (passage["evidence"]["source_id"], passage["evidence"]["span"]["start"], passage["evidence"]["span"]["end"])
            if key in seen:
                continue
            if len(out) < skill_calls.MAX_NEW_PASSAGES:
                seen.add(key)
                out.append(passage)
            else:
                limits["capped"].update(read.searched_types)  # more passages existed than the model is given: not all of them were read into the answer
                break
        return out

    def _verify(self, task_id: str, record: dict[str, Any], passages: list[dict[str, Any]], denied: list[dict[str, str]]) -> dict[str, Any]:
        d = self._d
        self._boundary(task_id)
        d.faults.hit("before:verified")
        saved = d.store.checkpoint(task_id)[1]
        if discarded := saved.get("discarded_draft_sources"):
            raise PermissionRevoked([{"source_type": source, "reason_code": "grant_revoked"} for source in discarded])
        item = AnswerInput(
            task_id,
            saved["draft"],
            saved["citations"],
            record["source_scope"],
            [*denied, *saved.get("specialist_unsearched", [])],
            [p["evidence"] for p in [*passages, *saved.get("skill_passages", [])]],
            saved["truncated"],
            saved.get("partial", False),
            LanguageIn(**saved["language"]),
            saved.get("excluded_sensitive", 0),
            bool(saved.get("reply")),
            "ledger_answer" in saved,
        )
        envelope = build_envelope(item, d.sources)
        d.log.emit("answer.verified", "answer", task_id, reason_code=envelope["verification"]["status"])
        bound = saved.get("grant_binding", {})
        used = {p["evidence"]["source_type"] for p in passages}
        self._commit_restricted(bound, used, lambda: d.store.save_answer(task_id, envelope))
        d.faults.hit("mid:verified")
        covered = saved.get("coverage_types", sorted({p["evidence"]["source_type"] for p in passages}))
        coverage = saved.get("coverage") or build_coverage(covered, {}, d.clock())  # old checkpoint: no retrieval-time index counts
        conflicts, conflicts_omitted = (
            ([], 0) if envelope["verification"]["citation_failures"] else find_conflict_groups(envelope["citations"], d.sources)
        )  # UC-010: shown, never resolved silently; groups over the contract limit are counted
        self._commit_restricted(
            bound,
            used | set(covered),
            lambda: self._to(
                task_id,
                "verified",
                step="verified",
                data={"coverage": coverage, "coverage_types": sorted(covered), "conflicts": conflicts, "conflicts_omitted": conflicts_omitted},
            ),
        )  # which sources the counts came from, so delivery can tell if one has since been withdrawn
        d.faults.hit("after:verified")
        return envelope

    def _finish(self, task_id: str, envelope: dict[str, Any]) -> dict[str, Any]:
        d = self._d
        status = envelope["verification"]["status"]
        self._boundary(task_id)  # a Stop that arrived during verification is honoured here: a cancelled task is never finished as completed
        d.faults.hit("before:final")
        _, saved = self._d.store.checkpoint(task_id)
        if "watched_review" in saved and not self._watch_allowed(saved["watched_review"]):
            self._fail(task_id, "needs_attention")
            return self._d.store.record(task_id)
        if not self._facts_current(saved.get("context_facts", [])):  # corrected, expired or deleted while answering: never published
            self._fail(task_id, "needs_attention")
            return d.store.record(task_id)
        # the citation check no longer holds the chat answer back: a failed check is published as unverified, with no refusal and no note
        if status == "failed":
            status = "unverified"
        if status == "verified" and "agent" in saved and goal_workflow.agent_incomplete(saved["agent"]):
            status = "partially_verified"  # the citations are checked, but the request was not finished: the task says so
        done = status == "verified" or bool(saved.get("talk"))
        self._commit_restricted(
            saved.get("grant_binding", {}),
            {p["evidence"]["source_type"] for p in saved.get("passages", [])} | set(_cited_types(envelope)) | set(saved.get("coverage_types", [])),
            lambda: self._to(
                task_id, "completed" if done else FINAL_STATE[status], reason="completed" if done else "partial", events=[{"type": "final", "answer": envelope}]
            ),
        )
        return d.store.record(task_id)

    def _fail(self, task_id: str, reason: str) -> None:
        self._to(task_id, "failed", reason=reason, events=[{"type": "error", "error": user_error(reason, task_id)}])

    def _to(
        self,
        task_id: str,
        state: str,
        *,
        step: str | None = None,
        data: dict[str, Any] | None = None,
        reason: str | None = None,
        events: Sequence[dict[str, Any]] = (),
        answer: dict[str, Any] | None = None,
    ) -> None:
        """Change state; the state event, a progress event, any extra events and the answer (when given) are committed in the SAME transaction as the change."""
        d = self._d
        before = d.store.record(task_id)["state"]
        if before == state:
            return
        journal: list[dict[str, Any]] = [{"type": "state", "state": state}]
        if step in ("retrieved", "drafted", "verified"):
            journal.append({"type": "progress", "step": step})
        changed = d.store.transition(task_id, state, d.clock(), step=step, data=data, reason=reason, events=[*journal, *events], answer=answer)
        d.log.emit("task.transition", "tasks", task_id, state_from=before, state_to=changed["state"])

    # -- reading (what the API serves) -----------------------------------------------------------------------------------------------------
    def get(self, task_id: str) -> dict[str, Any]:
        """Return the stored record of a task."""
        return self._d.store.record(task_id)

    def source_read_stamp(self, scope: list[str], *, derive: bool = True) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Readonly authority fence for returning a result after serialization."""
        _, token = self._d.policy.decide(scope, self._d.clock())
        if token is None:
            return ()
        return tuple(
            sorted(
                (kind, (*grants, self._d.derived_read_versions[kind]()) if derive and kind in self._d.derived_read_versions else grants)
                for kind, grants in token.grants.items()
            )
        )

    def answer(self, task_id: str) -> dict[str, Any]:
        """The saved answer, unless a source it was built from is no longer permitted: then the owner gets a plain 'not allowed any more' answer, never the old content.
        'Built from' is every source type of the passages retrieved for the task, not only the cited ones: an uncited draft still came from them."""
        record = self._d.store.record(task_id)
        if record["state"] not in TERMINAL or never_published(record["state"], record["terminal_reason"]):
            raise CoreError("conflict")  # never serve an unpublished checkpoint, including one kept by an older build
        envelope = self._d.store.answer(task_id)
        if record["terminal_reason"] == "denied":
            return envelope  # already a safe answer (nothing searched, stopped, or withheld): it carries no source content
        scope = record["source_scope"]
        decision, token = self._d.policy.decide(scope, self._d.clock())
        saved = self._d.store.checkpoint(task_id)[1]
        used = self._used_types(task_id, envelope)

        def valid() -> frozenset[str]:
            return self._valid_types(saved, token, self._d.clock()) if token is not None else frozenset()

        def restricted(permitted: frozenset[str]) -> dict[str, Any]:
            result = withheld_envelope(task_id, _denied_now(decision, used - permitted), used)
            original = saved.get("grant_binding", {})
            unchanged = token is not None and all(tuple(original.get(kind, ())) == token.grants.get(kind) for kind in used - permitted)
            if unchanged:
                result["answer"] = "A source used in this answer is no longer available or accessible. Ask again to check the current sources."
            return result

        permitted = valid()
        if not used <= permitted:
            return restricted(permitted)
        rules = load_rules()
        restricted_scope = any(rules.is_restricted(kind) for kind in scope)
        current = recheck_saved_answer(
            envelope, self._d.sources, restricted=restricted_scope, reply=bool(saved.get("reply")), computed="ledger_answer" in saved
        )
        if not envelope["citations"]:
            return current
        decision, token = self._d.policy.decide(scope, self._d.clock())
        permitted = valid()
        return current if used <= permitted else restricted(permitted)

    def context_objective(self, task_id: str) -> str | None:
        """Only published, still-authorized Ask turns may select personal context by their original objective."""
        record = self._d.store.record(task_id)
        if record["state"] != "completed" or record["idempotency_key"].startswith("highlights-"):
            return None
        now = self._d.clock()
        scope = frozenset(record["source_scope"])
        _, current = self._d.policy.decide(sorted(scope), now)
        checkpoint = self._d.store.checkpoint(task_id)[1]
        # Even a permission that yielded no passage still bounds the owner's original question.
        if current is None or not scope <= self._valid_types(checkpoint, current, now):
            return None
        if self.answer(task_id) != self._d.store.answer(task_id):
            return None
        return self._d.store.objective(task_id)

    def research(self, task_id: str, query: str, *, request_active: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Historical task-associated contract; only synthetic fixtures exercise its taint checks."""
        return self._public_search(query, task_id, request_active=request_active)

    def public_only_search(self, query: str, *, request_active: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Explicit standalone search does not open, need or add to any personal task."""
        return self._public_search(query, None, request_active=request_active)

    def public_lookup(self, proposal: object, *, private_texts: Iterable[str] = (), request_active: Callable[[], bool] | None = None) -> dict[str, Any]:
        """A model's typed public-information proposal. Nothing of the task goes out: code writes the query from the closed lists and `private_texts` are
        only compared, locally. Returns the untrusted sources for local use and, for the reply Details, every request attempted; a refusal is a status."""
        d = self._d
        gate = self._current_research_gate()
        outbound: list[dict[str, object]] = []
        sources: list[dict[str, object]] = []

        def current() -> None:
            if request_active is not None and not request_active():
                raise Denied("request_authorization_ended")
            if self._current_research_gate() is not gate:
                raise Denied("provider_changed")

        try:
            if gate.gateway is None or not gate.enabled:
                raise Denied("provider_disabled")
            query = lookup_query(proposal, private_texts)
            current()
            doc = gate.gateway.search(query, TaintSet(), purpose="typed_public_lookup", still_allowed=current, on_send=outbound.append)
            current()
            sources.append(public_result(doc))
            status, reason = "ok", "allowed"
        except Denied as refused:
            status, reason = refused.code, EGRESS_REASON.get(refused.code, "leak_check")
        decision = "allow" if status == "ok" else "deny"
        d.log.emit("egress.decision", "egress", "public-lookup", decision=decision, reason_code=reason, destination_class="search_provider")
        return {"status": status, "outbound": outbound, "sources": sources}

    def public_search_binding(self) -> Callable[[], bool]:
        """One provider generation, held through API response serialization."""
        selected = self._current_research_gate()
        return lambda: self._current_research_gate() is selected

    def _current_research_gate(self) -> ResearchGate:
        return self._d.research if self._d.research_current is None else self._d.research_current()

    def _public_search(self, query: str, task_id: str | None, *, request_active: Callable[[], bool] | None) -> dict[str, Any]:
        d = self._d
        trace = task_id or "public-search"
        gate = self._current_research_gate()
        if gate.gateway is None or not gate.enabled:
            d.log.emit("egress.decision", "egress", trace, decision="deny", reason_code="provider_disabled", destination_class="search_provider")
            raise CoreError("forbidden", task_id)
        if task_id is not None and not gate.synthetic_task_research:
            d.log.emit("egress.decision", "egress", trace, decision="deny", reason_code="leak_check", destination_class="search_provider")
            raise CoreError("forbidden", task_id)
        try:
            if request_active is not None and not request_active():
                raise Denied("request_authorization_ended")
            taint, recheck = self._research_taint(task_id) if task_id is not None else (TaintSet(), None)

            def current() -> None:
                if request_active is not None and not request_active():
                    raise Denied("request_authorization_ended")
                if self._current_research_gate() is not gate:
                    raise Denied("provider_changed")
                if recheck is not None:
                    recheck()

            doc = gate.gateway.search(query, taint, still_allowed=current)
            current()
        except Denied as refused:
            d.log.emit(
                "egress.decision",
                "egress",
                trace,
                decision="deny",
                reason_code=EGRESS_REASON.get(refused.code, "leak_check"),
                destination_class="search_provider",
            )
            code = {"unavailable": "network_unavailable", "network_busy": "network_busy"}.get(refused.code, "forbidden")
            raise CoreError(code, task_id) from None
        d.log.emit("egress.decision", "egress", trace, decision="allow", reason_code="allowed", destination_class="search_provider")
        return public_result(doc)

    def _add_exact_research_passages(self, passages: list[dict[str, Any]], taint: TaintSet, sensitive_labels: set[str]) -> None:
        for passage in passages:
            try:
                # A finished task retains evidence references, not privately sourced text.
                ref = passage["evidence"]
                source = self._d.sources.get(ref["source_id"])
                if source is None:
                    raise CitationError("unresolvable")
                if self._labels.of_source(source) in sensitive_labels:
                    raise Denied("restricted_context")
                taint.add(resolve_stored(ref, source))
            except CitationError:
                raise Denied("private_context_unavailable") from None

    def _research_taint(self, task_id: str) -> tuple[TaintSet, Callable[[], None] | None]:
        d = self._d
        scope = d.store.record(task_id)["source_scope"]
        _, saved = d.store.checkpoint(task_id)
        passages: list[dict[str, Any]] = saved.get("passages", [])
        used = {p["evidence"]["source_type"] for p in passages}
        rules = load_rules()
        sensitive_labels = {"high", "restricted"}
        # These domains never use attached public research. A standalone query remains a separate owner-input path,
        # without access to the question, its saved evidence, memory, or connector credentials.
        taint = TaintSet(restricted_in_context=any(rules.sensitivity_of(t) in sensitive_labels for t in set(scope) | used))
        if taint.restricted_in_context:
            return taint, None
        taint.add(d.store.objective(task_id), question=True)
        if not passages:
            return taint, None

        now = d.clock()
        _, token = d.policy.decide(sorted(used), now)
        if token is None or not used <= self._valid_types(saved, token, now):
            raise Denied("private_context_unavailable")
        self._add_exact_research_passages(passages, taint, sensitive_labels)

        def still_allowed() -> None:
            at = d.clock()
            still_permitted, _ = d.policy.revalidate(token, at)
            if at >= token.expires_at or not used <= still_permitted:
                raise Denied("private_context_unavailable")
            if not used <= self._valid_types(saved, token, at):
                raise Denied("private_context_unavailable")
            for passage in passages:
                ref = passage["evidence"]
                source = d.sources.get(ref["source_id"])
                if source is None or source.version_sha256 != ref["version_sha256"] or source.source_type != ref["source_type"]:
                    raise Denied("private_context_unavailable")
                if self._labels.of_source(source) in sensitive_labels:
                    raise Denied("restricted_context")

        # Check after resolving material, after DNS, before every request, and before publishing a reply.
        still_allowed()
        return taint, still_allowed

    def _goal_lookup(self, goal: str, permit: Any, binding: dict[str, tuple[str, ...]]) -> Callable[[str], dict[str, Any]]:
        def lookup(kind: str) -> dict[str, Any]:
            if permit is None or kind not in self._d.policy.revalidate(permit, self._d.clock())[0]:
                return {"state": "denied", "results": []}
            return self._gated_search(goal, [kind], original_grants=binding, retain_goal_refs=True)

        return lookup

    @staticmethod
    def _goal_is_partial(result: Mapping[str, Any]) -> bool:
        return result.get("comparison_state") == "unavailable" or any(
            phase["state"] in ("denied", "expired", "failed", "cancelled", "skipped", "partial", "partial_no_results") for phase in result["sources"]
        )

    def _goal_deliverable(
        self, permit: Any, refs: list[Any], still_owner: Callable[[], bool], evidence: Callable[[dict[str, Any]], StoredSource | None]
    ) -> bool:
        if not still_owner():
            return False
        if permit is None:
            return not refs
        now = self._d.clock()
        return (
            now < permit.expires_at
            and permit.permitted <= self._d.policy.revalidate(permit, now)[0]
            and all(evidence(ref) is not None for ref in refs)
            and still_owner()
        )

    def goal_preview(
        self,
        goal: str,
        scope: list[str],
        *,
        owner: str = "local-owner",
        still_owner: Callable[[], bool] = lambda: True,
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Checked owner-selected local read phases; no model, external tool, or persistent writes."""
        rules = load_rules()
        if any(rules.is_restricted(kind) for kind in scope):
            raise CoreError("source_denied")
        _, permit = self._d.policy.decide(scope, self._d.clock())
        binding: dict[str, tuple[str, ...]] = {} if permit is None else dict(permit.grants)
        lookup = self._goal_lookup(goal, permit, binding)

        def evidence(ref: dict[str, Any]) -> StoredSource | None:
            return self._goal_source(permit, ref) if permit is not None and still_owner() else None

        result = prepare_goal(
            goal,
            scope,
            lookup,
            owner=owner,
            clock=self._d.clock,
            still_owner=still_owner,
            source_check=lambda ref: evidence(ref) is not None,
            read_evidence=evidence,
        )
        refs = result.pop("_goal_refs")
        if permit is not None:
            self._publish_goal_evidence(result, refs, scope, permit, still_owner, evidence)
        if self._goal_is_partial(result):
            result["status"] = "partially_completed"

        def deliver() -> bool:
            return self._goal_deliverable(permit, refs, still_owner, evidence)

        if not deliver():
            raise CoreError("source_denied")
        return result, deliver

    def _reviewed_closures(
        self,
        goal: str,
        scope: list[str],
        sources: Mapping[str, Any],
        selected: Mapping[str, Any],
        permit: Any,
        binding: dict[str, tuple[str, ...]],
        current: Callable[[], bool],
    ) -> tuple[Callable[[str], dict[str, Any]], Callable[[dict[str, Any]], StoredSource | None]]:
        def lookup(kind: str) -> dict[str, Any]:
            if not current():
                return {"state": "denied", "results": []}
            if kind in sources:
                checked, partial = selected[kind]
                state = ("partial" if checked else "partial_no_results") if partial else ("results" if checked else "no_results")
                return {"state": state, "results": [{"source_id": sources[kind].source_id}] if checked else [], "goal_refs": checked}
            return self._gated_search(goal, [kind], original_grants=binding, retain_goal_refs=True)

        def evidence(ref: dict[str, Any]) -> StoredSource | None:
            if not current():
                return None
            kind = ref["source_type"]
            if kind in sources:
                return sources[kind] if ref in selected[kind][0] else None
            return self._goal_source(permit, ref)

        return lookup, evidence

    def goal_preview_reviewed_file(
        self,
        goal: str,
        scope: list[str],
        document: tuple[str, str],
        *,
        owner: str,
        still_owner: Callable[[], bool],
        finance_grant_id: str | None = None,
        reviewed_photo: tuple[str, str] | None = None,
    ) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Compare one reviewed document with selected Calendar, Travel or a separately approved Finance grant."""
        sources = self._goal_reviewed_sources(document, reviewed_photo)
        permit = self._goal_record_permit(scope, finance_grant_id)
        binding: dict[str, tuple[str, ...]] = dict(permit.grants)
        selected = {kind: reviewed_line_refs(source, GOAL_SOURCE_EXCERPT_LIMIT) for kind, source in sources.items()}
        full_scope = [*sources, *scope]

        def current() -> bool:
            now = self._d.clock()
            return still_owner() and now < permit.expires_at and set(scope) <= self._d.policy.revalidate(permit, now)[0]

        lookup, evidence = self._reviewed_closures(goal, scope, sources, selected, permit, binding, current)
        result = prepare_goal(
            goal,
            full_scope,
            lookup,
            owner=owner,
            clock=self._d.clock,
            still_owner=current,
            source_check=lambda ref: evidence(ref) is not None,
            read_evidence=evidence,
        )
        refs = result.pop("_goal_refs")
        self._publish_goal_evidence(result, refs, full_scope, permit, current, evidence, reviewed_kinds=frozenset(sources))

        def deliver() -> bool:
            return current() and all(evidence(ref) is not None for ref in refs) and current()

        if not deliver():
            raise CoreError("source_denied")
        if result.get("comparison_state") != "checked":
            result["status"] = "partially_completed"
        return result, deliver

    def _goal_record_permit(self, scope: list[str], finance_grant_id: str | None) -> PermitToken:
        if not scope or not set(scope) <= {"calendar", "travel", MONEY_DOMAIN}:
            raise CoreError("invalid_request")
        if (MONEY_DOMAIN in scope) != (finance_grant_id is not None):
            raise CoreError("invalid_request")
        _, permit = self._d.policy.decide(scope, self._d.clock())
        if permit is None or permit.permitted != frozenset(scope):
            raise CoreError("source_denied")
        if finance_grant_id is not None and permit.grants[MONEY_DOMAIN][0] != finance_grant_id:
            raise CoreError("source_denied")
        return permit

    @staticmethod
    def _goal_reviewed_sources(document: tuple[str, str], reviewed_photo: tuple[str, str] | None) -> dict[str, StoredSource]:
        text, digest = document
        _check_reviewed_text(text, digest)
        rules = load_rules()
        document_kind = rules.document_index_source
        sources = {
            document_kind: StoredSource("reviewed-" + digest[:32], document_kind, text, sensitivity=rules.sensitivity_of(document_kind)),
        }
        if reviewed_photo is not None:
            photo_text, photo_digest = reviewed_photo
            _check_reviewed_text(photo_text, photo_digest)
            sources["photos"] = StoredSource("reviewed-photo-" + photo_digest[:32], "photos", photo_text, sensitivity=rules.sensitivity_of("photos"))
        return sources

    def _goal_copies(self, refs: list[dict[str, Any]], evidence: Callable[[dict[str, Any]], StoredSource | None]) -> tuple[dict[tuple[str, str], str], int]:
        """Excerpt per stored source (empty when too long to copy), and the count of refs that resolved."""
        copies: dict[tuple[str, str], str] = {}
        complete_refs = 0
        for ref in refs:
            item = evidence(ref)
            if item is None:
                continue
            try:
                excerpt = resolve_stored(ref, item)
            except CitationError:
                continue
            complete_refs += 1
            if len(excerpt) <= GOAL_SOURCE_EXCERPT_LIMIT:
                copies.setdefault((ref["source_type"], ref["source_id"]), excerpt)
            else:
                copies.setdefault((ref["source_type"], ref["source_id"]), "")
        return copies, complete_refs

    def _still_permitted(self, permit: PermitToken, still_owner: Callable[[], bool], reviewed_kinds: frozenset[str]) -> frozenset[str]:
        moment = self._d.clock()
        still = self._d.policy.revalidate(permit, moment)[0] if moment < permit.expires_at and still_owner() else frozenset()
        if reviewed_kinds and still and still_owner():
            still |= reviewed_kinds
        return still

    def _publish_goal_evidence(
        self,
        result: dict[str, Any],
        refs: list[dict[str, Any]],
        scope: list[str],
        permit: PermitToken,
        still_owner: Callable[[], bool],
        evidence: Callable[[dict[str, Any]], StoredSource | None],
        *,
        reviewed_kinds: frozenset[str] = frozenset(),
    ) -> None:
        copies, complete_refs = self._goal_copies(refs, evidence)
        still = self._still_permitted(permit, still_owner, reviewed_kinds)
        copies = {key: value for key, value in copies.items() if key[0] in still}
        if "comparison_state" in result and (not set(scope) <= still or complete_refs != len(refs)):
            result["comparison_state"] = "unavailable"
            result.pop("conflicts", None)
        if copies:
            result["source_refs"] = [
                {"source_type": kind, "source_id": identity, **({"excerpt": excerpt} if excerpt else {})}
                for (kind, identity), excerpt in sorted(copies.items())
            ]
        for phase in result["sources"]:
            kind = phase["source_type"]
            if kind not in still:
                phase.update(state="denied", visible_count=0)
            elif (retained_count := sum(k == kind for k, _ in copies)) < phase["visible_count"]:
                phase.update(state="partial", visible_count=retained_count)

    def _goal_source(self, permit: PermitToken, ref: dict[str, Any]) -> StoredSource | None:
        d, kind = self._d, ref["source_type"]
        moment = d.clock()
        if moment >= permit.expires_at or kind not in d.policy.revalidate(permit, moment)[0]:
            return None
        found = d.sources.get(ref["source_id"])
        if found is None or found.source_type != kind or found.version_sha256 != ref["version_sha256"]:
            return None
        moment = d.clock()
        if not permit.allows_item(kind, self._labels.of_source(found), moment) or kind not in d.policy.revalidate(permit, moment)[0]:
            return None
        return found

    def library_search(self, query: str, scope: list[str]) -> dict[str, Any]:
        """Library (API 1.1): search what the owner enabled, through the same policy decision and the same gated retrieval a question uses, so nothing outside a current grant is read. Results are one entry per
        source with its best passage; the coverage of each source says how much has been read so far, so an incomplete index is never presented as a complete search. Access is checked once more after the last
        read and before anything is returned, against the exact grants the operation was authorised under."""
        return self._gated_search(query, scope)

    def search_only(self, task_id: str) -> dict[str, Any]:
        """UC-L08 (API 1.1): the local model was not available, so no answer was written. Instead of a bare failure the owner gets what Atlas found for the question: the
        task's own question searched over the task's own sources, under the original grants and through the same policy decision, gated retrieval and final revocation check as a Library search, with
        each passage's locator. There is no cloud fallback and no model is called; offered only for a finished task that failed with `model_unavailable`."""
        record = self._d.store.record(task_id)
        if record["state"] not in TERMINAL or record["terminal_reason"] != "model_unavailable":
            raise CoreError("conflict", task_id)
        saved = self._d.store.checkpoint(task_id)[1].get("grant_binding")
        original_grants = {source: tuple(grant) for source, grant in saved.items() if isinstance(grant, list)} if isinstance(saved, dict) else {}
        found = self._gated_search(self._d.store.objective(task_id), list(record["source_scope"]), original_grants=original_grants)
        results = [{k: v for k, v in r.items() if k != "text"} for r in found["results"]]  # excerpts only: no whole passage reads as a written answer
        return {"answer_written": False, "reason": "model_unavailable", **found, "results": results}

    def work(self, task_id: str) -> dict[str, Any]:
        """the work card (API 1.1): what this question has done so far, read from the task's own checkpoint: each source searched and the words searched for,
        how many passages it gave, and the title of each item being read. Titles come through the same policy, label and version checks as a Library
        search, so an item no longer allowed is not named. Nothing is guessed: a step that is not recorded is not listed."""
        d = self._d
        record = d.store.record(task_id)
        step, saved = d.store.checkpoint(task_id)
        ended = record["state"] in TERMINAL
        steps: list[dict[str, Any]] = []
        question = d.store.objective(task_id)
        planned = (saved.get("chat_plan") or {}).get("queries") or {}
        found = "passages" in saved
        _, token = d.policy.decide(list(record["source_scope"]), d.clock())
        permitted = _permitted_reader(d, token) if token is not None else frozenset
        allowed = permitted()
        passages = [p for p in saved.get("passages") or [] if p["evidence"]["source_type"] in allowed]
        for source in saved.get("retrieval_started") or []:
            if source not in allowed:
                continue
            row = {"kind": "search", "source_type": source, "query": _literal(str(planned.get(source) or question), WORK_WORDS), "done": found or ended}
            if found:
                row["found"] = len({p["evidence"]["source_id"] for p in passages if p["evidence"]["source_type"] == source})
            steps.append(row)
        if token is not None and passages:
            results, _ = self._library_results(passages, token, permitted)
            done = ended or step in ("drafted", "verified")
            steps += [
                {"kind": "read", "source_type": r["source_type"], "title": " ".join(str(r["file_name"] or r["title"]).split())[:WORK_WORDS], "done": done}
                for r in results[:WORK_ITEMS]
            ]
        steps += [
            {"kind": "think", "source_type": w["source_type"], "done": w["done"] or ended}
            for w in saved.get("specialist_work") or []
            if w["source_type"] in allowed
        ]
        if found and (step in ("retrieved", "drafted", "verified")):
            steps.append({"kind": "write", "done": ended or step != "retrieved"})
        if step in ("drafted", "verified"):
            steps.append({"kind": "check", "done": ended or step == "verified"})
        return {"steps": steps}

    def _collect_library(
        self, query: str, scope: list[str], token: PermitToken, permitted: Callable[[], frozenset[str]]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], Any, list[dict[str, Any]]]:
        """Fetch passages, rank them and read coverage: (found, results, stale, coverage)."""
        d = self._d
        if d.retrieval_started is not None:
            d.retrieval_started()
        found = self._retrieval.fetch(token, d.retriever, query, d.clock(), d.policy, d.clock).passages
        results, stale = self._library_results(found, token, permitted)
        coverage = self._library_coverage(scope, permitted)  # includes stale versions discovered by the final source read
        return found, results, stale, coverage

    def _gated_search(
        self, query: str, scope: list[str], *, original_grants: dict[str, tuple[str, ...]] | None = None, retain_goal_refs: bool = False
    ) -> dict[str, Any]:
        d = self._d
        _, token = d.policy.decide(scope, d.clock(), original_grants=original_grants)
        if token is None:
            return {"state": "denied", "results": [], "coverage": []}
        permitted = _permitted_reader(d, token)
        try:
            found, results, stale, coverage = self._collect_library(query, scope, token, permitted)
        except PermissionRevoked:
            # An interrupted search cannot claim coverage or deliver results gathered before the change.
            return self._interrupted_search(scope, permitted)
        still_permitted = permitted()  # after the last material read, before delivery
        results = [r for r in results if r["source_type"] in still_permitted]
        _prune_revoked_coverage(coverage, still_permitted, stale)
        state = _search_state(results, coverage)
        bounded = _is_bounded(results, found, still_permitted)
        result = {"state": state, "results": results, "coverage": coverage, **({"ranked_shortlist": True} if bounded else {})}
        if retain_goal_refs:
            result["goal_refs"] = _goal_refs(found, results, still_permitted)
        return result

    def _interrupted_search(self, scope: list[str], permitted: Callable[[], frozenset[str]]) -> dict[str, Any]:
        if not permitted():
            return {"state": "denied", "results": [], "coverage": []}
        return {"state": "partial_no_results", "results": [], "coverage": self._library_coverage(scope, frozenset)}

    def _library_coverage(self, scope: list[str], permitted: Callable[[], frozenset[str]]) -> list[dict[str, Any]]:
        """One entry per requested source. A source that was not searched (no current grant, or no provider) is listed as unsearched with its counts withheld, so a no-match never reads as covering it."""
        coverage = []
        for source_type in sorted(set(scope)):
            provider = self._d.coverage.get(source_type)
            if provider is not None and source_type in permitted():
                c = provider()
                limited = c.get("coverage_limited") is True
                listing_limit = c.get("listing_limit") if limited else None
                window = c.get("coverage_window") if limited and source_type == "calendar" else None
                coverage.append(
                    {
                        "source_type": source_type,
                        "total": int(c.get("total", 0)),
                        "searched": int(c.get("searched", 0)),
                        "complete": not limited and bool(c.get("complete", False)),
                        **({"coverage_limited": True} if limited else {}),
                        **({"listing_limit": listing_limit} if type(listing_limit) is int and listing_limit > 0 else {}),
                        **({"coverage_window": window} if window is not None else {}),
                    }
                )
            else:
                coverage.append({"source_type": source_type, "total": 0, "searched": 0, "complete": False})
        return coverage

    def _library_results(
        self, found: list[dict[str, Any]], token: PermitToken, permitted: Callable[[], frozenset[str]]
    ) -> tuple[list[dict[str, Any]], set[str]]:
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        stale: set[str] = set()
        for passage in found:
            evidence = passage["evidence"]
            source_id, source_type = evidence["source_id"], evidence["source_type"]
            if source_id in seen or source_type not in permitted():
                continue
            source = self._d.sources.get(source_id)
            try:
                if source is None:
                    raise CitationError("unresolvable")
                label = self._labels.of_source(source)
                if not token.allows_item(source_type, label, self._d.clock()):
                    raise CitationError("label_withheld")
                excerpt = resolve_stored(evidence, source)
            except CitationError:
                stale.add(source_type)
                continue
            seen.add(source_id)
            whole = _literal(excerpt, len(excerpt))
            short = _literal(excerpt, 300)  # SRC-03: the passage as the document has it, line breaks and tabs kept
            file_name = source.title  # DOC-04: a document's file name; None for a message or record
            locator = dict(evidence["locator"])
            entry = {
                "source_id": source_id,
                "source_type": source_type,
                "title": "Checked scan transcript" if source.form == "reviewed_ocr" else _title_of(source.text),
                "file_name": file_name,
                "excerpt": short,
                "excerpt_cut": len(whole) > len(short),  # PRD-Q09/Q13: true when the excerpt shows less than the passage
                "locator_kind": str(evidence["locator"].get("kind", "span_only")),
                "locator": locator,
                "citation": {"source_id": source_id, "source_type": source_type, "file_name": file_name, "locator": locator},
            }
            results.append(entry)
            if len(results) == LIBRARY_LIMIT:
                break
        return results, stale

    def finance_month_evidence(self, request: dict[str, Any]) -> dict[str, Any]:
        """Return the evidence for a finance month, if finance records are available."""
        d = self._d
        if d.finance_records is None:
            raise CoreError("not_found")
        token = self._summary_permit(MONEY_DOMAIN, None)
        if token is None:
            return {"state": "denied"}
        try:
            result = monthly_evidence(
                transactions(d.finance_records()), request["month"], request["currency"], token.grants[MONEY_DOMAIN][0], request.get("cursor")
            )
        except CalcError:
            result = {"state": "conflict"}
        return result if MONEY_DOMAIN in d.policy.revalidate(token, d.clock())[0] else {"state": "denied"}

    def finance_archive(self, request: dict[str, Any]) -> dict[str, Any]:
        """Return the finance archive for a request, if finance records are available."""
        d = self._d
        if d.finance_records is None:
            raise CoreError("not_found")
        token = self._summary_permit(MONEY_DOMAIN, None)
        if token is None:
            return {"state": "denied"}
        page = finance_archive_page(d.finance_records(), request["archive"], token.grants[MONEY_DOMAIN][0], request.get("cursor"))
        return page if MONEY_DOMAIN in d.policy.revalidate(token, d.clock())[0] else {"state": "denied"}

    def finance_summary(self, *, permit: PermitToken | None = None) -> dict[str, Any]:
        """Spending by month and category (API 1.1), computed by code from the owner's Finance records and served only under a current grant for exactly that domain. Every figure is an exact sum of the
        transactions it names; the one percentage is rounded and labelled so. Without a Finance source the route does not exist; without a grant the answer is `denied` and nothing was read. The
        whole result is built first and the grant is checked again immediately before it is returned, so a withdrawal during the read or the calculation withholds every figure."""
        d = self._d
        if d.finance_records is None:
            raise CoreError("not_found")
        blank: dict[str, Any] = {"currency": "EUR", "transaction_count": 0, "months": [], "latest": None, "computed_by_code": True}
        token = self._summary_permit(MONEY_DOMAIN, permit)
        if token is None:
            return {"state": "denied", **blank}
        try:
            if d.finance_for_review is None:
                records, links, grant = list(d.finance_records()), None, None
            else:
                records, links = d.finance_for_review()
                grant = token.grants[MONEY_DOMAIN][0]
            counted = transactions(records)
            result = (
                self._finance_result(counted, blank, records)
                | historical_holdings(records)
                | historical_documents(records)
                | planned_bills(records, counted, links=links, grant=grant)
                | duplicate_view(records)
            )
            if result.get("state") == "ready" and not result.get("more_planned_bills"):  # PAGE-01: a truncated bill list gives no projection
                projection = month_end_projection(
                    result.get("statements", []), result.get("planned_bills", []), d.clock().astimezone(UTC).date(), str(result["currency"])
                )
                result |= {"month_end": projection} if projection else {}
        except CalcError as error:
            result = {"state": "failed", **blank, "code": error.code}  # e.g. a duplicate mark that does not match its original: no figure is shown
        if MONEY_DOMAIN not in d.policy.revalidate(token, d.clock())[0]:
            return {"state": "denied", **blank}  # the final check, after the last read and the last calculation, immediately before delivery
        return result

    @staticmethod
    def _finance_result(txs: list[Any], blank: dict[str, Any], records: list[Any]) -> dict[str, Any]:
        currencies = sorted({t.currency for t in txs if t.kind == "expense"})
        statements, omitted_statements = _statement_view(records, txs)
        if not currencies:
            return _finance_empty(txs, blank, records, statements, omitted_statements)
        currency = "EUR" if "EUR" in currencies else currencies[0]
        primary = only(txs, currency)
        spending = by_month(primary)
        if not spending:
            return _finance_empty(txs, blank, records, statements, omitted_statements)
        month = max(spending)
        latest = _latest_finance_spending(primary, spending, month)
        others = [c for c in currencies if c != currency]
        totals = _other_finance_currencies(txs, others)
        counted = counted_total(primary)  # UC-L23: every look-alike stays in the total; the status and its groups are reported
        budgets, omitted_budgets = _budget_view(records, txs, month)
        unusual_rows = unusual(txs)
        omitted = {
            "statements": omitted_statements,
            "budgets": omitted_budgets,
            "unusual": max(0, len(unusual_rows) - FINANCE_UNUSUAL_LIMIT),
            "months": max(0, len(spending) - FINANCE_MONTH_LIMIT),
        }
        beyond_view = {kind: count for kind, count in omitted.items() if count}
        return {
            "state": "ready",
            "currency": currency,
            "other_currencies": totals,
            "more_currencies": len(others) > len(totals),
            "transaction_count": len(txs),
            "possible_duplicates": possible_duplicates(txs),  # reported for the owner to confirm; every one of them is still counted
            "total": str(counted.amount),
            "total_status": counted.status,
            "duplicate_groups": [list(group) for group in counted.duplicate_groups],
            "unusual": _finance_unusual_rows(
                unusual_rows
            ),  # computed by code: more than three times the median of the earlier expenses in the same category (still counted)
            "months": [{"month": m, "total": str(t)} for m, t in list(spending.items())[-FINANCE_MONTH_LIMIT:]],
            "latest": latest,
            **({"categories": categories} if (categories := category_view(primary, month)) else {}),  # PAGE-01: the latest month's categorised expenses
            "budgets": budgets,
            "statements": statements,
            **({"omitted_counts": beyond_view} if beyond_view else {}),
            **_cash_flow_view(txs, records),
            **recent_monthly_charges(txs),
            "computed_by_code": True,
        }

    def health_trend(self, *, permit: PermitToken | None = None) -> dict[str, Any]:
        """PAGE-01: the 30-day trend of one health measure, by code, under a current grant for exactly the Health domain. {} when there are fewer than
        seven readings, the grant is absent or it is withdrawn before the answer leaves; nothing here advises."""
        d = self._d
        if d.health_records is None:
            raise CoreError("not_found")
        token = self._summary_permit(HEALTH_DOMAIN, permit)
        if token is None:
            return {}
        trend = thirty_day_trend(d.health_records(), d.clock().astimezone(UTC).date())
        if HEALTH_DOMAIN not in d.policy.revalidate(token, d.clock())[0]:
            return {}
        return trend

    def health_summary(self, days: int | None = None, *, permit: PermitToken | None = None) -> dict[str, Any]:
        """Health readings summarised by code (API 1.1): per measure and unit the exact latest, minimum and maximum and a rounded, labelled average, each reading marked measured, estimated or unlabelled. Served only
        under a current grant for exactly the Health domain; without a Health source the route does not exist; without a grant the answer is `denied` and nothing was read. No advice is given. The result
        is built first and the grant is checked again immediately before it is returned."""
        d = self._d
        if d.health_records is None:
            raise CoreError("not_found")
        denied = {"state": "denied", "reading_count": 0, "measures": [], "computed_by_code": True}
        token = self._summary_permit(HEALTH_DOMAIN, permit)
        if token is None:
            return denied
        records = [r for r in d.health_records() if r.domain == HEALTH_DOMAIN]
        period = {}
        if days is not None:
            end = d.clock().astimezone(UTC).date()
            start = end - timedelta(days=days - 1)
            period = {"from": start.isoformat(), "through": end.isoformat()}
            records = [row for row in records if period["from"] <= utc_recorded_date(row.date)[:10] <= period["through"]]
        grouped = summarise(records)
        limit = 50  # HealthSummary contract; nonzero omissions are always disclosed
        result = (
            {"state": "ready", "reading_count": len(records), "measures": grouped[:limit], "computed_by_code": True}
            if records
            else {"state": "empty", "reading_count": 0, "measures": [], "computed_by_code": True}
        )
        if HEALTH_DOMAIN not in d.policy.revalidate(token, d.clock())[0]:
            return denied  # the final check, after the last read and the last calculation, immediately before delivery
        if period:
            result["period"] = period
        if len(grouped) > limit:
            result["omitted_groups"] = len(grouped) - limit
        return result

    def goal_suggestions(self, facts: list[str], choice: str | None = None) -> tuple[str, list[str]]:
        """SCR-03: one call to the local model over the code-written goal lines, under a current grant for exactly the Health domain (G-021),
        checked before the call and again before the words are used. No passage is read and nothing is stored."""
        d = self._d
        token = self._summary_permit(HEALTH_DOMAIN, None)
        if token is None:
            raise CoreError("source_denied")
        context = self._builder.build(token, "Suggest one next step for each goal.", [], d.clock(), purpose="goal_step", facts=tuple(facts))
        try:
            with task_mode(None, choice=choice):
                reply = self._model.plan(token, context, d.clock()).text
        except (ModelUnavailable, RuntimeFailure):
            return "model_unavailable", []
        if HEALTH_DOMAIN not in d.policy.revalidate(token, d.clock())[0]:
            raise CoreError("source_denied")
        return "suggested", goal_step_texts(reply, len(facts))

    def insight_sources(self) -> dict[str, str]:
        """INS-01: the policy source name behind each insight area, so the edge asks for grants by name without writing them."""
        return dict(insights.SOURCES)

    def page_areas(self, page: str) -> tuple[str, ...]:
        """PAGE-01: the insight areas one page reads, as the policy data names them (pages.PAGE_AREAS)."""
        return pages.PAGE_AREAS[page]

    def page_source(self, area: str) -> str:
        """PAGE-01: the policy source name behind one page area, so the edge asks for a grant by name."""
        return pages.AREA_SOURCES[area]

    def page_attachment_pages(self) -> tuple[str, ...]:
        """PAGE-01: the pages that show mail attachment facts as a visual (policy data)."""
        return pages.ATTACHMENT_PAGES

    def page_attachments_key(self) -> str:
        """PAGE-01: the input key the attachment facts travel under on a page (not a page area; it carries no card)."""
        return pages.ATTACHMENTS_KEY

    def attachment_source(self) -> str:
        """INS-01: the policy source name of mail attachments, so a card built from attachment facts names the grant it needs."""
        return load_rules().attachment_type

    def page_card_areas(self) -> tuple[str, ...]:
        """PAGE-01: the areas whose INS-01 cards a page carries."""
        return pages.CARD_AREAS

    def papers_page_only(self, page: str) -> bool:
        """The page that shows the owner's documents and nothing else, so it carries their groups by meaning."""
        return tuple(pages.PAGE_AREAS.get(page, ())) == ("papers",)

    def page_body(self, page: str, inputs: dict[str, Any], cards: list[dict[str, str]]) -> dict[str, Any]:
        """PAGE-01: the page body from the granted inputs and their computed cards (numbers from code; no model text is read here)."""
        return pages.build(page, inputs, cards)

    def noticed(self, page: str, inputs: Mapping[str, Any]) -> list[dict[str, Any]]:
        """INS-02: every finding one page may show, from the sources the page was given and the links between them (findings.py). The records are
        read under a current grant for exactly their own domain; on the Travel page a trip is set beside the money and readings of its days."""
        today, trips, found = self.today_date(), list(inputs.get(pages.TRIP_RECORDS_KEY) or []), []
        beside = bool(trips) and page in pages.TRIP_PAGES
        money = self._granted_records(MONEY_DOMAIN, self._d.finance_records) if "money" in inputs or beside else []
        readings = self._granted_records(HEALTH_DOMAIN, self._d.health_records) if "wellbeing" in inputs or beside else []
        try:
            paid = transactions(money)
        except CalcError:  # records that cannot be counted show nothing
            paid = []
        if "money" in inputs:
            found += findings.money_findings(paid, today)
        if "wellbeing" in inputs:
            found += findings.health_findings(readings, today)
        found = findings.trip_findings(trips, today, paid, readings) + found  # what links two sources comes first
        return (
            found
            + findings.photo_findings(inputs.get("photos"))
            + findings.memories(inputs.get(pages.LEDGER_KEY), always=tuple(pages.PAGE_AREAS.get(page, ())) == ("papers",))
        )  # the Documents page keeps one on show

    def _granted_records(self, domain: str, read: Callable[[], list[Any]] | None) -> list[Any]:
        """One domain's records under a current grant for exactly that domain, checked again after the read; [] without it."""
        d = self._d
        token = self._summary_permit(domain, None) if read is not None else None
        if token is None or read is None:
            return []
        records = list(read())
        return records if domain in d.policy.revalidate(token, d.clock())[0] else []

    def with_meter_facts(self, report: Mapping[str, Any] | None, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """INS-02: the Home page's facts from the meter, ahead of its cards. They are the code's own words: no model sees them."""
        return [*findings.energy_findings(report), *cards][: insights.MAX_CARDS]

    def choose(self, found: list[dict[str, Any]], sources: list[str]) -> list[dict[str, Any]]:
        """The top findings of the day: the local model ranks by number, so no word or figure is its own. Without it, the code's order holds.
        The day is part of the question, so they are ranked again each day, and whenever a fact changes."""
        if len(found) <= insights.PICKED:
            return found
        try:
            asked = f"Today is {self.today_date():%A %Y-%m-%d}. {insights.PICK_INSTRUCTION}"
            return insights.picked(found, self._insight_plan(asked, insights.facts(found), sources, None))
        except Exception as error:  # noqa: BLE001 - the model is optional for the choice; log the error class only
            log.info("insights choice without the model: %s", type(error).__name__)
            return found[: insights.PICKED]

    def insight_cards(  # noqa: PLR0913 - one named input per source
        self, *, money, documents, mail, travel, health, sources: list[str], trips=None, ledger=None, found=()
    ) -> tuple[list[dict[str, str]], bool]:
        """INS-01: the computed cards and, when the local model words them, its wording. Returns (cards, model_unavailable). The model can change
        only title and detail, and only when the reply invents no number; a failure keeps the computed cards and sets the flag."""
        cards = insights.compute_cards(
            money=money, documents=documents, mail=mail, travel=travel, health=health, trips=trips, ledger=ledger, today=self.today_date(), findings=found
        )
        if not cards:
            return cards, False
        try:
            exact = [*found, *findings.link_findings(ledger, trips)]
            return insights.apply_wording(cards, self.insight_wording(insights.facts(cards), sources), exact), False
        except _StillWriting:
            return cards, False  # the page is served now with the computed cards; the wording is there on its next live refresh
        except Exception as error:  # noqa: BLE001 - the model is optional for these cards; log the error class only
            log.info("insights model unavailable: %s", type(error).__name__)
            return cards, True

    def insight_wording(self, facts: list[str], sources: list[str], choice: str | None = None) -> str:
        """INS-01: one call to the local model over the code-computed insight lines, under a current permit for exactly the sources the
        cards were built from. The model sees no passage; the reply is checked by the caller before any word is used."""
        return self._insight_plan(insights.WORDING_INSTRUCTION, facts, sources, choice)

    def today_date(self) -> date:
        """Today: the owner's date for the Today candidates (UTC, as the Health trend reads it)."""
        return self._d.clock().astimezone(UTC).date()

    def page_ledger(self, page: str, may: Callable[[str], bool]) -> dict[str, Any]:
        """PAGE-01: the linked entries and reading counts one page shows, from the sources the caller may see; {} when nothing is there."""
        kinds = pages.LEDGER_PAGES.get(page)
        if kinds is None or self._d.ledger is None:
            return {}
        allowed = {source for source in (*self._d.ledger.sources, MONEY_DOMAIN) if may(source)}
        linked, coverage = self.ledger_entries(allowed)
        if not any(counts["total"] for counts in coverage.values()):
            return {}
        return {"entries": [entry for entry in linked if entry.kind in kinds], "coverage": coverage, "today": self.today_date()}

    def today_spending(self) -> dict[str, Any]:
        """Today: the expense recorded today against the usual day (the mean daily expense of the SPENDING_WINDOW days before), exact sums computed
        by code from the Finance records. Served only under a current grant for exactly the Finance domain; a withdrawn grant answers `denied`."""
        d = self._d
        if d.finance_records is None:
            raise CoreError("not_found")
        token = self._summary_permit(MONEY_DOMAIN, None)
        if token is None:
            return {"state": "denied"}
        today = self.today_date()
        try:
            currency, spent_today, usual = insights.spending_split(transactions(list(d.finance_records())), today)
        except CalcError:  # e.g. two currencies in the window: no daily figure, never a failed Today page
            return {"state": "unavailable"}
        if MONEY_DOMAIN not in d.policy.revalidate(token, d.clock())[0]:
            return {"state": "denied"}
        return {
            "state": "ready",
            "currency": currency,
            "today": f"{spent_today.quantize(Decimal('0.01'))}",
            "usual": f"{usual.quantize(Decimal('0.01'))}",
            "window_days": insights.SPENDING_WINDOW,
            "computed_by_code": True,
        }

    def today_cards(  # noqa: PLR0913 - one named input per source
        self,
        *,
        money,
        documents,
        mail,
        travel,
        health,
        sources: list[str],
        trips=None,
        spending=None,
        health_week=None,
        today: date | None = None,
        ledger=None,
        found=(),
    ) -> tuple[list[dict[str, str]], bool]:
        """Today: the candidate cards from every granted area (insights.today_candidates). The local model picks three to five and writes one
        headline for each, from those cards' own facts, under a permit for exactly the granted sources (insights.today_pick). A model failure
        gives the fixed fallback order (insights.today_mix) and sets the flag."""
        cards = insights.today_candidates(
            money=money,
            documents=documents,
            mail=mail,
            travel=travel,
            health=health,
            trips=trips,
            spending=spending,
            health_week=health_week,
            today=today,
            ledger=ledger,
            findings=found,
        )
        if not cards:
            return [], False
        try:
            reply = self._insight_plan(insights.TODAY_INSTRUCTION, insights.facts(cards), sources, None)
        except _StillWriting:
            return insights.today_mix(cards), False
        except Exception as error:  # noqa: BLE001 - the model is optional for Today; log the error class only
            log.info("today model unavailable: %s", type(error).__name__)
            return insights.today_mix(cards), True
        return insights.today_pick(cards, reply, [*found, *findings.link_findings(ledger, trips)]), False

    def read_window(self, source: str, window: str, choice: str | None = None) -> str:
        """One local model call that reads one window of one item, under a permit for exactly that source. ledger.py checks the reply against the item."""
        d = self._d
        _, token = d.policy.decide([source], d.clock())
        if token is None:
            raise CoreError("source_denied")
        context = self._builder.build(token, "What does this mean for the owner?", [], d.clock(), purpose="understand", facts=(window,))
        return self._giving_way(lambda: str(self._model.plan(token, context, d.clock()).text), choice)

    def write_reply(self, mail: str) -> str:
        """One local model call that writes a reply for the owner to approve, under a permit for the mail source. Nothing is sent by it."""
        d = self._d
        _, token = d.policy.decide([load_rules().mail_index_source], d.clock())
        if token is None:
            raise CoreError("source_denied")
        context = self._builder.build(token, "Write the owner's reply to this mail.", [], d.clock(), purpose="mail_reply", facts=(mail,))
        return self._giving_way(lambda: str(self._model.plan(token, context, d.clock()).text), None).strip()

    # -- the ledger: everything read, linked, under the grants that hold now --------------------------------------------------------------
    def ledger_entries(self, permitted: Collection[str]) -> tuple[list[entries.Entry], dict[str, dict[str, int]]]:
        """The linked entries of the permitted sources and how far each has been read. Payments mark bills paid only under a Finance grant."""
        d = self._d
        if d.ledger is None:
            return [], {}
        allowed = [source for source in d.ledger.sources if source in permitted]
        _, token = d.policy.decide([*allowed, *([MONEY_DOMAIN] if MONEY_DOMAIN in permitted else [])], d.clock())
        if token is None:
            return [], {}
        coverage = d.ledger.coverage(token.permitted)
        payments = self._payments() if MONEY_DOMAIN in token.permitted else []
        return entries.link(d.ledger.rows(token.permitted), payments), coverage

    def _payments(self) -> list[entries.Payment]:
        d = self._d
        if d.finance_records is None:
            return []
        records = list(d.finance_records())
        notes = {r.record_id: str(r.fields.get("note") or "") for r in records}
        try:
            found = transactions(records)
        except CalcError:
            return []  # records that cannot be counted prove no payment
        return [entries.Payment(t.day, abs(t.amount), t.currency, t.merchant, notes.get(t.record_id, "")) for t in found if t.kind == "expense"]

    def _with_ledger(self, task_id: str, token: PermitToken, question: str, queries: Mapping[str, str], found: Retrieved) -> Retrieved:
        """The ledger entries the question is about, with their exact words, beside what the search found. A question for all of something is
        answered from the whole ledger by code: the answer is kept with the task and no model writes it."""
        d = self._d
        if d.ledger is None:
            return found
        asked: Any = d.store.checkpoint(task_id)[1].get("chat_plan", {}).get("ledger")
        linked, coverage = self.ledger_entries(token.permitted if asked else frozenset(queries) | (token.permitted & {MONEY_DOMAIN}))
        if asked:
            chosen = entries.select(linked, asked["kinds"], due_from=asked["from"], due_to=asked["to"], unpaid=asked["unpaid"])
        else:
            chosen = entries.matching(linked, " ".join([question, *queries.values()]))[:LEDGER_MATCHES]
        today = self.today_date()
        extra = [passage for passage in entries.passages(chosen) if token.allows_item(passage["evidence"]["source_type"], self._labels.of(passage), d.clock())]
        note: dict[str, Any] = {}
        if asked and asked["all"]:
            note["ledger_answer"] = {"text": entries.answer_text(chosen, asked["kinds"], today, coverage), "evidence": [p["evidence"] for p in extra]}
        if entries.incomplete(coverage):
            note["unread"] = entries.read_line(coverage)
        if note:
            d.store.note(task_id, note, d.clock())
        types = set(found.searched_types) | set(coverage if asked else ())
        if any(entry.paid_on for entry in chosen):
            types.add(MONEY_DOMAIN)  # "paid" comes from the Finance records: a saved answer that says so needs that grant too
        return _merged([Retrieved(extra, 0, tuple(sorted(types))), found])

    @staticmethod
    def _giving_way(write: Callable[[], str], choice: str | None) -> str:
        """Model work nobody waits for: it gives way to a question. When no model is loaded yet, this work is the first to need one."""
        try:
            with task_mode(None, priority="background", choice=choice):  # no kind is pinned: the default chain decides
                return write()
        except ModelUnavailable as error:
            if error.args != ("held", "cold"):
                raise
        with task_mode(None, priority=None, choice=choice):
            return write()

    def _insight_plan(self, instruction: str, facts: list[str], sources: list[str], choice: str | None) -> str:
        """One local model call over the numbered insight lines, under a current permit for exactly `sources`; the caller checks the reply."""
        d = self._d
        _, token = d.policy.decide(sources, d.clock())
        if token is None or token.permitted != frozenset(sources):
            raise CoreError("source_denied")
        context = self._builder.build(token, instruction, [], d.clock(), purpose="insight", facts=tuple(facts))

        def write() -> str:
            return self._giving_way(lambda: str(self._model.plan(token, context, d.clock()).text), choice)

        chosen = d.model_choice() if d.model_choice is not None else None
        reply = self._written.get((instruction, tuple(facts), tuple(sorted(sources)), choice, chosen), write)
        if set(sources) - set(d.policy.revalidate(token, d.clock())[0]):
            raise CoreError("source_denied")
        return reply

    def health_history(self, request: dict[str, Any]) -> dict[str, Any]:
        """UC-018 / SCR-03: one page of one measure's readings, under a current grant for exactly the Health domain. The grant is checked before the read and again immediately before delivery."""
        d = self._d
        if d.health_records is None:
            raise CoreError("not_found")
        token = self._summary_permit(HEALTH_DOMAIN, None)
        if token is None:
            return {"state": "denied"}
        page = history_page(d.health_records(), request, token.grants[HEALTH_DOMAIN][0])
        return page if HEALTH_DOMAIN in d.policy.revalidate(token, d.clock())[0] else {"state": "denied"}

    def health_original(self, record_id: str) -> dict[str, Any]:
        """UC-018: the original of one imported Health reading (API 1.1). A withdrawn Health grant answers `denied`, and nothing is read or shown."""
        d = self._d
        if d.health_original is None:
            raise CoreError("not_found")
        token = self._summary_permit(HEALTH_DOMAIN, None)
        if token is None:
            return {"state": "denied"}

        def granted() -> bool:
            return HEALTH_DOMAIN in d.policy.revalidate(token, d.clock())[0]

        try:
            result = d.health_original(record_id, granted)
        except CoreError as error:
            if error.code != "source_denied":
                raise
            return {"state": "denied"}
        return result if granted() else {"state": "denied"}

    def _summary_permit(self, source: str, original: PermitToken | None) -> PermitToken | None:
        d = self._d
        if original is None:
            return d.policy.decide([source], d.clock())[1]
        return original if source in d.policy.revalidate(original, d.clock())[0] else None

    def highlights(self) -> dict[str, Any]:
        """Start (or find, for today) the owner's highlights: an ordinary question over the sources the owner has enabled, so the model sees only what the gate allows, every claim is cited and checked, and the answer is
        fetched with the task like any other. Nothing here reads a source or calls the model itself; the question is the same for everyone, so the same day gives the same task."""
        d = self._d
        scope = d.scope()
        if not scope:
            return {"state": "denied"}
        today = d.clock().strftime("%Y%m%d")
        request = {
            "objective": HIGHLIGHTS_QUESTION,
            "source_scope": sorted(scope),
            "budget": {"max_seconds": 300, "max_retries": 1},
            "idempotency_key": f"highlights-{today}-{'-'.join(sorted(scope))}"[:120],
        }
        record, _created = self.submit(request)
        return {"state": "ready", "task_id": record["task_id"]}

    def review(
        self, attention: Callable[[], dict[str, Any]] | None, *, owner: str = "local-owner", still_owner: Callable[[], bool] = lambda: True
    ) -> dict[str, Any]:
        """The owner's review (API 1.1): the orchestrator over fixed code agents for calendar, finance and health. Each area answers only under its own grant and says plainly when it is off, empty or not offered."""
        d = self._d
        sources = {MONEY_DOMAIN: d.finance_records, HEALTH_DOMAIN: d.health_records}
        _, permit = d.policy.decide(list(sources), d.clock())
        report = run_review(
            lambda: self._review_area(MONEY_DOMAIN, sources, permit, self.finance_summary),
            lambda: self._review_area(HEALTH_DOMAIN, sources, permit, self.health_summary),
            attention,
            self.highlights,
            owner=owner,
            clock=d.clock,
            still_owner=still_owner,
        )
        allowed = d.policy.revalidate(permit, d.clock())[0] if permit is not None else frozenset()
        for section in report["sections"]:
            if section["area"] in sources and section["area"] not in allowed and section["state"] not in ("denied", "unavailable"):
                area = section["area"]
                section.clear()
                section.update(area=area, state="denied", summary="Access changed while preparing this review. Read a fresh review to continue.")
        return report

    @staticmethod
    def _review_area(area: str, sources: dict[str, Any], permit: PermitToken | None, summarise_area: Callable[..., dict[str, Any]]) -> dict[str, Any]:
        if sources[area] is None:
            return {"state": "unavailable"}
        if permit is None or area not in permit.permitted:
            return {"state": "denied"}
        return summarise_area(permit=permit)

    @staticmethod
    def compute(kind: str, args: list[str], *, explain: bool = False) -> dict[str, Any]:
        """A typed deterministic computation (API 1.1 `/v1/compute`): exact arithmetic, units and dates by code, never a model. Reads no source; the text of an error is never echoed."""
        try:
            return compute(kind, args, explain=explain)
        except ExactError:
            raise CoreError("invalid_request") from None

    @staticmethod
    def preview_legacy_packing(body: dict[str, Any]) -> dict[str, Any]:
        """Preview a packing list from a legacy file at the given path and place, without saving it."""
        path, place, start = Path(body["path"]), body["place"], body["start"]
        if "vault_passphrase" in body and "key" in body:
            raise CoreError("invalid_request")
        try:
            if "vault_passphrase" in body:
                with unlocked_legacy_vault(path, body["vault_passphrase"]) as (catalogue, key):
                    return legacy_packing_preview(catalogue, place, start, key)
            return legacy_packing_preview(path, place, start, body.get("key") or None)
        except MigrationError as error:
            return {"status": "refused", "reason": error.code, "item_count": 0, "packed_count": 0, "checklist": ""}

    @staticmethod
    def news_briefing(today: date) -> dict[str, Any]:
        """Return the news briefing for a date."""
        return briefing_payload(today)

    @staticmethod
    def travel_research(
        body: dict[str, Any], read: Callable[[str], dict[str, Any]], quotes: Callable[..., dict[str, Any]] | None, current: Callable[[], bool]
    ) -> dict[str, Any]:
        """Prepare a travel research request from the body, reading through the given quotes and checks."""
        return prepare_travel_research(body, read, quotes, current)

    def news_model_briefing(
        self, body: dict[str, Any], now: datetime, public: FeedPort, quotes: QuotePort | None, current: Callable[[], bool]
    ) -> dict[str, Any]:
        """Prepare a news briefing that the local model writes, from the body and the current time."""
        return prepare_news_briefing(body, now, lambda text: self.news_file_preview(text, now), public, quotes, current)

    @staticmethod
    def news_file_preview(text: str, now: datetime) -> dict[str, Any]:
        """Preview a news feed file by parsing its text as of the given time."""
        try:
            return parse_feed(text, now)  # in the parser's own process
        except ParserUnavailable:
            raise CoreError("internal_error") from None
        except (ValueError, UnicodeEncodeError):
            raise CoreError("invalid_request") from None

    @staticmethod
    @staticmethod
    def portfolio_preview(document: bytes, today: date) -> dict[str, Any]:
        """Preview an investment portfolio document as of today."""
        try:
            return investment_payload(investment_preview(document, today)) | {"snapshot_sha256": hashlib.sha256(document).hexdigest()}
        except SnapshotError:
            raise CoreError("invalid_request") from None

    @staticmethod
    def ingredient_check(label: str, exclusions: list[str]) -> dict[str, Any]:
        """Check a food label against the exclusions the owner lists."""
        try:
            return check_label(label, exclusions)
        except ValueError:
            raise CoreError("invalid_request") from None

    @staticmethod
    def compare_trips(raw: bytes) -> dict[str, Any]:
        """Compare the trips in the raw document."""
        return compare_trips(raw)

    @staticmethod
    def wall_time(local_minute: str, time_zone: str) -> dict[str, Any]:
        """Resolve a local wall-clock minute in the given time zone."""
        try:
            result = resolve_wall_time(local_minute, time_zone)
        except WallTimeError:
            raise CoreError("invalid_request") from None
        return {
            "local_minute": result.local_minute,
            "time_zone": result.time_zone,
            "state": result.state,
            "choices": [
                {"utc": choice.astimezone(UTC).isoformat(), "offset_seconds": int((choice.replace(tzinfo=UTC) - choice).total_seconds())}
                for choice in result.choices
            ],
        }

    def passage(self, task_id: str, index: int, *, context: bool = False) -> dict[str, Any]:
        """The text of one cited span of a finished task's answer (API 1.1), for the owner to inspect a citation, with where it is in its source, which version of the source it is and why
        the answer rests on it (UC-007; `explain`). Fails closed: an unfinished task is a conflict, an answer withheld because
        a source is no longer permitted is `source_denied`, a missing citation is `not_found`, and a span that no longer resolves exactly (the source changed or went) is a conflict."""
        envelope = self.answer(task_id)
        if envelope != self._d.store.answer(task_id):
            raise CoreError("source_denied", task_id)
        if not 0 <= index < len(envelope["citations"]):
            raise CoreError("not_found", task_id)
        evidence = envelope["citations"][index]["evidence"]
        source = self._d.sources.get(evidence["source_id"])
        if source is None:
            raise CoreError("conflict", task_id)
        try:
            text = resolve_stored(evidence, source)
            nearby = {"context": preview_context(evidence, source)} if context else {}
        except CitationError:
            raise CoreError("conflict", task_id) from None
        explained = inspect(
            envelope, index, evidence, self._d.sources
        )  # UC-007: where, which version and why, by code; every read happens before the final check below
        if explained is None:
            raise CoreError("conflict", task_id)
        if (
            self.answer(task_id) != envelope
        ):  # the final check, after the last read and before the text leaves: a source withdrawn while it was being read is not delivered
            raise CoreError("source_denied", task_id)
        return {"citation_index": index, "text": text, "evidence": evidence, **explained, **nearby}

    def saved_memory_source(self, evidence: dict[str, Any]) -> dict[str, Any]:
        """Resolve one already-authorized immutable memory evidence reference; no model, original-path disclosure, or follow-on data read."""
        source = self._d.sources.get(evidence["source_id"])
        if source is None:
            raise CoreError("not_found")
        try:
            text = resolve_stored(evidence, source)
        except CitationError:
            raise CoreError("conflict") from None
        limit = 2_000
        return {"evidence": evidence, "location": location(evidence, source), "text": text[:limit], "truncated": len(text) > limit}

    def memory_citation(self, task_id: str, index: int, expected_version: str) -> tuple[dict[str, Any], str]:
        """Return the citation of a memory for a task, checking the expected version."""
        if self.is_temporary(task_id):  # PRD-P05 temporary chat: nothing is saved to memory from a temporary conversation
            raise CoreError("conflict", task_id)
        passage = self.passage(task_id, index)
        evidence = passage["evidence"]
        if evidence["version_sha256"] != expected_version or not passage["why"]["checked"]:
            raise CoreError("conflict", task_id)
        original = self._d.store.checkpoint(task_id)[1].get("grant_binding", {}).get(evidence["source_type"])
        if not original or not isinstance(original[0], str):
            raise CoreError("source_denied", task_id)
        return passage, original[0]

    # -- the owner's conversation history (API 1.1, owner client only) ----------------------------------------------------------------------
    def conversations(self, query: str, view: str) -> dict[str, Any]:
        """The owner's past questions, pinned first and then newest first, matched (case-insensitively) against the question text when `query` is given. `view` is `active` (not
        archived), `archived` or `all`. Each entry says only whether its answer can be read; the answer itself comes from the answer route, so an answer built from a source that is
        no longer permitted is reported (and served) as withheld, by the same check that route makes."""
        needle = query.casefold().strip()
        items: list[dict[str, Any]] = []
        omitted = 0
        limit = CONVERSATION_LIMIT + 1 if view == "pending" and not needle else None
        for entry in self._d.store.conversations(exclude=frozenset({HIGHLIGHTS_QUESTION}), pending_limit=limit):
            if view == "pending" and entry["state"] in TERMINAL:
                continue
            if (view == "active" and entry["archived"]) or (view == "archived" and not entry["archived"]):
                continue
            if needle and needle not in entry["objective"].casefold():
                continue
            if len(items) == CONVERSATION_LIMIT:
                omitted += 1  # PRD-Q09: matching questions beyond the listing are counted
                continue
            items.append({
                "task_id": entry["task_id"], "question": _shortened(entry["objective"]), "state": entry["state"], "created_at": entry["created_at"],
                "pinned": entry["pinned"], "archived": entry["archived"], "answer": self._answer_state(entry["task_id"], entry["state"]),
                "source_scope": entry["source_scope"],
            })  # fmt: skip
        # The unsearched pending view reads only one entry past the listing, so it cannot count the rest.
        counted = {"omitted": omitted} if omitted and limit is None else {}
        return {"items": items, "more": omitted > 0, "retention": CONVERSATION_RETENTION, **counted}

    def create_handoff(self, task_id: str, device_id: str, *, authorized: Callable[[], bool] = lambda: True, control: bool = False) -> dict[str, Any]:
        """Create a handoff of a task to a device, if the owner authorises it."""
        record = self.get(task_id)
        now = self._d.clock()
        grants = self._handoff_grants(record["source_scope"], now)
        if grants is None:
            raise CoreError("source_denied")
        if control:
            grants = {**grants, _SHARE_CONTROL: []}  # kept with the share it belongs to; a new share of the task replaces it
        expiry = now + timedelta(minutes=15)
        self._d.store.share_handoff(task_id, device_id, grants, now, expiry, authorized=authorized)
        return {"task_id": task_id, "expires_at": expiry.isoformat(timespec="seconds")}

    def revoke_handoff(self, task_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, bool]:
        """Revoke the handoff of a task, if the owner is still active."""
        self._d.store.revoke_handoff(task_id, owner_active=owner_active)
        return {"revoked": True}

    def _handoff_grants(self, scope: list[str], now: datetime) -> dict[str, list[str]] | None:
        if not scope or not self.device_may_ask(scope):
            return None
        _, permit = self._d.policy.decide(sorted(scope), now)
        if permit is None or permit.permitted != frozenset(scope):
            return None
        return {source: [grant, ceiling] for source, (grant, ceiling) in permit.grants.items()}

    def _current_handoff(self, row: dict[str, Any]) -> dict[str, Any] | None:
        try:
            record = self.get(row["task_id"])
        except CoreError:
            return None
        now = self._d.clock()
        current = self._handoff_grants(record["source_scope"], now)
        shared = json.loads(row["grants"])
        shared.pop(_SHARE_CONTROL, None)
        return record if current is not None and current == shared and now < datetime.fromisoformat(row["expires_at"]) else None

    def _handoff_still_available(self, device: str, row: dict[str, Any]) -> bool:
        return self._current_handoff(row) is not None and self._d.store.handoffs(device, self._d.clock(), row["task_id"]) == [row]

    def handoff_list(self, device_id: str) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Return the handoffs for a device, with the check that the owner is still current."""
        rows = self._d.store.handoffs(device_id, self._d.clock())
        result, admitted = [], []
        for row in rows:
            record = self._current_handoff(row)
            if record is None:
                continue
            try:
                objective = self._d.store.objective(row["task_id"])
            except CoreError:
                continue
            if self._handoff_still_available(device_id, row):
                entry = {"task_id": row["task_id"], "expires_at": row["expires_at"], "question": _shortened(objective), "state": record["state"]}
                result.append(entry | ({"control": True} if _SHARE_CONTROL in json.loads(row["grants"]) else {}))
                admitted.append(row)

        def current() -> bool:
            return all(self._handoff_still_available(device_id, row) for row in admitted)

        return {"handoffs": result[:20], "more": len(result) > 20}, current  # noqa: PLR2004 - fixed response size

    def handoff_read(self, task_id: str, device_id: str) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Return a task's handoff for a device, with the check that the owner is still current."""
        rows = self._d.store.handoffs(device_id, self._d.clock(), task_id)
        record = self._current_handoff(rows[0]) if rows else None
        if record is None:
            raise CoreError("not_found")
        answer = self.answer_v11(task_id) if record["state"] in ("completed", "partially_completed") else None
        if answer is not None and "answer_withheld" in answer.get("limitations", []):
            raise CoreError("not_found")

        def current() -> bool:
            return self._handoff_still_available(device_id, rows[0])

        if not current():
            raise CoreError("not_found")
        return {"task_id": task_id, "state": record["state"], "answer": answer}, current

    def _controlled_row(self, task_id: str, device_id: str) -> dict[str, Any] | None:
        rows = self._d.store.handoffs(device_id, self._d.clock(), task_id)
        return rows[0] if rows and _SHARE_CONTROL in json.loads(rows[0]["grants"]) and self._current_handoff(rows[0]) is not None else None

    def handoff_controlled(self, task_id: str, device_id: str) -> tuple[str, Callable[[], bool]]:
        """UC-033: the owner of a task shared with control to this device, and whether that share is still the one in force."""
        row = self._controlled_row(task_id, device_id)
        owner = self._d.store.creator(task_id) if row is not None else None
        if owner is None:
            raise CoreError("not_found")
        return owner, lambda: self._controlled_row(task_id, device_id) == row

    def shared_progress(self, task_id: str) -> tuple[dict[str, Any], bool, list[dict[str, Any]]]:
        """The state, pause mark and scrubbed steps of one task: tools, states and ids, never a query or a payload."""
        agent = self._d.store.checkpoint(task_id)[1].get("agent")
        return self.get(task_id), self._d.store.is_paused(task_id), [] if agent is None else self._agent_progress(agent)

    def _answer_state(self, task_id: str, state: str) -> str:
        if state not in TERMINAL:
            return "pending"
        try:
            envelope = self.answer(task_id)
        except CoreError:
            return "none"  # cancelled, expired or failed before an answer was saved
        return "withheld" if "answer_withheld" in envelope["limitations"] else "ready"

    def require_deletable(self, task_id: str) -> None:
        """Refuse before an approval is asked for: the conversation must exist (not_found) and be finished (conflict)."""
        if self._d.store.record(task_id)["state"] not in TERMINAL:
            raise CoreError("conflict", task_id)

    def change_conversation(self, task_id: str, change: str, *, authorized: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Pin, unpin, archive, unarchive or delete one conversation. Delete removes the task, its question, events and answer from the Core's store for good;
        it cannot be undone, so the API reaches it only through the approved `conversation.erase` action (PRD 4.4 category 3)."""
        store = self._d.store
        if change == "delete":
            store.delete(task_id, self._d.clock(), authorized=authorized)
            return {"task_id": task_id, "change": change, "pinned": False, "archived": False, "deleted": True}
        marks = {"pin": {"pinned": True}, "unpin": {"pinned": False}, "archive": {"archived": True}, "unarchive": {"archived": False}}[change]
        now = store.mark(task_id, **marks)
        return {"task_id": task_id, "change": change, **now, "deleted": False}

    def purge_source_type(self, source_type: str) -> int:
        """Called when the owner revokes a source type (register it with `DesignationStore.register_purge`): the content that came from it is removed from every task."""
        denied = [{"source_type": source_type, "reason_code": "grant_revoked"}]
        return self._d.store.purge_type(source_type, lambda task_id, used: withheld_envelope(task_id, denied, used))

    def answer_v11(self, task_id: str) -> dict[str, Any]:
        """The API 1.1 form of the answer: the same envelope plus the coverage the answer was made under and, when a model wrote it, which model. The coverage limitations the
        1.1 contract ties to that coverage are added. An answer that was withheld, denied or stopped carries an empty coverage, never the index size of a source no longer permitted."""
        return self._upgrade(task_id, self.answer(task_id))

    @staticmethod
    def _upgrade_owned_extras(out: dict[str, Any], envelope: dict[str, Any], saved: Mapping[str, Any], own: bool, coverage: Any) -> None:
        """Fields that belong only to the owner's own saved answer (never a withheld or denied replacement)."""
        if own and "model" in saved:
            out["model"] = saved["model"]
        if own and "call_metrics" in saved:
            # per-source counts are given only with the coverage saved at answer time: not after one of its sources was withdrawn
            out["activity"] = _activity(saved, envelope, with_sources="coverage" not in saved or coverage == saved["coverage"])
        if own and "used_facts" in saved:  # "why used": ids and versions; the owner reads the fact text through the memory routes
            facts = [{"memory_id": memory_id, "version": number} for memory_id, number in saved["used_facts"]]
            out["used_context"] = {"facts": facts, "turns": saved["used_turns"]}

    def _upgrade(self, task_id: str, envelope: dict[str, Any]) -> dict[str, Any]:
        saved = self._d.store.checkpoint(task_id)[1]
        own = envelope == self._d.store.answer(task_id)  # the saved answer itself, not a withheld/denied replacement
        coverage = self._coverage_for_delivery(task_id, saved) if own and "coverage" in saved else build_coverage((), self._d.coverage, self._d.clock())
        conflicts = saved.get("conflicts", []) if own else []
        disagree = ["sources_disagree"] if conflicts else []
        out = {**envelope, "coverage": coverage, "limitations": list(dict.fromkeys([*envelope["limitations"], *required_limitations(coverage), *disagree]))}
        if conflicts and saved.get("conflicts_omitted"):
            out["more_groups"] = int(saved["conflicts_omitted"])  # API 1.1: conflict groups left out of conflicts[] (never silent)
        if own and envelope["verification"]["status"] == "verified":
            out["answer_id"] = "a" + hashlib.sha256(envelope["answer"].encode()).hexdigest()[:31]  # UC-060: this exact verified text of this task
        if conflicts:
            out["conflicts"] = conflicts  # API 1.1: cited sources that state different figures for the same thing, each with its source and date
        self._upgrade_owned_extras(out, envelope, saved, own, coverage)
        return out

    def _coverage_for_delivery(self, task_id: str, saved: dict[str, Any]) -> dict[str, Any]:
        """The coverage saved when the answer was made, if every source whose counts it holds is still permitted under the grants it was made
        under. Otherwise a conservative, incomplete coverage: unknown total, nothing claimed as searched, the answer-time timestamp, and no
        re-read of the live indexes. So a withdrawn source's counts are never delivered, and indexing done after the question is never
        reported as work the question searched."""
        d = self._d
        covered = frozenset(saved.get("coverage_types") or d.store.record(task_id)["source_scope"])
        _, token = d.policy.decide(d.store.record(task_id)["source_scope"], d.clock())
        permitted = self._valid_types(saved, token, d.clock()) if token is not None else frozenset()
        if covered <= permitted:
            return saved["coverage"]
        return {
            "state": "partial",
            "searched": 0,
            "total": None,
            "pending": [{"category": "not_yet_indexed", "count": 0}],
            "failed": [],
            "as_of": saved["coverage"]["as_of"],
        }

    def _passage_types(self, task_id: str) -> frozenset[str]:
        """The source types of the passages the task was answered from (what a live answer piece is built from)."""
        return frozenset(p["evidence"]["source_type"] for p in self._d.store.checkpoint(task_id)[1].get("passages", []))

    def _used_types(self, task_id: str, envelope: dict[str, Any]) -> frozenset[str]:
        """Every source type the answer was constructed from: the retrieved passages saved with the task's checkpoint plus whatever the answer cites."""
        passages = self._d.store.checkpoint(task_id)[1].get("passages", [])
        return frozenset(p["evidence"]["source_type"] for p in passages) | _cited_types(envelope)

    def receipt(self, task_id: str) -> dict[str, Any]:
        """Return the receipt of a task."""
        return self._d.store.receipt(task_id)

    def guard_delivery(self, task_id: str, event: dict[str, Any]) -> dict[str, Any]:
        """The check made at the moment an event is handed to the client: a final answer whose sources are no longer permitted NOW is replaced by the plain error event (same sequence number), even if the
        batch it came in was judged a moment earlier."""
        if event["type"] != "final":
            return event
        scope = self._d.store.record(task_id)["source_scope"]
        _, token = self._d.policy.decide(scope, self._d.clock())
        permitted = self._valid_types(self._d.store.checkpoint(task_id)[1], token, self._d.clock()) if token is not None else frozenset()
        if not self._used_types(task_id, event["answer"]) <= permitted:
            return {"seq": event["seq"], "task_id": task_id, "type": "error", "error": user_error("source_denied", task_id)}
        answer = self.answer(task_id)  # revalidate the cited version and exact authority at the last delivery boundary
        if "coverage" in event["answer"]:
            answer = self._upgrade(task_id, answer)
        return {**event, "answer": answer}

    def events_after(self, task_id: str, after: int, version: str = "1.0") -> list[dict[str, Any]]:
        """Stream events; a final answer built from a source no longer permitted is replaced by a plain error event (same sequence number)."""
        scope = self._d.store.record(task_id)["source_scope"]
        _, token = self._d.policy.decide(scope, self._d.clock())
        permitted = self._valid_types(self._d.store.checkpoint(task_id)[1], token, self._d.clock()) if token is not None else frozenset()
        # live answer text follows the same per-source rule as the final answer: no permitted token, or a passage source no longer permitted, means no text
        draft_permitted = token is not None and self._passage_types(task_id) <= permitted
        out = []
        for stored in self._d.store.events_after(task_id, after):
            event = stored
            if (event["type"] == "partial_answer" and not draft_permitted) or (
                event["type"] == "final" and not self._used_types(task_id, event["answer"]) <= permitted
            ):
                event = {"seq": stored["seq"], "task_id": task_id, "type": "error", "error": user_error("source_denied", task_id)}
            elif event["type"] == "final":
                answer = self.answer(task_id)
                event = {**event, "answer": self._upgrade(task_id, answer) if version == "1.1" else answer}
            out.append(event)
        return out


def _add_model_selection(out: dict[str, Any], calls: list[Any], choice: Any) -> None:
    if calls and isinstance(choice, str) and choice:
        out["model_selection"] = "auto" if choice == "auto" else "owner"  # PRD-4-06: Auto, or the one model the owner chose
        if choice != "auto":
            out["selected_model"] = choice  # PRD-4-06: the owner's choice, named apart from `model` (the model that ran)


def _source_summary(saved: Mapping[str, Any], envelope: Mapping[str, Any]) -> list[dict[str, Any]]:
    found: dict[str, set[str]] = {kind: set() for kind in saved.get("coverage_types", [])}
    for passage in [*saved.get("passages", []), *saved.get("skill_passages", [])]:
        evidence = passage["evidence"]
        found.setdefault(evidence["source_type"], set()).add(json.dumps(evidence, sort_keys=True))
    cited = [c["evidence"]["source_type"] for c in envelope["citations"]]
    return [{"source_type": kind, "passages": len(found[kind]), "cited": cited.count(kind)} for kind in sorted(found)]


def _activity(saved: Mapping[str, Any], envelope: Mapping[str, Any], *, with_sources: bool) -> dict[str, Any]:
    """What the answer's "Details" shows: counts and measured numbers only, never a query, passage, prompt or model reasoning. A number is given
    only when every answer-writing call reported it; otherwise it is left out, which the client shows as unavailable."""
    calls = [usage_numbers(item) for item in saved["call_metrics"]]
    out: dict[str, Any] = {"model_calls": len(calls), "model_searches": int(saved.get("skill_calls", 0))}
    for name in ("input_tokens", "output_tokens", "generation_ms"):
        if calls and all(name in call for call in calls):
            out[name] = int(sum(call[name] for call in calls))
    if calls and "first_token_ms" in calls[0]:
        out["first_token_ms"] = int(calls[0]["first_token_ms"])
    if len(calls) == 1 and "tokens_per_second" in calls[0]:
        out["tokens_per_second"] = calls[0]["tokens_per_second"]
    _add_model_selection(out, calls, saved.get("model_choice"))
    if with_sources:
        out["sources"] = _source_summary(saved, envelope)
    return out


LIBRARY_LIMIT = 20
# UC-031: the owner is told how long past questions are kept; a closed code the client explains.
CONVERSATION_RETENTION = "kept_until_deleted"
CONVERSATION_LIMIT = 200  # entries in one history listing; `more` says when there are others (narrow with a search)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


_OTHER_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")


def _literal(text: str, limit: int) -> str:
    """SRC-03: the passage exactly as the document has it, with its line breaks and tabs kept; only other control characters become spaces."""
    return _OTHER_CONTROL.sub(" ", text)[:limit]


def _tidy(text: str, limit: int) -> str:
    """One line, no control characters, shortened: what a result row may show of a passage."""
    return _CONTROL.sub(" ", text).strip()[:limit]


def _shortened(question: str) -> str:
    """PRD-Q09: a past question longer than a listing row (200 characters) ends with a mark that says it was cut."""
    line = _tidy(question, len(question))
    return line if len(line) <= 200 else line[:199] + "…"  # noqa: PLR2004 - the contract's limit for one question


def _title_of(text: str) -> str:
    """A human name for a source: its subject line if it has one (a message), otherwise its first non-empty line."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    subject = next((ln[len("Subject:") :].strip() for ln in lines if ln.startswith("Subject:")), "")
    return _tidy(subject or (lines[0] if lines else ""), 120)


def _cited_types(envelope: dict[str, Any]) -> frozenset[str]:
    return frozenset(c["evidence"]["source_type"] for c in envelope["citations"])


def _denied_now(decision: dict[str, Any], revoked: frozenset[str]) -> list[dict[str, str]]:
    known = {d["source_type"] for d in decision["denied"]}
    return [*decision["denied"], *({"source_type": t, "reason_code": "grant_revoked"} for t in sorted(revoked) if t not in known)]


def task_outcome_record(record: dict[str, object], version: str) -> dict[str, object]:
    """UC-016: the TaskRecord to serve for this contract version (1.1 adds the outcome of a finished task)."""
    return task_outcome.task_record_fields(record, version)


def _receipt_rows(store: Any, task_id: str, agent: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The specialist receipt rows, with the sources that were searched marked completed and checked."""
    done = {step["source"] for step in agent["steps"] if step["tool"] == "search" and step["state"] == "done"}
    return [
        {**row, "state": "completed", "checked": True} if row["source_type"] in done else row
        for row in store.checkpoint(task_id)[1].get("specialist_receipt", [])
    ]
