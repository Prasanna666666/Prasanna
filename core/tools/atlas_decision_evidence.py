"""Resolve a deliberately selected, current answer citation into decision amounts.

This adapter calls only the existing signed owner citation read. It never searches, indexes,
reads paths, runs a model, saves data or follows instructions in a passage. The limited
grammar accepts explicitly labelled amounts only, not a generic currency/number guess.
An amount is what the checked source states; its future applicability is the owner's decision.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

from atlas_core.decision_workspace import CURRENCIES, MAX_QUANTITY, Evidence, Interval, Metric

TASK = re.compile(r"[A-Za-z0-9_-]{8,64}")
VERSION = re.compile(r"[a-f0-9]{64}")
INDEX = re.compile(r"0|[1-9][0-9]{0,3}")
REF = re.compile(r"cite\.([A-Za-z0-9_-]{8,64})\.(0|[1-9][0-9]{0,3})\.([a-f0-9]{64})\.(upfront|monthly|time)")
SOURCE_FIELD = re.compile(r"(upfront|monthly|time)[123]_source")
NUMBER = r"[0-9]{1,7}(?:\.[0-9]{1,2})?"
VALUE = rf"(?P<low>{NUMBER})(?:\s*\.\.\s*(?P<high>{NUMBER}))?"
MONEY = re.compile(rf"(?:(?P<before>[A-Z]{{3}})\s+{VALUE}|(?P<after_low>{NUMBER})(?:\s*\.\.\s*(?P<after_high>{NUMBER}))?\s+(?P<after>[A-Z]{{3}}))\.?")
HOURS = re.compile(rf"{VALUE}(?:\s+(?P<unit>hours?|h))?\.?", re.IGNORECASE)
LABELS: dict[str, Metric] = {
    "upfront cost": "upfront",
    "one-off cost": "upfront",
    "one-time cost": "upfront",
    "purchase price": "upfront",
    "monthly cost": "monthly",
    "monthly rent": "monthly",
    "monthly fee": "monthly",
    "monthly subscription": "monthly",
    "monthly time": "time",
    "hours per month": "time",
}
MAX_PASSAGE = 20_000
MAX_REFS = 9
CATALOGUE_FIELD = "citation_catalogue"
ADD_FIELD = "additional_citation"
REMOVE_FIELD = "remove_citation"
MAX_LINK = 512
CATALOGUE_REF = re.compile(r"([A-Za-z0-9_-]{8,64})\.(0|[1-9][0-9]{0,3})\.([a-f0-9]{64})")
MAX_CATALOGUE_LENGTH = MAX_REFS * 140
MAX_DATE = 64


class CitationReader(Protocol):
    """What the decision evidence needs from the Core: a way to read one citation."""

    def citation(self, task_id: str, index: int) -> dict[str, Any] | None:
        """Return one citation for a task and index, or None when it is not found."""
        ...


@dataclass(frozen=True)
class SelectedCitation:
    """A citation the user selected: its task, index and version."""

    task_id: str
    index: int
    version: str

    @classmethod
    def from_fields(cls, task_id: str, index: str, version: str) -> SelectedCitation | None:
        """Build a selection from text fields, or return None when any field is malformed."""
        if TASK.fullmatch(task_id) is None or INDEX.fullmatch(index) is None or VERSION.fullmatch(version) is None:
            return None
        return cls(task_id, int(index), version)

    def valid(self) -> bool:
        """Return True when the selection index and fields are well formed."""
        return type(self.index) is int and self.from_fields(self.task_id, str(self.index), self.version) is not None

    def key(self) -> str:
        """Return the selection as a dotted key string."""
        return f"{self.task_id}.{self.index}.{self.version}"

    def ref(self, metric: Metric) -> str:
        """Return the reference name for one metric of this citation."""
        return f"cite.{self.task_id}.{self.index}.{self.version}.{metric}"


@dataclass(frozen=True)
class Catalogue:
    """The evidence gathered for a decision, with a count of sources that could not be used."""

    evidence: tuple[Evidence, ...]
    unavailable: int = 0
    picked_keys: tuple[str, ...] = ()  # explicit selections survive even without a supported amount

    @property
    def notice(self) -> str:
        """Return the warning shown when a selected source cannot be used, or an empty string."""
        if self.unavailable:
            return "A selected source is unavailable, changed, or does not state a supported unambiguous amount. Review or explicitly remove the selected source. Enter your own assumptions for unsupported amounts."
        return ""


@dataclass(frozen=True)
class _Amount:
    label: str
    metric: Metric
    interval: Interval
    currency: str | None


def _bounds(low: str, high: str | None) -> Interval | None:
    a, b = int(Decimal(low) * 100), int(Decimal(high or low) * 100)
    return Interval(a, b) if a <= b <= MAX_QUANTITY else None


def _money(raw: str) -> tuple[Interval, str] | None:
    match = MONEY.fullmatch(raw)
    if match is None:
        return None
    if match["before"]:
        currency, low, high = match["before"], match["low"], match["high"]
    else:
        currency, low, high = match["after"], match["after_low"], match["after_high"]
    bounds = _bounds(low, high)
    return (bounds, currency) if bounds is not None and currency in CURRENCIES else None


def _parse(label: str, metric: Metric, raw: str) -> _Amount | None:
    if metric != "time":
        money = _money(raw)
        return _Amount(label, metric, money[0], money[1]) if money is not None else None
    match = HOURS.fullmatch(raw)
    if match is None or (label == "monthly time" and match["unit"] is None):
        return None
    bounds = _bounds(match["low"], match["high"])
    return _Amount(label, metric, bounds, None) if bounds is not None else None


def _amounts(text: str) -> tuple[tuple[_Amount, ...], int]:
    """One explicit, unambiguous amount per metric. A second distinct line or malformed label makes it unavailable."""
    seen: dict[Metric, set[_Amount | None]] = {}
    for line in text.splitlines():
        label, separator, raw = line.partition(":")
        label = label.strip().casefold()
        if not separator or label not in LABELS:
            continue
        metric = LABELS[label]
        seen.setdefault(metric, set()).add(_parse(label, metric, raw.strip()))
    valid = tuple(value for values in seen.values() if len(values) == 1 for value in values if value is not None)
    # A supported label that cannot be parsed, or labels for the same metric that disagree,
    # remain explicitly unavailable even when another metric in the citation is usable.
    return valid, max(int(not valid), len(seen) - len(valid))


def _checked(detail: Mapping[str, Any], selection: SelectedCitation) -> bool:
    version, evidence, why = detail.get("version"), detail.get("evidence"), detail.get("why")
    return (
        type(detail.get("citation_index")) is int
        and detail["citation_index"] == selection.index
        and isinstance(version, dict)
        and version.get("version_sha256") == selection.version
        and isinstance(evidence, dict)
        and evidence.get("version_sha256") == selection.version
        and isinstance(why, dict)
        and why.get("checked") is True
    )


def selected(link: CitationReader | None, citation: SelectedCitation | None) -> Catalogue:
    """Resolve one citation explicitly selected on an existing answer's source view."""
    if citation is None or not citation.valid():
        return Catalogue((), 1)
    keys = (citation.key(),)
    if link is None:
        return Catalogue((), 1, keys)
    detail = link.citation(citation.task_id, citation.index)
    if not isinstance(detail, dict) or not _checked(detail, citation):
        return Catalogue((), 1, keys)
    text = detail.get("text")
    if not isinstance(text, str) or not 0 < len(text) <= MAX_PASSAGE:
        return Catalogue((), 1, keys)
    date = detail["version"].get("dated")
    dated = date if isinstance(date, str) and len(date) <= MAX_DATE else "date not recorded"
    amounts, unavailable = _amounts(text)
    evidence = tuple(
        Evidence(
            citation.ref(amount.metric),
            f"Source states: {amount.label}",
            amount.metric,
            amount.interval,
            amount.currency,
            dated,
            citation.task_id,
            citation.index,
        )
        for amount in amounts
    )
    return Catalogue(evidence, unavailable, keys)


def catalogue_field(items: Sequence[Evidence]) -> str:
    """Carry selected citation identities, never amounts or unselected source locations."""
    keys = set()
    for item in items:
        match = REF.fullmatch(item.ref)
        if match is not None:
            keys.add(".".join(match.groups()[:3]))
    return ",".join(sorted(keys)) if len(keys) <= MAX_REFS else ""


def picked_link(raw: str) -> SelectedCitation | None:
    """Parse only the versioned Atlas source-view comparison link; never open a URL."""
    if not raw or len(raw) > MAX_LINK:
        return None
    try:
        parts = urlsplit(raw.strip())
        if parts.path != "/today/decision" or parts.fragment or parts.username or parts.password:
            return None
        if (parts.scheme or parts.netloc) and (parts.scheme not in ("http", "https") or parts.hostname not in ("127.0.0.1", "localhost", "::1")):
            return None
        query = parse_qs(parts.query, strict_parsing=True, max_num_fields=3)
    except ValueError:
        return None
    if set(query) != {"task", "n", "version"} or any(len(values) != 1 for values in query.values()):
        return None
    return SelectedCitation.from_fields(query["task"][0], query["n"][0], query["version"][0])


def _additional(raw: str) -> tuple[set[SelectedCitation], int]:
    if not raw.strip():
        return set(), 0
    pick = picked_link(raw)
    return ({pick}, 0) if pick is not None else (set(), 1)


def remove_from_fields(form: Mapping[str, str]) -> dict[str, str]:
    """Only an explicit removal button may drop a checked citation key and its option references."""
    kept = dict(form)
    raw, removed = kept.get(CATALOGUE_FIELD, ""), kept.pop(REMOVE_FIELD, "")
    keys = raw.split(",") if raw else []
    if not CATALOGUE_REF.fullmatch(removed) or removed not in keys or len(keys) > MAX_REFS or len(raw) > MAX_CATALOGUE_LENGTH:
        return kept
    kept[CATALOGUE_FIELD] = ",".join(key for key in keys if key != removed)
    for field, value in list(kept.items()):
        if SOURCE_FIELD.fullmatch(field) and value.startswith("cite." + removed + "."):
            kept[field] = ""  # a typed owner assumption remains; never carry an old source value automatically
    return kept


def from_fields(link: CitationReader | None, form: Mapping[str, str]) -> Catalogue:
    """Revalidate only explicit version-specific citation identities from this local editor.

    The catalogue retains all valid metrics from previously selected citations, including
    unchosen metrics, so later edits do not force the owner to restart the comparison.
    The opaque identifiers are not trusted as facts. Every source is read again on every
    submission; legacy direct selected field references are also supported.
    """
    refs = [(key, value) for key, value in form.items() if SOURCE_FIELD.fullmatch(key) and value]
    raw_catalogue = form.get(CATALOGUE_FIELD, "")
    if len(refs) > MAX_REFS or len(raw_catalogue) > MAX_CATALOGUE_LENGTH:
        return Catalogue((), 1)
    keys = raw_catalogue.split(",") if raw_catalogue else []
    if len(keys) > MAX_REFS:
        return Catalogue((), 1)
    additional, unavailable = _additional(form.get(ADD_FIELD, ""))
    picks: set[SelectedCitation] = set()
    for key in keys:
        match = CATALOGUE_REF.fullmatch(key)
        if match is None:
            unavailable += 1
        else:
            picks.add(SelectedCitation(match[1], int(match[2]), match[3]))
    requested: list[str] = []
    for key, ref in refs:
        match = REF.fullmatch(ref)
        if match is None or match[4] != key.split("_", 1)[0][:-1]:
            unavailable += 1
            continue
        picks.add(SelectedCitation(match[1], int(match[2]), match[3]))
        requested.append(ref)
    if len(picks) > MAX_REFS:
        return Catalogue((), 1)
    additional_fits = len(picks | additional) <= MAX_REFS
    unavailable += int(not additional_fits)
    picks |= additional if additional_fits else set()  # refuse only the additional link; keep the existing catalogue
    available: dict[str, Evidence] = {}
    for citation in sorted(picks, key=lambda pick: (pick.task_id, pick.index, pick.version)):
        checked = selected(link, citation)
        unavailable += checked.unavailable
        for item in checked.evidence:
            available[item.ref] = item
    if not unavailable:
        unavailable = sum(ref not in available for ref in requested)
    return Catalogue(tuple(available.values()), unavailable, tuple(sorted(pick.key() for pick in picks)))
