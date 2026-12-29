"""The gate in front of every source adapter: a source may be touched only while the owner's grant is current AND the operating system currently says it may be read.

`SourceAccess` is the `GrantSource` the policy engine consumes, so the existing policy stays the single decision point (grant, ceiling, expiry, restricted and deferred types); it adds
the one thing policy cannot know: the platform permission. The OS answer is asked for at every check, as positive, current evidence from the platform adapter; a stored consent, a flag
a caller passes, or an environment variable is never proof of it. When a permission that was once granted is positively reported lost, the grant is revoked (a new grant identity is
needed later) and what was derived from it is purged.

OS permission discovery on macOS (TCC) is NOT implemented here: `OSPermissionProvider` is the seam, `FakeOSPermissions` the deterministic CI stand-in.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from .designation import DesignationStore, StoreCorrupt
from .policy import PermissionRevoked, PolicyEngine
from .rules import Rules, load_rules

GRANTED, MISSING, UNKNOWN = "granted", "missing", "unknown"  # the 1.1 ConsentState.os_access values
# UC-L01: how Atlas handles the owner's data, as closed codes the Get Started screen explains in plain language. Part of every ConsentState.
GET_STARTED_EXPLANATION = {"local_processing": "on_device", "internet_use": "only_when_asked", "source_access": "per_source_grant"}
MAX_EVIDENCE_AGE = timedelta(seconds=30)


@dataclass(frozen=True)
class PermissionEvidence:
    """What the platform adapter observed: which source type, what it found, and when."""

    source_type: str
    state: str  # granted, missing (denied or revoked) or unknown (not yet decided, or could not be determined)
    observed_at: datetime


class OSPermissionProvider(Protocol):
    """Platform seam that reports the operating-system permission state for each source type."""

    def current(self, source_type: str) -> PermissionEvidence:
        """Return the platform's present, positive evidence of whether a source type may be read."""
        ...


class AccessCheck(Protocol):
    """What a source adapter asks before it starts, scans, indexes, searches or reads."""

    def permitted(self, source_type: str) -> bool:
        """Return True when the operating system currently allows reading the given source type."""
        ...

    def retain_granted(self, observed: Mapping[str, str]) -> set[str]:
        """The sources that still hold the grant they were read under."""
        ...


class FakeOSPermissions:
    """Deterministic stand-in for the platform provider in Linux CI. It starts with nothing decided (unknown), like a fresh install. NOT evidence of any macOS behaviour."""

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._state: dict[str, str] = {}
        self.fail = False  # the provider itself errors
        self.stale_by: timedelta | None = None  # the provider reports an observation this much older than now
        self.calls: list[str] = []

    def set(self, source_type: str, state: str) -> None:
        """Set the scripted permission state held for one source type."""
        self._state[source_type] = state

    def current(self, source_type: str) -> PermissionEvidence:
        """Return the scripted evidence for a source type and log that the check happened."""
        self.calls.append(source_type)
        if self.fail:
            raise OSError("provider unavailable")
        moment = self._clock() - (self.stale_by or timedelta(0))
        return PermissionEvidence(source_type, self._state.get(source_type, UNKNOWN), moment)


class AllowAll:
    """TEST ONLY: an access check that always permits. Production code must be given a SourceAccess; there is no default."""

    def permitted(self, source_type: str) -> bool:
        """Always report the source type as permitted, for tests that do not exercise denial."""
        return True

    def retain_granted(self, observed: Mapping[str, str]) -> set[str]:
        """Every source keeps its grant, for the same tests."""
        return set(observed)


class SourceAccess:
    """Grant source that combines the policy engine with the live operating-system permission check."""

    def __init__(
        self,
        designations: DesignationStore,
        provider: OSPermissionProvider,
        clock: Callable[[], datetime] | None = None,
        rules: Rules | None = None,
        max_age: timedelta = MAX_EVIDENCE_AGE,
        provider_backed: Iterable[str] = (),
    ) -> None:
        self._designations, self._provider, self._max_age = designations, provider, max_age
        self._provider_backed = frozenset(provider_backed)
        self._clock = clock or (lambda: datetime.now(UTC))
        resolved_rules = rules or load_rules()
        self._rules = resolved_rules
        self._policy = PolicyEngine(self, resolved_rules)
        self._account_sources = resolved_rules.account_bound_sources

    def provider_backed(self, source_type: str) -> bool:
        """Whether this Core has an explicitly configured live provider reader for the source."""
        return source_type in self._provider_backed

    def account_held(self, source: str) -> bool:
        # The Apple account-review hold was removed with the Mac app (MAC-DROP-01); no hold can be set, so it is never active.
        """Report that no account is held for the source type, so the source is not account-backed."""
        return False

    # -- the OS side ------------------------------------------------------------------------------------------------------------------------------
    def os_access(self, source_type: str) -> str:
        """granted only on fresh, positive evidence for exactly this source type. An error, stale or future-dated evidence, or evidence about another type is 'unknown'."""
        if self.account_held(source_type):
            return UNKNOWN
        if self._rules.is_restricted(
            source_type
        ):  # the owner's own restricted-domain stores (policy-rules.json) need no macOS permission; the owner's grant still gates them
            return GRANTED
        try:
            evidence = self._provider.current(source_type)
        except Exception:  # noqa: BLE001  (any provider failure is simply 'no evidence': fail closed)
            return UNKNOWN
        if self.account_held(source_type):
            return UNKNOWN
        age = self._clock() - evidence.observed_at
        if evidence.source_type != source_type or age > self._max_age or age < -self._max_age:
            return UNKNOWN
        return evidence.state if evidence.state in (GRANTED, MISSING) else UNKNOWN

    # -- GrantSource: what the policy engine reads ------------------------------------------------------------------------------------------------------
    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
        """Return the current grant records that cover a source type, or an empty list when policy cannot decide."""
        try:
            return self._grants_for(source_type)
        except StoreCorrupt:
            return []  # a record that cannot be trusted grants nothing

    def _grants_for(self, source_type: str) -> list[dict[str, Any]]:
        self._designations.sweep(self._clock())  # an expired grant is revoked, and its data purged, before anything else is judged
        if not self._designations.source_configured(source_type):
            return []  # the old grant is recorded but cannot authorize a removed reader
        grants = self._designations.grants_for(source_type)
        if all(g["revoked"] for g in grants):
            return grants
        if self._rules.is_consent_only(source_type) or source_type in self._provider_backed:
            return grants  # provider-backed readers use the provider sign-in plus this owner grant, not an OS file permission
        state = self.os_access(source_type)
        if state == GRANTED:
            self._designations.note_os_granted(source_type)
            return grants
        if state == MISSING and self._designations.os_was_granted(source_type):
            self._designations.revoke(source_type, "os_permission_lost")  # the platform took the permission back: the grant ends and its data goes
            return self._designations.grants_for(source_type)
        return [g for g in grants if g["revoked"]]  # not (yet) permitted by the platform: no effective grant, the owner's consent is kept

    # -- AccessCheck: what an adapter asks -----------------------------------------------------------------------------------------------------------------
    def permitted(self, source_type: str) -> bool:
        """True only if the policy engine allows the source type right now (owner grant current, ceiling, expiry) and the platform permission is currently evidenced."""
        if self._rules.is_consent_only(source_type):
            return False  # public web has no reader yet: a grant is recorded, but nothing may read or claim to search it (step 3 adds the reader)
        return self.grant_id(source_type) is not None

    def grant_id(self, source_type: str) -> str | None:
        """Return the identifier of the first grant that covers a source type, or None when none applies."""
        _, token = self._policy.decide([source_type], self._clock())
        return None if token is None else token.grants[source_type][0]

    def retain_granted(self, observed: Mapping[str, str]) -> set[str]:
        """Require current OS evidence, then reject grants changed during any of those permission checks."""
        checked = {source: grant for source, grant in observed.items() if self.grant_id(source) == grant}
        if not checked:
            return set()
        active = self._designations.active_grant_ids(self._clock())
        return {source for source, grant in checked.items() if active.get(source) == grant and not self.account_held(source)}

    def require(self, source_type: str) -> None:
        """Raise an error unless the source type is currently permitted."""
        if not self.permitted(source_type):
            raise PermissionRevoked([{"source_type": source_type, "reason_code": "grant_revoked"}])

    # -- the owner-facing state (the 1.1 ConsentState shape; not served) ------------------------------------------------------------------------------------
    def consent_state(self) -> dict[str, Any]:
        """Build the consent summary, including the operating-system access state of each designable source type."""
        types = self._designations.designable()
        # Observe losses during a status read without invoking an operating-system prompt.
        for source_type in types:
            self.grants_for(source_type)
        grants = self._designations.latest_grants(types)
        lost = {row["grant_id"] for row in self._designations.audit_log() if row["reason"] == "os_permission_lost"}
        latest = {row["source_type"]: row["grant_id"] for row in grants if row["revoked"] and row["grant_id"] in lost}
        sources = []
        for source_type in types:
            row = {"source_type": source_type, "os_access": self.os_access(source_type)}
            if source_type in latest:
                row["system_revocation_id"] = latest[source_type]
            sources.append(row)
        return {"grants": grants, "sources": sources, "explanation": dict(GET_STARTED_EXPLANATION)}
