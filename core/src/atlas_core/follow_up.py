"""UC-058: the owner-reviewed follow-up monitor over permitted goals and documents.

What it reads: only documents the owner's existing changed-document watcher covers (at the first review the ones already indexed for that permitted
source, then the changed ones it is told about) and, when the owner includes them, the dated open steps of their own goals. It finds reported due
commitments, bill changes between two dated records of one payee, and offers, jobs or events that match the owner's interests or goal words. All
amounts and dates are read and compared by code. The local model only proposes when to look again and when to stop, as two exact choices from a closed
list; a fixed rule stands in, and is named, when it does not. Eligibility, quiet hours, caps and de-duplication are `material_monitor`'s. Nothing here
sends, books, pays, changes a source or reaches the Internet, and the saved state holds ids, hashes and times only, never a title or an amount: every
view reads the current sources again.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .briefing_inputs import MAX_SCANNED, Obligation, extract, unpaid
from .errors import CoreError
from .evidence import StoredSource
from .exact import ExactError, parse_date
from .finance_calc import CalcError, Tx, recorded_money
from .material_monitor import Candidate, Evidence, MonitorError, Outcome, Plan, Rule, Scope, Signal, Snapshot, State, eligible, evaluate
from .rules import load_rules
from .state_file import save_json_state

DOCUMENTS = load_rules().document_index_source
GOALS = "goals"
GOAL_BINDING = "owner-goals"
MAX_TRACKED = 32
MAX_ITEMS = 64
MAX_MODEL_PLANS = 3  # per wake: inference only for new or changed material
KINDS = ("bill", "commitment", "offer")
DEFAULT_PRIORITY = {"bill": 3, "commitment": 4, "offer": 2}
WAKE_DAYS = {"check-tomorrow": 1, "check-in-3-days": 3, "check-in-7-days": 7}
STOPS = ("stop-when-resolved", "stop-after-deadline")
PLAN_QUESTION = "Quote exactly one check line and exactly one stop line that fit this open item."
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_OFFER = re.compile(r"^[ \t]*(?:offer|job|event)[ \t]*:[ \t]*(\S[^\r\n]*?)[ \t\r]*$", re.I | re.M)
_TOPIC = re.compile(r"^[ \t]*topic[ \t]*:[ \t]*(\S[^\r\n]*?)[ \t\r]*$", re.I | re.M)
_PRICE = re.compile(r"^[ \t]*(?:total price|price)[ \t]*:[ \t]*([A-Z]{3})[ \t]+([0-9]+(?:\.[0-9]{1,2})?)[ \t\r]*$", re.I | re.M)
_UNTIL = re.compile(r"^[ \t]*(?:apply by|valid until|book by|register by)[ \t]*:[ \t]*([0-9]{4}-[0-9]{2}-[0-9]{2})[ \t\r]*$", re.I | re.M)
_CLOSED = re.compile(r"^[ \t]*status[ \t]*:[ \t]*(?:paid|cancelled|canceled|closed|withdrawn|resolved)[ \t\r]*$", re.I | re.M)


@dataclass(frozen=True)
class GoalStep:
    """The owner's own goal words, or one step of a goal, as they are now. Only a step with a date is a commitment; every entry's words are interests."""

    identity: str
    title: str
    due: date | None
    open: bool
    version_sha256: str
    dated: date


@dataclass(frozen=True)
class Preferences:
    """What the owner reviewed and can correct at any time."""

    interests: tuple[str, ...] = ()
    currency: str = "EUR"
    budget_minor: int | None = None
    bill_change_minor: int = 1
    goals: bool = True
    payments: bool = False  # match due invoices against the owner's recorded payments, only while Finance is allowed

    def serialise(self) -> dict[str, Any]:
        """Return the follow-up preferences as a plain dictionary, leaving out the budget when it is not set."""
        out: dict[str, Any] = {
            "interests": list(self.interests),
            "currency": self.currency,
            "bill_change_minor": self.bill_change_minor,
            "goals": self.goals,
            "payments": self.payments,
        }
        return out if self.budget_minor is None else out | {"budget_minor": self.budget_minor}

    @classmethod
    def restore(cls, raw: Any) -> Preferences:
        """Rebuild the follow-up preferences from a stored dictionary, rejecting unknown or invalid fields."""
        if not isinstance(raw, dict) or not set(raw) <= {"interests", "currency", "budget_minor", "bill_change_minor", "goals", "payments"}:
            raise MonitorError("invalid_preferences")
        interests = raw.get("interests", [])
        currency, budget, change = raw.get("currency", "EUR"), raw.get("budget_minor"), raw.get("bill_change_minor", 1)
        if not isinstance(interests, list) or len(interests) > 8 or not all(isinstance(w, str) and 0 < len(w.strip()) <= 40 for w in interests):  # noqa: PLR2004
            raise MonitorError("invalid_preferences")
        if not _currency_and_flags_ok(currency, raw):
            raise MonitorError("invalid_preferences")
        if (budget is not None and (type(budget) is not int or not 0 <= budget <= 10**12)) or type(change) is not int or not 1 <= change <= 10**12:
            raise MonitorError("invalid_preferences")
        return cls(tuple(w.strip() for w in interests), currency, budget, change, raw.get("goals", True), raw.get("payments", False))


def _currency_and_flags_ok(currency: object, raw: dict[str, Any]) -> bool:
    return (
        isinstance(currency, str)
        and re.fullmatch(r"[A-Z]{3}", currency) is not None
        and type(raw.get("goals", True)) is bool
        and type(raw.get("payments", False)) is bool
    )


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]{5,}", text.casefold()))


def _key(kind: str, source: str, identity: str) -> str:
    return hashlib.sha256(f"{kind}\n{source}\n{identity}".encode()).hexdigest()


def _minor(amount: Any) -> int:
    return int(amount * 100)


def _day(source: StoredSource) -> date | None:
    try:
        moment = datetime.fromisoformat(source.dated or "")
    except ValueError:
        return None
    return moment.date() if moment.utcoffset() is not None else None


def _line(text: str, match: re.Match[str]) -> int:
    return text.count("\n", 0, match.start()) + 1


@dataclass(frozen=True)
class _Offer:
    title: str
    topic: str
    currency: str | None
    amount: int | None
    until: date
    closed: bool
    evidence: Evidence


def _offer(source: StoredSource, ident: str, day: date) -> _Offer | None:
    """One labelled offer: exactly one title and one closing date; a price only when exactly one labelled price reads as money."""
    text = source.text
    titles, untils, prices, topics = _OFFER.findall(text), list(_UNTIL.finditer(text)), _PRICE.findall(text), _TOPIC.findall(text)
    if len(titles) != 1 or len(untils) != 1 or len(prices) > 1:
        return None
    try:
        until = parse_date(untils[0].group(1))
        currency, amount = (prices[0][0].upper(), _minor(recorded_money(prices[0][1]))) if prices else (None, None)
    except (CalcError, ExactError):
        return None
    evidence = Evidence(DOCUMENTS, ident, source.version_sha256, f"Labelled closing date, line {_line(text, untils[0])}", day)
    return _Offer(titles[0][:120], topics[0][:80] if len(topics) == 1 else "", currency, amount, until, bool(_CLOSED.search(text)), evidence)


def _signal_keys(by_marker: Mapping[str, Any], found: Mapping[str, tuple[Any, Any]]) -> dict[str, str]:
    """The stored item key for each signal: the one found item with the same evidence and title."""
    return {
        signal.marker: key
        for signal in by_marker.values()
        for key, (item, _) in found.items()
        if signal.evidence[0] == item.evidence and signal.title == item.title
    }


class FollowUpMonitor:
    """The same ports and lifecycle as `InvoiceMonitor`, over more kinds of material. Keys are stable per item; a changed source replaces the item."""

    def __init__(  # noqa: PLR0913 - explicit independent guarded source, goal, model and clock ports
        self,
        path: Path,
        plan: Plan,
        watch_rule: str,
        preferences: Preferences,
        current: Callable[[str, str, str], bool],
        owner_active: Callable[[], bool],
        fingerprints: Callable[[], Mapping[str, tuple[str, str | None]] | None],
        *,
        read: Callable[[str], StoredSource | None],
        clock: Callable[[], datetime],
        goals: Callable[[], tuple[GoalStep, ...]],
        ask_model: Callable[[str, str, str, Callable[[], bool]], Mapping[str, Any]] | None,
        payments: Callable[[], list[Tx] | None] = lambda: None,
    ) -> None:
        self.path, self.plan, self.rule, self.preferences = path, plan, watch_rule, preferences
        self.current, self.owner_active = current, owner_active
        self.fingerprints, self.read, self.clock = fingerprints, read, clock
        self.goals, self.ask_model, self.payments = goals, ask_model, payments
        self._lock = threading.RLock()
        self._grant = next(scope.binding for scope in plan.scopes if scope.source == DOCUMENTS)
        self._binding = hashlib.sha256(f"{plan.identity}:{self._grant}:{watch_rule}".encode()).hexdigest()

    @staticmethod
    def build_plan(  # noqa: PLR0913 - one reviewed plan from its reviewed settings
        identity: str, grant: str, preferences: Preferences, priorities: Mapping[str, int], horizon: int, zone: str, stop_after: datetime, *, paused: bool
    ) -> Plan:
        """Build one follow-up plan from the reviewed preferences and priorities."""
        ranked = DEFAULT_PRIORITY | dict(priorities)
        currency = preferences.currency
        rules = [
            Rule("invoice-due", "invoice_due", "commitment", ranked["commitment"], horizon),
            Rule("bill-change", "bill", "bill", ranked["bill"], horizon, currency, preferences.bill_change_minor),
            Rule("offer", "offer", "offer", ranked["offer"], horizon, *((currency, preferences.budget_minor) if preferences.budget_minor is not None else ())),
            Rule("offer-unpriced", "offer_unpriced", "offer", ranked["offer"], horizon),  # a budget never hides what states no price (a job, say)
        ]
        scopes = [Scope(DOCUMENTS, grant)]
        if preferences.goals:
            scopes.append(Scope(GOALS, GOAL_BINDING))
            rules.append(Rule("goal-step", "goal_step", "commitment", ranked["commitment"], horizon))
        return Plan(
            identity,
            identity,
            tuple(scopes),
            tuple(rules),
            zone,
            cadence_minutes=60,
            daily_budget=8,
            max_interruptions=3,
            daily_interruptions=5,
            triggers=frozenset({"scheduled"}),
            quiet=(22 * 60, 7 * 60),
            state="paused" if paused else "active",
            stop_after=stop_after,
        )

    # -- permission and state ------------------------------------------------------------------------------------------------------------------
    def _allowed(self) -> dict[str, str]:
        if not (self.owner_active() and self.current(DOCUMENTS, self._grant, self.rule)):
            return {}
        return {scope.source: scope.binding for scope in self.plan.scopes}

    def _load(self) -> dict[str, Any]:
        empty: dict[str, Any] = {
            "binding": self._binding,
            "state": State(self.plan.identity).serialise(),
            "refs": None,
            "items": {},
            "dismissed": [],
            "incomplete": False,
        }
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return empty
        except (OSError, ValueError, RecursionError) as exc:
            raise MonitorError("monitor_history_unavailable") from exc
        if not isinstance(raw, dict) or set(raw) != set(empty) or raw["binding"] != self._binding or not isinstance(raw["state"], dict):
            raise MonitorError("monitor_history_unavailable")
        refs, items, dismissed = raw["refs"], raw["items"], raw["dismissed"]
        if (refs is not None and not (isinstance(refs, dict) and len(refs) <= MAX_TRACKED)) or not isinstance(items, dict) or len(items) > MAX_ITEMS:
            raise MonitorError("monitor_history_unavailable")
        if not isinstance(dismissed, list) or not all(isinstance(key, str) and _SHA.fullmatch(key) for key in dismissed):
            raise MonitorError("monitor_history_unavailable")
        State.restore(raw["state"])
        return raw

    def _save(self, ledger: Mapping[str, Any]) -> None:
        save_json_state(self.path, dict(ledger), durable=True)

    def note(self, grant: str, rule: str, refs: Mapping[str, str], *, left_out: bool = False) -> bool:
        """The watcher's notification of changed documents: ids and versions only, nothing is read here."""
        if self.plan.state == "stopped" or grant != self._grant or rule != self.rule or not self._allowed():
            return False
        if len(refs) > MAX_TRACKED or not all(_ID.fullmatch(ident) and _SHA.fullmatch(sha) for ident, sha in refs.items()):
            raise MonitorError("invalid_watched_refs")
        with self._lock:
            try:
                ledger = self._load()
            except MonitorError:
                return False
            joined = (ledger["refs"] or {}) | dict(refs)
            ledger["refs"] = dict(list(joined.items())[-MAX_TRACKED:])
            ledger["incomplete"] = ledger["incomplete"] or left_out or len(joined) > MAX_TRACKED
            self._save(ledger)
        return True

    # -- reading -------------------------------------------------------------------------------------------------------------------------------
    def _documents(self, refs: Mapping[str, str], yield_to: Callable[[], bool]) -> tuple[list[tuple[str, StoredSource, date]], dict[str, str], bool]:
        """(readable exact current documents, their current versions, whether every tracked one was read). Never a folder scan."""
        prints = self.fingerprints()
        if prints is None:
            return [], dict(refs), False
        found, versions, complete = [], {}, True
        for ident in refs:
            if yield_to():
                raise MonitorError("foreground")
            sha = prints.get(ident, (None, None))[0]
            if sha is None:
                continue  # deleted: the item it held is closed below
            versions[ident] = sha
            source = self.read(ident)
            day = None if source is None or source.source_type != DOCUMENTS or len(source.text) > MAX_SCANNED else _day(source)
            if source is None or day is None:
                complete = False
                continue
            found.append((ident, source, day))
        return found, versions, complete

    def _interesting(self, offer: _Offer, goal_words: set[str]) -> bool:
        said = f"{offer.title} {offer.topic}".casefold()
        return any(word.casefold() in said for word in self.preferences.interests) or bool(goal_words & _words(said))

    def _candidates(self, documents: list[tuple[str, StoredSource, date]], steps: tuple[GoalStep, ...]) -> dict[str, tuple[Candidate, str]]:
        """Every current candidate by its stable key, with an extra dated-evidence note for the owner."""
        out: dict[str, tuple[Candidate, str]] = {}
        invoices: dict[tuple[str, str], list[tuple[date, str, int, Evidence, bool]]] = {}
        offers: dict[str, list[_Offer]] = {}
        obligations: list[tuple[str, Obligation]] = []
        for ident, source, day in documents:
            item = extract(source.text)
            if item is not None:
                evidence = Evidence(DOCUMENTS, ident, source.version_sha256, "Labelled invoice amount and due date; source date is indexed version date", day)
                closed = bool(_CLOSED.search(source.text))
                key = _key("commitment", DOCUMENTS, ident)
                title = f"Invoice due {item.due.isoformat()}: {item.payee[:80]}"
                out[key] = (Candidate(key, "invoice_due", title, "commitment", evidence, not closed, deadline=item.due), "")
                if not closed:
                    obligations.append((ident, item))
                invoices.setdefault((item.payee.casefold(), item.currency), []).append((day, item.payee, _minor(item.amount), evidence, closed))
                continue
            offer = _offer(source, ident, day)
            if offer is not None:
                offers.setdefault(offer.title.casefold(), []).append(offer)
        self._match_payments(obligations, out)
        self._bills(invoices, out)
        self._offers(offers, set().union(*(_words(s.title) for s in steps)) if steps else set(), out)
        for step in (s for s in steps if s.due is not None):
            key = _key("commitment", GOALS, step.identity)
            evidence = Evidence(GOALS, step.identity, step.version_sha256, "Your own goal step and its date", step.dated)
            out[key] = (Candidate(key, "goal_step", f"Goal step: {step.title[:140]}", "commitment", evidence, step.open, deadline=step.due), "")
        return out

    def _match_payments(self, obligations: list[tuple[str, Obligation]], out: dict[str, tuple[Candidate, str]]) -> None:
        """Close an invoice that a recorded payment of the same payee, amount and currency settles. Without a current Finance permission, or without the
        owner's review of this, nothing is read and no payment status is claimed."""
        recorded = self.payments() if self.preferences.payments else None
        if recorded is None:
            return
        still = {ident for ident, _ in unpaid(obligations, recorded)}
        for ident, _ in obligations:
            if ident not in still:
                key = _key("commitment", DOCUMENTS, ident)
                out[key] = (replace(out[key][0], open=False), " A recorded payment of the same payee, amount and currency was found near the due date.")

    def _bills(self, invoices: Mapping[tuple[str, str], list[Any]], out: dict[str, tuple[Candidate, str]]) -> None:
        for (payee, currency), rows in invoices.items():
            if currency != self.preferences.currency or len(rows) < 2:  # noqa: PLR2004 - a change needs two dated records
                continue
            rows.sort(key=lambda row: (row[0], row[3].source_id))
            old, new = rows[-2], rows[-1]
            key = _key("bill", DOCUMENTS, f"{payee}/{currency}")
            bill = Candidate(
                key, "bill", f"Bill changed: {new[1][:80]}", "bill", new[3], not new[4],
                currency=currency, amount=new[2], previous_amount=old[2], previous_evidence=old[3],
            )  # fmt: skip
            out[key] = (bill, "")

    def _offers(self, offers: Mapping[str, list[_Offer]], goal_words: set[str], out: dict[str, tuple[Candidate, str]]) -> None:
        for title, rows in offers.items():
            rows.sort(key=lambda row: (row.evidence.dated, row.evidence.source_id))
            latest = rows[-1]
            if not self._interesting(latest, goal_words):
                continue
            key = _key("offer", DOCUMENTS, title)
            earlier = next((r for r in reversed(rows[:-1]) if r.amount is not None and r.currency == latest.currency and r.amount != latest.amount), None)
            note = (
                ""
                if earlier is None or latest.amount is None
                else f" A record dated {earlier.evidence.dated.isoformat()} reported {earlier.amount} {earlier.currency} minor units; "
                "terms may differ, so no saving or deal is claimed."
            )
            found = Candidate(
                key, "offer" if latest.amount is not None else "offer_unpriced", latest.title, "offer", latest.evidence, not latest.closed,
                deadline=latest.until, currency=latest.currency, amount=latest.amount,
            )  # fmt: skip
            out[key] = (found, note)

    def _steps(self) -> tuple[GoalStep, ...]:
        return self.goals() if self.preferences.goals else ()

    # -- the model's follow-up plan ------------------------------------------------------------------------------------------------------------
    def _follow_plan(self, signal: Signal, now: datetime, use_model: bool, yield_to: Callable[[], bool]) -> dict[str, Any]:
        """When to look again and when to stop: the local model's exact choice from the closed list, else the fixed rule, labelled."""
        chosen: tuple[str, str] | None = None
        reason = "not_asked"
        if use_model and self.ask_model is not None and not yield_to():
            lines = "\n".join((*WAKE_DAYS, *STOPS))
            text = f"{signal.title}\n{signal.reason}\nDeadline: {signal.deadline or 'none stated'}\nToday: {now.date()}\n{lines}"
            try:
                reply = self.ask_model(text, hashlib.sha256(text.encode()).hexdigest(), PLAN_QUESTION, self.owner_active)
                quoted = {quote.strip() for quote in reply.get("quotes", [])}
                wake, stop = quoted & set(WAKE_DAYS), quoted & set(STOPS)
                if len(quoted) == 2 and len(wake) == len(stop) == 1:  # noqa: PLR2004 - one of each and nothing else
                    chosen, reason = (next(iter(wake)), next(iter(stop))), ""
                else:
                    reason = "invalid_choice"
            except CoreError:
                reason = "model_unavailable"
        wake_line, stop_line = chosen or ("check-in-3-days", "stop-when-resolved")
        wake_at = now + timedelta(days=WAKE_DAYS[wake_line])
        if signal.deadline is not None and now.date() < signal.deadline < wake_at.date():
            wake_at -= timedelta(days=(wake_at.date() - signal.deadline).days)  # never sleep through a stated deadline
        plan = {"next_check": wake_at.isoformat(), "stop_when": stop_line, "selected_by": "local_model" if chosen else "fixed_rule"}
        return plan if chosen else plan | {"fallback": reason}

    def _review_open(self, ledger: dict[str, Any], found: Mapping[str, tuple[Candidate, str]], complete: bool, now: datetime) -> None:
        """Stop what is resolved; wake what is due. A wake with unchanged evidence costs no inference and raises no new interruption."""
        today = now.date()
        for key, row in ledger["items"].items():
            if row["status"] != "open":
                continue
            current = found.get(key)
            if current is None:
                if complete:
                    row["status"] = "gone"
                continue
            item = current[0]
            rule = next((r for r in self.plan.rules if r.identity == row["rule"]), None)
            if not item.open:
                row["status"] = "resolved"
            elif row["stop_when"] == "stop-after-deadline" and item.deadline is not None and item.deadline < today:
                row["status"] = "expired"
            elif complete and (rule is None or self._current_signal(rule, item, row["marker"], now) is None):
                row["status"] = "outside_rule"  # the evidence changed, or aged, so it no longer meets what the owner reviewed
            elif datetime.fromisoformat(row["next_check"]) <= now:
                row["next_check"] = (now + timedelta(days=3)).isoformat()
                row["checks"] = row.get("checks", 0) + 1

    def _record_items(self, ledger: dict[str, Any], by_marker: dict[str, Any], keys: dict[str, str], now: Any, yield_to: Callable[[], bool]) -> None:
        """Stores each open signal as a ledger item, with its follow-up plan (at most MAX_MODEL_PLANS planned by the model)."""
        for number, (marker, signal) in enumerate(by_marker.items()):
            key = keys[marker]
            ledger["items"][key] = {
                "marker": marker,
                "rule": signal.rule,
                "status": "open",
                **self._follow_plan(signal, now, number < MAX_MODEL_PLANS, yield_to),
            }

    def _first_review_refs(self, ledger: dict[str, Any]) -> None:
        """Sets the tracked references on the first review: the permitted source's current items, bounded, with no owner scheduling."""
        if ledger["refs"] is None:
            prints = self.fingerprints() or {}
            ledger["refs"] = {ident: row[0] for ident, row in list(prints.items())[:MAX_TRACKED]}
            ledger["incomplete"] = len(prints) > MAX_TRACKED

    def _snapshots(self, records: list[Any], now: Any, complete: bool) -> tuple[Snapshot, ...]:
        """One snapshot per plan scope, holding that source's records (at most 128)."""
        return tuple(
            Snapshot(scope, now, complete or scope.source == GOALS, tuple(r for r in records if r.evidence.source == scope.source)[:128])
            for scope in self.plan.scopes
        )

    def tick(  # noqa: PLR0911 - one return per honest wake status
        self, *, online: bool, foreground_waiting: bool | Callable[[], bool] = False, trigger: str = "scheduled"
    ) -> Outcome:
        """The normal maintenance wake. No thread of its own; foreground work always goes first."""
        yield_to = foreground_waiting if callable(foreground_waiting) else lambda: bool(foreground_waiting)
        with self._lock:
            try:
                ledger = self._load()
            except MonitorError:
                return Outcome("history_unavailable", State(self.plan.identity))
        state, now, allowed = State.restore(ledger["state"]), self.clock(), self._allowed()
        gate = eligible(self.plan, state, allowed, now, online=online, trigger=trigger)
        if gate.status != "due":
            return Outcome(gate.status, state, next_at=gate.next_at)
        if yield_to():
            return Outcome("foreground", state)
        before = json.dumps(ledger, sort_keys=True)
        self._first_review_refs(ledger)  # the first review after setup: what the permitted source already holds, bounded
        try:
            documents, versions, complete = self._documents(ledger["refs"], yield_to)
            steps = self._steps()
        except MonitorError as error:
            if str(error) != "foreground":
                raise
            return Outcome("foreground", state)
        except (OSError, CoreError):
            return Outcome("source_unavailable", state)
        ledger["refs"] = versions
        complete = complete and not ledger["incomplete"]
        found = self._candidates(documents, steps)
        if self._allowed() != allowed:
            return Outcome("scope_changed", state)
        records = [item for key, (item, _) in found.items() if key not in ledger["dismissed"]]
        snapshots = self._snapshots(records, now, complete)
        result = evaluate(self.plan, state, allowed, now, snapshots, online=online, trigger=trigger)
        by_marker = {signal.marker: signal for signal in result.signals}
        keys = _signal_keys(by_marker, found)
        self._review_open(ledger, found, complete, now)
        self._record_items(ledger, by_marker, keys, now, yield_to)
        ledger["items"] = dict(list(ledger["items"].items())[-MAX_ITEMS:])
        ledger["state"] = result.state.serialise()
        refused = self._persist(ledger, before, versions, state)
        return refused if refused is not None else result

    def _persist(self, ledger: dict[str, Any], before: str, versions: dict[str, Any], state: State) -> Outcome | None:
        """Save the wake's ledger if the scope and the owner's dismissals are unchanged since it started; otherwise the reason it was not saved."""
        with self._lock:
            if not self._allowed():
                return Outcome("scope_changed", state)
            latest = self._load()
            if latest["dismissed"] != json.loads(before)["dismissed"]:
                return Outcome("source_changed", state)
            latest_refs = latest["refs"] or {}
            ledger["refs"] = versions | {k: v for k, v in latest_refs.items() if k not in versions}
            self._save(ledger)
        return None

    # -- the owner's view and feedback ---------------------------------------------------------------------------------------------------------
    def dismiss(self, key: str, *, restore: bool = False) -> None:
        """Decision feedback: "not relevant" silences one item until the owner restores it. Restoring lets it be raised again."""
        with self._lock:
            ledger = self._load()
            if restore:
                if key not in ledger["dismissed"]:
                    raise MonitorError("unknown_item")
                ledger["dismissed"].remove(key)
                gone = ledger["items"].pop(key, None)
                if gone is not None:
                    state = dict(ledger["state"])
                    state["seen"] = [marker for marker in state["seen"] if marker != gone["marker"]]
                    ledger["state"] = state
            else:
                row = ledger["items"].get(key)
                if row is None:
                    raise MonitorError("unknown_item")
                row["status"] = "dismissed"
                if key not in ledger["dismissed"]:
                    ledger["dismissed"] = [*ledger["dismissed"], key][-MAX_ITEMS:]
            self._save(ledger)

    def follow_ups(self) -> tuple[Outcome, tuple[dict[str, Any], ...]]:
        """(the receipt, every tracked item as it reads now). An item whose source cannot be read now shows its status without any content."""
        with self._lock:
            try:
                ledger = self._load()
            except MonitorError:
                return Outcome("history_unavailable", State(self.plan.identity)), ()
        state, now, allowed = State.restore(ledger["state"]), self.clock(), self._allowed()
        if not allowed:
            return Outcome("scope_changed", state), ()
        try:
            documents, _, _ = self._documents(ledger["refs"] or {}, lambda: False)
            found = self._candidates(documents, self._steps())
        except (OSError, CoreError):
            return Outcome("receipt_unavailable", state), ()
        rules = {rule.identity: rule for rule in self.plan.rules}
        signals, rows = [], []
        for key, row in ledger["items"].items():
            shown, signal = self._item_view(key, row, found, rules, now)
            if signal is not None:
                signals.append(signal)
            rows.append(shown)
        if not self._allowed():
            return Outcome("scope_changed", state), ()
        status = self.plan.state if self.plan.state != "active" else "last_receipt" if signals else "no_receipt"
        if self.plan.stop_after is not None and now >= self.plan.stop_after:
            status = "expired"
        signals.sort(key=lambda s: (-s.priority, s.deadline or date.max, s.marker))
        return Outcome(status, state, tuple(signals)), tuple(rows)

    def _item_view(self, key: str, row: dict[str, Any], found: dict[str, Any], rules: dict[str, Rule], now: datetime) -> tuple[dict[str, Any], Signal | None]:
        """One tracked item as it reads now, and the signal it adds when it is still open and its source still meets the rule."""
        shown: dict[str, Any] = {"item": key, **{k: row[k] for k in ("status", "next_check", "stop_when", "selected_by", "fallback") if k in row}}
        current, rule = found.get(key), rules.get(row["rule"])
        if current is None or rule is None:
            return shown, None
        item, note = current
        signal = self._current_signal(rule, item, row["marker"], now)
        if signal is None:
            return shown, None
        signal = replace(signal, reason=signal.reason + note)
        shown |= {
            "kind": item.kind,
            "title": signal.title,
            "reason": signal.reason,
            "next_step": signal.next_step,
            "source": item.evidence.source,
            "source_id": item.evidence.source_id,
            "version_sha256": item.evidence.version_sha256,
            "locator": item.evidence.locator,
            "dated": item.evidence.dated.isoformat(),
        }
        return shown, signal if row["status"] == "open" else None

    def _current_signal(self, rule: Rule, item: Candidate, marker: str, now: datetime) -> Signal | None:
        """The same deterministic reason, worded from the current record. A record that no longer meets the reviewed rule shows nothing."""
        scope = next(s for s in self.plan.scopes if s.source == item.evidence.source)
        result = evaluate(
            replace(self.plan, rules=(rule,), scopes=(scope,), quiet=None, state="active", stop_after=None),
            State(self.plan.identity),
            {scope.source: scope.binding},
            now,
            (Snapshot(scope, now, True, (replace(item, open=True),)),),
            online=True,
            trigger="scheduled",
        )
        return replace(result.signals[0], marker=marker) if result.signals else None

    def receipt(self) -> Outcome:
        """Return the first follow-up outcome from the plan."""
        return self.follow_ups()[0]
