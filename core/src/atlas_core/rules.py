"""The policy and limits as data (policy-rules.json), not as lists in code."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

RULES_FILE = Path(__file__).with_name("policy-rules.json")


@dataclass(frozen=True)
class Rules:
    """The policy rules loaded from the rules file, with typed accessors for each setting."""

    raw: dict[str, Any]

    @property
    def version(self) -> str:
        """Return the policy version."""
        return str(self.raw["policy_version"])

    def rank(self, sensitivity: str) -> int:
        """Return the position of a sensitivity level in the sensitivity order."""
        return list(self.raw["sensitivity_order"]).index(sensitivity)

    def sensitivity_of(self, source_type: str) -> str | None:
        """Return the sensitivity level of a source type, or None when it is not listed."""
        entry = self.raw["source_types"].get(source_type)
        return None if entry is None else str(entry["sensitivity"])

    def holds(self, source_type: str) -> str:
        """What a source holds, in a few plain words for the planning model; empty for a name the policy does not describe."""
        return str(self.raw["source_types"].get(source_type, {}).get("holds", ""))

    @property
    def mail_index_source(self) -> str:
        """Return the source type used for the mail index."""
        return str(self.raw["mail_index_source"])

    @property
    def document_index_source(self) -> str:
        """Return the source type used for the document index."""
        return str(self.raw["document_index_source"])

    @property
    def account_bound_sources(self) -> frozenset[str]:
        """Return the source types that are bound to an account."""
        return frozenset(self.raw.get("account_bound_sources", ()))

    @property
    def connectable_sources(self) -> list[dict[str, Any]]:
        """Return the rows of GET /v1/sources, in order: id, title, the policy source type (or null) and the connector (or none)."""
        return [dict(row) for row in self.raw["connectable_sources"]]

    @property
    def photo_timeline_source(self) -> str:
        """Return the source type used for the photo timeline."""
        return str(self.raw["photo_timeline_source"])

    @property
    def cache_rebuild_sources(self) -> frozenset[str]:
        """Return the source types whose caches may be rebuilt."""
        return frozenset(self.raw.get("cache_rebuild_sources", ()))

    def is_restricted(self, source_type: str) -> bool:
        """Return whether a source type is listed as a restricted domain."""
        return source_type in self.raw["restricted_domains"]

    def is_consent_only(self, source_type: str) -> bool:
        """A source whose only permission is the owner's consent (no operating-system permission exists for it, e.g. public web)."""
        return bool(self.raw["source_types"].get(source_type, {}).get("consent_only", False))

    def grant_source(self, source_type: str) -> str:
        """Return the owner-grant source that authorizes this source type."""
        return str(self.raw["source_types"].get(source_type, {}).get("grant_source", source_type))

    def is_provider_backed(self, source_type: str) -> bool:
        """Return whether the source is read through an explicitly connected provider rather than an operating-system file permission."""
        return bool(self.raw["source_types"].get(source_type, {}).get("provider_backed", False))

    def deferred_to(self, source_type: str) -> str | None:
        """Return the decision a source type is deferred to, or None when it is not deferred."""
        decision = self.raw["deferred"].get(source_type)
        return None if decision is None else str(decision)

    def device_may_ask(self, requested: Sequence[str]) -> bool:
        """A paired (non-owner) device may put a task over only the sources the policy names for devices; anything else, Finance, Health and Photos included, is refused whatever the device signs."""
        allowed = set(self.raw["device_task_sources"])
        return all(s in allowed for s in requested)

    def limit(self, name: str) -> int:
        """Return the named limit from the rules."""
        return int(self.raw["limits"][name])

    @property
    def attachment_type(self) -> str:
        """Return the attachment type named in the disclosures."""
        return str(self.raw["disclosures"]["attachment_type"])

    def discloses_attachments(self, requested: Sequence[str]) -> bool:
        """Disclose when Mail was requested but the separately granted Mail Attachments source was not."""
        return self.attachment_type not in requested and any(t in self.raw["disclosures"]["attachments_not_searched_when_requested"] for t in requested)

    @property
    def measured_languages(self) -> frozenset[str]:
        """Return the set of measured languages, lower-cased."""
        return frozenset(str(x).lower() for x in self.raw["language"]["measured"])

    @property
    def low_confidence_below(self) -> float:
        """Return the confidence threshold below which language results are treated as low confidence."""
        return float(self.raw["language"]["low_confidence_below"])


@lru_cache(maxsize=1)
def load_rules(path: Path = RULES_FILE) -> Rules:
    """Load and parse the policy rules from the rules file."""
    return Rules(json.loads(path.read_text(encoding="utf-8")))
