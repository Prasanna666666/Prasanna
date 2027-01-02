"""The answer envelope: what was claimed, what supports it, what was not searched, and how far it can be trusted.

An answer is `verified` only if every citation resolves exactly and every figure and numeric date in it appears in the cited text. A citation that
fails replaces the answer with a plain refusal. Language support is never claimed beyond what was measured (G-019).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from kit.audit import EXPLICIT_MONEY_CODES, exact_figure_value, unproven_figures, unproven_marked_figures

from .contracts import validate
from .evidence import CitationError, SourceStore, check_citation, resolve_stored
from .rules import Rules, load_rules
from .values import LanguageIn
from .vocabulary import load as vocabulary_load

SAFE_TEXT = "I could not check this answer against your sources, so I am not giving it."
WITHHELD_TEXT = "This answer is no longer available because permission to one or more of the sources it was built from was revoked."
STOPPED_TEXT = "The task was stopped because permission to one or more sources changed after it had started. No answer was delivered."
NO_EVIDENCE_TEXT = "No usable source was found for this question, so no answer was produced."
NO_MODEL_TEXT = "Atlas has no AI model installed yet, so it cannot answer. Run the Atlas install line again to add one."
DENIED_TEXT = "Nothing was searched: Atlas is not allowed to search the kinds of source that were asked for."
# UC-L02: the denied answer says in plain words which source was not searched and why, from fixed text only (never a source's content).
_REASON_WORDS = {
    "no_grant": "you have not allowed Atlas to search {s} yet",
    "grant_expired": "your permission to search {s} has expired",
    "grant_revoked": "your permission to search {s} was withdrawn",
    "restricted_domain": "{s} can be searched only by a request made for that area",
    "deferred_decision": "searching {s} is not offered yet",
    "unknown_source_type": "that is not a kind of source Atlas knows",
}
DENIED_HINT = "You choose which sources Atlas may search in Get Started; nothing is scanned until you do."


def denied_text(not_searched: Sequence[dict[str, str]]) -> str:
    """The plain-language denied answer: one clause per source not searched, then how to allow one."""
    clauses = []
    for item in not_searched:
        entry = load_rules().raw["source_types"].get(item.get("source_type", ""), {})
        words = str(entry.get("label") or "that source")  # the plain name is policy data (policy-rules.json), not code
        clause = _REASON_WORDS.get(item.get("reason_code", ""), "Atlas is not allowed to search {s}").format(s=words)
        if clause not in clauses:
            clauses.append(clause)
    if not clauses:
        return DENIED_TEXT
    return f"Nothing was searched: {'; '.join(clauses)}. {DENIED_HINT}"


NUMERIC_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b")


# A figure as written in a cited passage: a whole number of 3+ digits, a decimal, or a grouped amount (1,250.00). A year or a numeric date is not a figure.
_FIGURE = re.compile(
    r"(?<![\w.,/+−€£₹$¥-])(?:(?P<sign>[+−-])?(?P<symbol>[€£₹$¥])[^\S\n]*)?"
    r"(?P<number>[+−-]?\d(?:[\d.,\u00a0\u202f\u2009']*\d)?)(?![\w/−-]|[.,]\d)"
)
_CLAUSE_END = re.compile(r"[;:!?\n()]|[.,](?![0-9])|，|(?<=\s)[–—](?=\s)")
_WORD = re.compile(r"[^\W\d_]+")
_FILLER = vocabulary_load("answer_filler", "frozenset")
_YEARLIKE = re.compile(r"(?:19|20)\d{2}")
_MIN_UNMARKED_DIGITS = 3
_MIN_CONFLICT_VALUES = 2
_MAX_CONFLICT_VALUES = 10
_MAX_CONFLICT_GROUPS = 20
_CURRENCY_SYMBOLS = {"€": "eur", "₹": "inr"}
_AMBIGUOUS_SYMBOLS = {"$": {"usd", "cad", "aud"}, "¥": {"jpy", "cny"}, "£": {"gbp"}}
_CURRENCY_UNITS = {**{code: code for code in EXPLICIT_MONEY_CODES}, "euro": "eur", "euros": "eur"}
_CURRENCY_PREFIX_CODE = re.compile(r"\b(" + "|".join(sorted(EXPLICIT_MONEY_CODES)) + r")[ \t\u00a0\u202f]*$", re.IGNORECASE)


_DECLARED_UNITS = vocabulary_load("answer_declared_units", "dict")
_EXACT_WIRE = re.compile(r"-?[0-9]{1,64}(?:\.[0-9]{1,32})?\Z")


# Only complete, narrow phrases. A general translation or guessed document identity is not evidence.
_SUBJECT_ALIASES = {
    ("totaalprijs",): ("total", "price"),
    ("prix", "total"): ("total", "price"),
    ("eindsaldo",): ("closing", "balance"),
    ("solde", "final"): ("closing", "balance"),
}
_PHRASE_FILLERS = vocabulary_load("answer_phrase_fillers", "frozenset")


_RECORD_REF = re.compile(
    r"\b(?P<kind>invoice|factuur|facture|order|bestelling|commande)\s+(?:(?:number|nr|no)\.?\s*|#\s*)?"
    r"(?P<ref>[a-z0-9][a-z0-9_/-]{1,39})",
    re.IGNORECASE,
)
_RECORD_WINDOW = 400
_RECORD_KINDS = {"invoice": "invoice", "factuur": "invoice", "facture": "invoice", "order": "order", "bestelling": "order", "commande": "order"}


def record_references(prefix: str) -> set[str]:
    """Return the record references cited in the text before a point, normalised for matching."""
    paragraph = prefix.rsplit("\n", 1)[-1][-_RECORD_WINDOW:]
    return {_RECORD_KINDS[m["kind"].casefold()] + ":" + m["ref"].casefold() for m in _RECORD_REF.finditer(paragraph) if any(c.isdecimal() for c in m["ref"])}


def _figure_subject(clause: str) -> tuple[str, ...]:
    words = tuple(word for word in _WORD.findall(unicodedata.normalize("NFC", clause).casefold()) if word not in _FILLER and word not in _PHRASE_FILLERS)
    for original, normalized in _SUBJECT_ALIASES.items():
        if words[-len(original) :] == original:
            # Retain surrounding subject identity where it was present: train vs. hotel, for example.
            return (*words[: -len(original)], *normalized)[-3:]
    return words[-3:]


def _figure_denomination(match: re.Match[str], suffix: str, code_prefix: re.Match[str] | None) -> tuple[str, bool] | None:
    after = _WORD.match(suffix)
    raw_unit = after.group(0) if after else ""
    normalized = "%" if suffix.startswith("%") else _CURRENCY_UNITS.get(raw_unit.lower()) or _DECLARED_UNITS.get(raw_unit)
    if code_prefix is not None:
        code = code_prefix[1].casefold()
        if normalized is not None and normalized != code:
            return None
        normalized = code
    trailing = suffix[:1]
    if (trailing in _CURRENCY_SYMBOLS or trailing in _AMBIGUOUS_SYMBOLS) and match["symbol"] and match["symbol"] != trailing:
        return None
    symbol = match["symbol"] or trailing
    if (ambiguous := _AMBIGUOUS_SYMBOLS.get(symbol)) and normalized not in ambiguous:
        return None
    if identified := _CURRENCY_SYMBOLS.get(symbol):
        if normalized is not None and normalized != identified:
            return None
        normalized = identified
    return normalized or raw_unit.lower(), normalized is not None


def _stated_figures(text: str, *, explicit_record: bool = False) -> list[tuple[tuple[str, ...], str, Decimal]]:
    """Compare same-clause subjects and denominations without guessing an ambiguous separator."""
    out = []
    for match in _FIGURE.finditer(text):
        written = match["number"]
        if match["sign"]:
            if written.startswith(("+", "−", "-")):
                continue
            written = match["sign"] + written
        digits = written.lstrip("+−-")
        suffix = text[match.end() :].lstrip(" \t\u00a0\u202f\u2009")  # never borrow a code from the next line
        prefix = text[: match.start()]
        code_prefix = _CURRENCY_PREFIX_CODE.search(prefix)
        denomination = _figure_denomination(match, suffix, code_prefix)
        if denomination is None:
            continue
        unit, identified = denomination
        if not identified and (_YEARLIKE.fullmatch(digits) or (digits.isdecimal() and len(digits) < _MIN_UNMARKED_DIGITS)):
            continue
        subject_prefix = prefix[: code_prefix.start()] if code_prefix is not None else prefix
        subjects = _figure_subject(_CLAUSE_END.split(subject_prefix)[-1])
        exact = exact_figure_value(written)
        refs = record_references(prefix)
        if not subjects or exact is None or len(refs) > 1 or (explicit_record and (not refs or not identified)):
            continue
        if _EXACT_WIRE.fullmatch(format(exact, "f")):
            out.append(((*subjects, *refs), unit, exact))
    return out


def _conflict_date(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _record_conflicting_figure(by_value: dict[Decimal, dict[str, Any]], value: Decimal, figure: dict[str, Any]) -> None:
    """Choose one representative citation per value, not one winning value or authoritative source."""
    previous = by_value.get(value)
    current_date = _conflict_date(figure.get("dated"))
    previous_date = _conflict_date(previous.get("dated")) if previous else None
    if previous is None or (current_date is not None and (previous_date is None or current_date > previous_date)):
        by_value[value] = figure


def _different_specialists(values: dict[str, set[Decimal]]) -> bool:
    return (
        len(values) >= _MIN_CONFLICT_VALUES and all(len(items) == 1 for items in values.values()) and len(set().union(*values.values())) >= _MIN_CONFLICT_VALUES
    )


def find_conflicts(citations: Sequence[dict[str, Any]], store: SourceStore, *, specialist_mode: bool = False) -> list[dict[str, Any]]:
    """The conflict groups shown (at most the contract limit). See find_conflict_groups for how many were left out."""
    return find_conflict_groups(citations, store, specialist_mode=specialist_mode)[0]


def find_conflict_groups(citations: Sequence[dict[str, Any]], store: SourceStore, *, specialist_mode: bool = False) -> tuple[list[dict[str, Any]], int]:  # noqa: PLR0912
    """UC-010: cited passages from DIFFERENT sources that state different figures for the same thing (same subject words, same unit). Each
    conflict lists every differing figure once, with the citation that states it, its source and, when known, that source's date, so the
    answer shows all of them and prefers none. If multiple citations report an identical value, prefer displaying the newest known version of that value's evidence. Citations that do not resolve are ignored here."""
    seen: dict[tuple[tuple[str, ...], str], dict[Decimal, dict[str, Any]]] = {}
    sources: dict[tuple[tuple[str, ...], str], set[str]] = {}
    specialist_values: dict[tuple[tuple[str, ...], str], dict[str, set[Decimal]]] = {}
    for position, citation in enumerate(citations):
        ref = citation["evidence"]
        stored = store.get(ref["source_id"])
        if stored is None or ref["source_type"] == load_rules().photo_timeline_source:  # two photos never contradict each other
            continue
        try:
            text = resolve_stored(ref, stored)
        except CitationError:
            continue
        for subject, unit, value in _stated_figures(text, explicit_record=specialist_mode):
            key = (subject, unit)
            sources.setdefault(key, set()).add(ref["source_id"])
            if specialist_mode:
                specialist_values.setdefault(key, {}).setdefault(ref["source_type"], set()).add(value)
            figure = {"citation": position, "exact_value": format(value, "f"), "source_id": ref["source_id"], "source_type": ref["source_type"]}
            legacy = float(value)
            if Decimal(str(legacy)) == value:
                figure["value"] = legacy  # only provide the legacy JSON number when it round trips
            if _conflict_date(stored.dated) is not None:
                figure["dated"] = stored.dated
            _record_conflicting_figure(seen.setdefault(key, {}), value, figure)
    conflicts: list[dict[str, Any]] = []
    for key in sorted(seen):
        if len(seen[key]) < _MIN_CONFLICT_VALUES or len(sources[key]) < _MIN_CONFLICT_VALUES:
            continue
        if specialist_mode and not _different_specialists(specialist_values[key]):
            continue  # identical conflicting results within both sources are not a difference between specialists
        figures = [seen[key][value] for value in sorted(seen[key])]
        if (
            len({figure["source_type"] for figure in figures}) == 1
            and load_rules().is_restricted(figures[0]["source_type"])
            and len({f.get("dated") for f in figures}) == len(figures)
        ):
            continue  # two months of spending, or two days of sleep, are two records and not a disagreement
        group: dict[str, Any] = {"figures": figures[:_MAX_CONFLICT_VALUES], "authority": "not_established"}
        if key[1] in _CURRENCY_UNITS.values():
            group["currency"] = key[1].upper()
        elif key[1] in {*_DECLARED_UNITS.values(), "%"}:
            group["unit"] = key[1]
        if len(figures) > _MAX_CONFLICT_VALUES:
            group["more_figures"] = len(figures) - _MAX_CONFLICT_VALUES
        conflicts.append(group)
    return conflicts[:_MAX_CONFLICT_GROUPS], max(0, len(conflicts) - _MAX_CONFLICT_GROUPS)  # the second value is the number of groups left out, never silent


def _language(info: LanguageIn, rules: Rules) -> tuple[dict[str, Any], list[str]]:
    out: dict[str, Any] = {k: v for k, v in (("detected", info.detected), ("requested", info.requested), ("confidence", info.confidence)) if v is not None}
    low = info.confidence is not None and info.confidence < rules.low_confidence_below
    if info.path_unsupported:
        out["support_status"], limits = "unsupported", ["language_unsupported"]
    elif low:
        out["support_status"], limits = "unsupported", ["low_confidence"]
    elif info.detected and info.detected.lower() in rules.measured_languages:
        out["support_status"], limits = "measured", []
    else:
        out["support_status"], limits = "unmeasured", ["language_unmeasured"]
    return out, limits


def _valid_exact_date(value: str) -> bool:
    """One real civil day without assuming the reader's locale or century."""
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    match = re.fullmatch(r"([0-9]{1,2})([./-])([0-9]{1,2})\2([0-9]{4})", value)
    if match is None:
        return False
    first, second, year = (int(match[i]) for i in (1, 3, 4))
    days = set()
    for month, day in ((first, second), (second, first)):
        try:
            days.add(date(year, month, day))
        except ValueError:
            continue
    return len(days) == 1


def _unproven_dates(draft: str, cited: Sequence[str]) -> list[str]:
    source_dates = {written for passage in cited for written in NUMERIC_DATE.findall(passage)}
    return sorted({written for written in NUMERIC_DATE.findall(draft) if written not in source_dates or not _valid_exact_date(written)})


def _record_segments(text: str) -> dict[str, list[str]]:
    """Only explicit record IDs; a line with no identifier cannot lend facts to another line."""
    found: dict[str, list[str]] = {}
    for line in text.splitlines():
        matches = [m for m in _RECORD_REF.finditer(line) if any(c.isdecimal() for c in m["ref"])]
        for position, match in enumerate(matches):
            key = _RECORD_KINDS[match["kind"].casefold()] + ":" + match["ref"].casefold()
            end = matches[position + 1].start() if position + 1 < len(matches) else len(line)
            prefix = _STATE_CLAUSE.split(line[: match.start()])[-1] if position == 0 else ""
            found.setdefault(key, []).append(prefix + " " + line[match.end() : end])
    return found


_RECORD_STATE = re.compile(
    r"(?<![\w-])(?P<negation>(?:not(?:\s+(?:fully|yet))?|never|no longer|isn[’']t|wasn[’']t|hasn[’']t|weren[’']t|hadn[’']t|niet|pas)\s+)?"
    r"(?P<state>partially paid|unpaid|paid|refunded|unshipped|shipped|undelivered|delivered|cancell?ed|onbetaald|betaald|"
    r"terugbetaald|verzonden|afgeleverd|geannuleerd|impay[ée]e?|pay[ée]e?|rembours[ée]e?|exp[ée]di[ée]e?|livr[ée]e?|annul[ée]e?)"
    r"(?![\w-])",
    re.IGNORECASE,
)
_STATE_SPELLINGS = vocabulary_load("answer_state_spellings", "dict")
_UNCERTAIN_STATE = re.compile(
    r"\b(?:if|whether|when|maybe|may|might|could|should|will|would|expected|estimated|scheduled|planned|pending|possibly|yet to be|"
    r"previously|formerly|unconfirmed|unknown|reported|claimed|no evidence|indien|mogelijk|verwacht|zal|misschien|peut[- ]être|prévu|sera|pourrait)\b",
    re.IGNORECASE,
)
_STATE_CLAUSE = re.compile(r"[;!?\n]|\.(?!\d)")


def _asserted_record_states(text: str, *, evidence: bool) -> set[str]:
    """Recognize narrow explicit statuses; a conditional or contradictory span cannot prove one."""
    out: set[str] = set()
    for clause in _STATE_CLAUSE.split(unicodedata.normalize("NFC", text)):
        matches = list(_RECORD_STATE.finditer(clause))
        if not matches or (evidence and _UNCERTAIN_STATE.search(clause)):
            continue
        for match in matches:
            tag = _STATE_SPELLINGS.get(match["state"].casefold())
            if tag is None:
                continue
            if match["negation"]:
                tag = tag.removesuffix("_yes") + "_no" if tag.endswith("_yes") else "not:" + tag
            out.add(tag)
    return out


_RECORD_DATE_LABELS = vocabulary_load("answer_record_date_labels", "dict")
_RECORD_DATE_PATTERN = re.compile(
    r"(?<!\w)(?P<label>"
    + "|".join(re.escape(label) for label in _RECORD_DATE_LABELS)
    + r")(?:\s*:\s*|\s+is\s+|\s+)(?P<value>"
    + NUMERIC_DATE.pattern
    + r")(?![\w-])",
    re.IGNORECASE,
)
_UNCERTAIN_DATE = re.compile(
    r"\b(?:if|maybe|might|could|would|expected|estimated|scheduled|planned|tentative|provisional|unconfirmed|unless|not|never|"
    r"indien|verwacht|voorlopig|gepland|geschat|niet|geen|estimation|estim[ée]e?|pr[ée]vu[e]?|provisoire|pourrait|pas|jamais)\b",
    re.IGNORECASE,
)


def _record_date_roles(span: str, *, evidence: bool = False) -> set[tuple[str, str]]:
    normalized = unicodedata.normalize("NFC", span).replace("'", "’")
    return {
        (_RECORD_DATE_LABELS[match["label"].casefold()], match["value"])
        for clause in _STATE_CLAUSE.split(normalized)
        if not evidence or not _UNCERTAIN_DATE.search(clause)
        for match in _RECORD_DATE_PATTERN.finditer(clause)
    }


def _consistent_record_dates(required: set[tuple[str, str]], found: list[set[tuple[str, str]]]) -> bool:
    required_roles = {role for role, _ in required}
    return all((role, value) in required for seen in found for role, value in seen if role in required_roles)


def _record_claim_supported(claim: str, spans: Sequence[str]) -> bool:
    requested = _asserted_record_states(claim, evidence=False)
    observed = [_asserted_record_states(span, evidence=True) for span in spans]
    if requested and (len(requested) != 1 or any(states and states != requested for states in observed)):
        return False  # do not pick a winning status when cited records disagree
    dates = _record_date_roles(claim)
    cited_dates = [_record_date_roles(span, evidence=True) for span in spans]
    if not _consistent_record_dates(dates, cited_dates):
        return False
    return any(
        (not requested or states == requested)
        and dates.issubset(seen_dates)
        and not (unproven_figures(claim, [span]) or unproven_marked_figures(claim, [span]) or _unproven_dates(claim, [span]))
        for span, states, seen_dates in zip(spans, observed, cited_dates, strict=True)
    )


_UNPAID = re.compile(r"\b(?:unpaid|not\s+paid|isn['’]t\s+paid|wasn['’]t\s+paid|never\s+paid)\b", re.IGNORECASE)
_PAID = re.compile(r"\bpaid\b", re.IGNORECASE)


def _payment_status(text: str) -> set[str]:
    """The payment status a text asserts: 'paid', 'unpaid', or both. Narrow by design: English paid/unpaid only."""
    found = set()
    if _UNPAID.search(text):
        found.add("unpaid")
    if _PAID.search(_UNPAID.sub(" ", text)):
        found.add("paid")
    return found


def _status_contradicts(draft: str, cited: Sequence[str]) -> bool:
    """A status claim (paid or unpaid) that the cited passages assert the opposite of. Not a general claim checker."""
    claimed = _payment_status(draft)
    if not claimed:
        return False
    sourced = set().union(*(_payment_status(passage) for passage in cited)) if cited else set()
    return bool(sourced) and claimed.isdisjoint(sourced)


def _reference_attributions_supported(draft: str, cited: Sequence[str]) -> bool:
    """A same-valued amount or date from a different named record cannot confirm this claim."""
    claims = _record_segments(draft)
    if not claims:
        return True
    evidence: dict[str, list[str]] = {}
    for passage in cited:
        for record, spans in _record_segments(passage).items():
            evidence.setdefault(record, []).extend(spans)
    return all(_record_claim_supported(claim, evidence.get(record, ())) for record, attribution in claims.items() for claim in attribution)


_CLAIM_TERMINATOR = re.compile(r"[!?;。！？\n]|\.(?!\d)")
_CLAIM_LINK = re.compile(r"\b(?:and|but|however|although|while|en|maar|et|mais|pourtant)\b|,(?![0-9])|，|(?<=\s)[–—](?=\s)")
_CLAIM_TOKEN = re.compile(r"[^\W_]+(?:[’'][^\W_]+)?", re.UNICODE)
_STRUCTURAL_WORDS = vocabulary_load("answer_structural_words", "frozenset")
_CLAIM_QUALIFIERS = re.compile(
    r"\b(?:not|never|no longer|didn['’]t|isn['’]t|wasn['’]t|cannot|could not|if|unless|alleged|reportedly|"
    r"may|might|could|would|expected|proposed|planned|niet|geen|jamais|pas|peut-être|pourrait)\b",
    re.IGNORECASE,
)


def _qualitative_tokens(text: str) -> tuple[str, ...]:
    return tuple(word for word in _CLAIM_TOKEN.findall(text) if word not in _STRUCTURAL_WORDS)


def _has_exact_phrase(needle: tuple[str, ...], haystack: tuple[str, ...]) -> bool:
    return any(haystack[offset : offset + len(needle)] == needle for offset in range(len(haystack) - len(needle) + 1))


_NUMERIC_SYNTAX = vocabulary_load("answer_numeric_syntax", "frozenset")
_NUMBER_TOKEN = re.compile(r"\d+(?:[.,]\d+)*")


def _typed_record_clause(clause: str) -> bool:
    if len(_record_segments(clause)) != 1 or not (_asserted_record_states(clause, evidence=False) or _record_date_roles(clause)):
        return False
    bare = _RECORD_REF.sub("", clause)
    bare = _RECORD_DATE_PATTERN.sub("", bare.replace("'", "’"))
    bare = _RECORD_STATE.sub("", bare)
    return not _qualitative_tokens(bare)


def _numeric_subject_supported(clause: str, cited: list[str]) -> bool:
    """Known typed record roles are independently checked; otherwise keep the stated subject tied to source prose."""
    if _typed_record_clause(clause):
        return True

    def number_terms(text: str) -> set[Decimal | str]:
        result: set[Decimal | str] = set()
        for written in _NUMBER_TOKEN.findall(text):
            value = exact_figure_value(written)
            result.add(written if value is None else value)
        return result

    filler = _NUMERIC_SYNTAX | _CURRENCY_UNITS.keys()
    terms = set(_qualitative_tokens(_NUMBER_TOKEN.sub("", clause))) - filler
    figures = number_terms(clause)
    qualified = bool(_CLAIM_QUALIFIERS.search(clause))
    return any(
        terms <= set(_qualitative_tokens(_NUMBER_TOKEN.sub("", source)))
        and figures <= number_terms(source)
        and qualified == bool(_CLAIM_QUALIFIERS.search(source))
        for source in cited
    )


def _comparable_money(clause: str) -> tuple[str, Decimal] | None:
    stated = {(unit, amount) for _, unit, amount in _stated_figures(clause) if unit in _CURRENCY_UNITS.values()}
    return next(iter(stated)) if len(stated) == 1 else None


_COMPARISON_TERMS = 2


def _current_typed_records(citations: Sequence[dict[str, Any]], store: SourceStore) -> list[str]:
    record_types = load_rules().raw["records"]
    result = []
    seen: set[tuple[str, str]] = set()
    for citation in citations:
        ref = citation["evidence"]
        key = (ref["source_id"], ref["version_sha256"])
        if ref["source_type"] not in record_types or key in seen:
            continue
        seen.add(key)
        source = store.get(ref["source_id"])
        if source is not None and source.source_type == ref["source_type"] and source.version_sha256 == ref["version_sha256"]:
            result.append(source.text.casefold())
    return result


def _typed_money_marks(citations: Sequence[dict[str, Any]], store: SourceStore) -> list[str]:
    """The trusted record renderer puts amount and currency on separate, typed lines."""
    money = {kind for kind, schema in load_rules().raw["records"].items() if schema.get("money")}
    selected = [citation for citation in citations if citation["evidence"]["source_type"] in money]
    marks = []
    for rendered in _current_typed_records(selected, store):
        amounts = re.findall(r"^amount: (-?[0-9]+\.[0-9]{2,6})$", rendered, re.MULTILINE)
        codes = re.findall(r"^currency: ([a-z]{3})$", rendered, re.MULTILINE)
        if len(amounts) == len(codes) == 1 and codes[0] in _CURRENCY_UNITS.values():
            marks.append(f"{amounts[0]} {codes[0]}")
    return marks


def _claim_clauses(text: str) -> list[str]:
    """The normalised, case-folded clauses of a text, split at claim terminators."""
    return _CLAIM_TERMINATOR.split(unicodedata.normalize("NFC", text).casefold())


def _draft_parts(draft: str) -> list[str]:
    """The draft's clauses in order, each clause with a number split further at its numeric links."""
    parts: list[str] = []
    for clause in _claim_clauses(draft):
        parts.extend(_CLAIM_LINK.split(clause) if any(char.isdecimal() for char in clause) else [clause])
    return parts


def _draft_parts_supported(parts: list[str], pieces: list[str], asserted: list[tuple[str, ...]], numeric_sources: list[str]) -> bool:
    """Every numeric part of the draft matches a cited figure, and every other part is asserted by a cited clause or is a qualified statement."""
    recent_numeric: list[tuple[str, Decimal]] = []
    for part in parts:
        words = _qualitative_tokens(part)
        if not words:
            continue
        if any(char.isdecimal() for char in part):
            if not _numeric_subject_supported(part, numeric_sources):
                return False
            comparison = _comparable_money(part)
            recent_numeric = [*recent_numeric, comparison][-_COMPARISON_TERMS:] if comparison else []
            continue
        if words in {("they", "differ"), ("these", "amounts", "differ")} and len(recent_numeric) == _COMPARISON_TERMS:
            left, right = recent_numeric
            if left[0] == right[0] and left[1] != right[1]:
                recent_numeric.clear()
                continue
        recent_numeric.clear()
        if _CLAIM_QUALIFIERS.search(part):
            if not any(words == _qualitative_tokens(piece) for piece in pieces):
                return False
        elif not any(_has_exact_phrase(words, source) for source in asserted):
            return False
    return True


def _qualitative_claims_supported(draft: str, cited: Sequence[str], citations: Sequence[dict[str, Any]], store: SourceStore) -> bool:
    """A real citation is not proof of an unrelated statement in the same answer."""
    if not cited:
        return True
    pieces = [clause for passage in cited for clause in _claim_clauses(passage)]
    asserted = [_qualitative_tokens(clause) for clause in pieces if not _CLAIM_QUALIFIERS.search(clause)]
    # Only the Core's typed record store uses fields split over lines. An
    # arbitrary document cannot join separately attributed facts this way.
    numeric_sources = [part for clause in pieces for part in _CLAIM_LINK.split(clause)]
    if any(char.isdecimal() for char in draft):
        numeric_sources.extend(_current_typed_records(citations, store))
    return _draft_parts_supported(_draft_parts(draft), pieces, asserted, numeric_sources)


def _check_citations(citations: Sequence[dict[str, Any]], store: SourceStore, retrieved: Sequence[dict[str, Any]]) -> tuple[list[str], list[int]]:
    texts: list[str] = []
    failed: list[int] = []
    for position, citation in enumerate(citations):
        try:
            if citation["evidence"] not in retrieved:
                raise CitationError("not_retrieved")  # a model may cite only what it was given
            texts.append(check_citation(citation, store))
        except CitationError:
            failed.append(position)
    return texts, failed


def _status(failed: list[int], citations: Sequence[Any], figures: list[float], dates: list[str], support: str, *, attribution_supported: bool) -> str:
    if failed:
        return "failed"
    if not citations:
        return "unverified"
    if figures or dates or support == "unsupported" or not attribution_supported:
        return "partially_verified"
    return "verified"


@dataclass(frozen=True)
class AnswerInput:
    """Input to answer building: the task ID, the draft text, its citations and the retrieved sources."""

    task_id: str
    draft: str
    citations: Sequence[dict[str, Any]]
    requested: Sequence[str]
    denied: Sequence[dict[str, str]]
    retrieved: Sequence[dict[str, Any]] = ()
    truncated: bool = False
    partial: bool = False
    language: LanguageIn = field(default_factory=LanguageIn)
    excluded_sensitive: int = 0  # retrieved items left out because they were more sensitive than the grant covers
    reply: bool = False  # the draft is the model talking, not stating a record: `plain_reply` or `says_not_found` held when it was written
    computed: bool = False  # the draft was written by code from the ledger: its citations are checked, its figures and sums are the code's own


_RESTRICTED_WITHHELD = "I couldn’t confirm that. Check it here:"


_ABOUT_OWNER = re.compile(
    r"\byou(?:['’](?:re|ve)| are| have| had| were| owe| paid| spent| earn)\b|\byour\b.*\b(?:is|are|was|were|has|have|costs?|renews?|expires?)\b", re.IGNORECASE
)
_SUPPOSES = re.compile(
    r"\b(?:if|when|whenever|whether|unless|suppose)\b[^.!?]*\byou", re.IGNORECASE
)  # "if you are baking for eight" states nothing about the owner
_FIRST_PERSON = re.compile(r"\bI\b")
_NOT_FOUND = re.compile(r"\b(?:not|no|nothing|never|cannot|\w+n['’]t)\b", re.IGNORECASE)


def plain_reply(draft: str, known: Sequence[str]) -> bool:
    """Whether a reply written without any of the owner's records can be shown: it says nothing about the owner as a fact, and every figure in it
    stands in `known` (the owner's own question and the public text that was looked up)."""
    if not draft.strip() or draft.lstrip()[0] in "{[":
        return False
    held = {figure for text in known for figure in _NUMBER_TOKEN.findall(text)}
    if not set(_NUMBER_TOKEN.findall(draft)) <= held:
        return False
    return not any(_ABOUT_OWNER.search(part) and not _NOT_FOUND.search(part) and not part.rstrip().endswith("?") for part in _spoken(draft))


def talk_reply(draft: str, known: Sequence[str]) -> bool:
    """Whether the model's own answer to a message that needs no record can be shown. What it knows about the world, figures included, is its own to say.
    A sentence that states something about the owner may only use figures from `known` (their question, saved facts and this chat)."""
    if not draft.strip() or draft.lstrip()[0] in "{[":
        return False
    held = {figure for text in known for figure in _NUMBER_TOKEN.findall(text)}
    return not any(_ABOUT_OWNER.search(part) and not _SUPPOSES.search(part) and not set(_NUMBER_TOKEN.findall(part)) <= held for part in _spoken(draft))


def says_not_found(draft: str, question: str) -> bool:
    """Whether an uncited draft only says, in the model's own words, that the records do not hold the answer."""
    stated = [part for part in _spoken(draft) if not part.rstrip().endswith("?")]
    return bool(stated) and plain_reply(draft, [question]) and all(_FIRST_PERSON.search(part) and _NOT_FOUND.search(part) for part in stated)


def _spoken(draft: str) -> list[str]:
    return [part for part in re.split(r"(?<=[.!?])\s+|\n+", draft.strip()) if part.strip()]


_SHARED_WORDS = 2  # a sentence and a source clause sharing this many words speak of the same thing


_PERIOD = re.compile(r"\b(?:per|a|an|each|every)\s+(day|week|month|year)\b|\b(daily|weekly|monthly|yearly|annual|annually|annum)\b", re.IGNORECASE)
_PERIOD_OF = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year", "annual": "year", "annually": "year", "annum": "year"}


_MONTH_FIRST = re.compile(r"\b([^\W\d_]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?, (\d{4})\b")  # "January 14, 2027": its comma ends no clause
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTH_NAME = "|".join(f"{name[:3].capitalize()}(?:{name[3:]})?" for name in _MONTHS)
_DAY_MONTH = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?({_MONTH_NAME})\b\.?(?: (\d{{4}})\b)?")
_MONTH_DAY = re.compile(rf"\b({_MONTH_NAME})\.? (\d{{1,2}})(?:st|nd|rd|th)?\b(?!\d)")
# fmt: off
_ONLY_WHEN = frozenset((  # words that say when something is, not what it is
    "begin", "begins", "beginning", "start", "starts", "starting", "end", "ends", "ending", "last", "lasts", "lasting", "until", "till",
    "conclude", "concludes", "concluding", "finish", "finishes", "finishing", "run", "runs", "running", "schedule", "scheduled", "date", "dates", "day",
    "days", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "then", "finally", "which", "that", "it", "this",
    "there", "on", "in", "at", "to", "from", "by", "the", "is", "are", "will", "and",
))
# fmt: on
_ONLY_A_PRICE = frozenset(
    [
        "cost",
        "costs",
        "costing",
        "price",
        "priced",
        "pay",
        "payment",
        "payments",
        "paid",
        "paying",
        "pays",
        "amount",
        "amounts",
        "comes",
        "total",
        "totals",
        "charge",
        "charged",
        "fee",
        "premium",
    ]
)


def _one_date(text: str) -> str:
    """The text with each written date in the one form the records use, so "May 2nd, 2027" and "2 May 2027" are proven by 2027-05-02 and by no other month."""

    def dated(day: str, month: str, year: str | None) -> str:
        number = next(at for at, name in enumerate(_MONTHS, 1) if name.startswith(month.casefold()))
        return f"{year + '-' if year else ''}{number:02d}-{int(day):02d}"

    text = _DAY_MONTH.sub(lambda found: dated(found[1], found[2], found[3]), _MONTH_FIRST.sub(r"\2 \1 \3", text))
    return _MONTH_DAY.sub(lambda found: dated(found[2], found[1], None), text)


def _periods(text: str) -> set[str]:
    named = (one or other for one, other in _PERIOD.findall(text))
    return {_PERIOD_OF.get(name.casefold(), name.casefold()) for name in named}


def _settled(cited: Sequence[str]) -> Callable[[str], str]:
    """Leaves out the words that a cited saved record holds as the whole value of a field: there they are the record's own fact and never a doubt."""
    values = {value.casefold() for passage in cited if _STORED_RECORD.match(passage) for value in _ONE_WORD_FIELD.findall(passage)}
    doubts = sorted(value for value in values if _CLAIM_QUALIFIERS.fullmatch(value))
    if not doubts:
        return lambda text: text
    pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, doubts)) + r")\b", re.IGNORECASE)
    return lambda text: pattern.sub("", text)


def _faithful(draft: str, cited: Sequence[str], citations: Sequence[dict[str, Any]], store: SourceStore) -> bool:
    """Whether a draft in the model's own words keeps the facts of its cited text. The wording is the model's; the facts are not:
    each figure and date stands in a cited clause about the same subject, and a sentence never turns a cited "not" or "may" into a plain
    statement, or the reverse."""
    if not cited or not _reference_attributions_supported(draft, list(cited)) or _status_contradicts(draft, list(cited)):
        return False
    settled = _settled(cited)  # what a saved record states as its own field is a fact, whichever word it is
    draft, cited = settled(draft), [settled(passage) for passage in cited]
    cited = [_one_date(passage) for passage in cited]
    pieces = [part for passage in cited for clause in _claim_clauses(passage) for part in _CLAIM_LINK.split(clause)]
    pieces.extend(settled(record) for record in _current_typed_records(citations, store))
    filler = _NUMERIC_SYNTAX | _CURRENCY_UNITS.keys()

    def subject(text: str) -> set[str]:
        return set(_qualitative_tokens(_NUMBER_TOKEN.sub("", text.casefold()))) - filler

    def figures(text: str) -> set[Decimal | str]:
        found = ((written, exact_figure_value(written)) for written in _NUMBER_TOKEN.findall(text))
        return {written if value is None else value for written, value in found}

    sources = [(subject(piece), figures(piece), bool(_CLAIM_QUALIFIERS.search(piece))) for piece in pieces]
    spoken_of: set[str] = set()
    for part in _draft_parts(_one_date(draft)):
        words, stated, qualified = subject(part), figures(part), bool(_CLAIM_QUALIFIERS.search(part))
        if stated:
            # "…and costs EUR 342 a year" names no subject of its own: it speaks of what came before, so the passage holding the figure must be about that
            told = not words - _ONLY_A_PRICE - _ONLY_WHEN and any(
                spoken_of & subject(passage)
                and any(stated <= figures(clause) for clause in ([passage] if _STORED_RECORD.match(passage) else _claim_clauses(passage)))
                for passage in cited
            )
            named = words - _ONLY_A_PRICE or words  # "payment" alone does not say whose: a flight is not proven by a rent payment
            if not told and not any(named & about and stated <= held and qualified == limited for about, held, limited in sources):
                return False
            if told:
                words = words | spoken_of
            stated_periods = _periods(part)  # one payment is not "a year": a period needs a cited clause on the same subject that says it
            said = {
                period for piece, (about, held, _limited) in zip(pieces, sources, strict=True) if words & about or stated <= held for period in _periods(piece)
            }
            if stated_periods - said:
                return False
            spoken_of |= words
            continue
        spoken_of |= words
        near = [limited for about, _held, limited in sources if len(words & about) >= _SHARED_WORDS]
        if near and qualified not in near:
            return False
    return True


_ONE_WORD_FIELD = re.compile(r"^[a-z_]+: ([^\W\d_]+)$", re.MULTILINE)
_STORED_RECORD = re.compile(r"(?:[A-Z][^\n:]{0,60}\n)?[a-z_]+: .*\n[a-z_]+: ")  # "Trip" or another name for its kind may stand above the fields


def with_missing_citations(draft: str, citations: Sequence[dict[str, Any]], passages: Sequence[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    """The model's citations, and the exact line behind each stated figure it did not cite, when a passage it was given holds one about the same
    subject. Nothing is added for a figure no passage holds; the checks still decide what is shown."""
    filler = _NUMERIC_SYNTAX | _CURRENCY_UNITS.keys()

    def facts(text: str) -> tuple[set[str], set[Decimal | str]]:
        text = _one_date(text).casefold()
        found = ((written, exact_figure_value(written)) for written in _NUMBER_TOKEN.findall(text))
        return set(_qualitative_tokens(_NUMBER_TOKEN.sub("", text))) - filler, {written if value is None else value for written, value in found}

    held = [facts(str(citation.get("quote") or "")) for citation in citations]
    lines = [
        (passage, line.strip(), *facts(line))
        for passage in passages
        for text in (str(passage.get("text") or ""),)
        for line in ([text] if _STORED_RECORD.match(text) else text.splitlines())  # a stored record is one fact: its amount means nothing without its name
        if line.strip()
    ]
    added: list[dict[str, Any]] = []
    spoken_of: set[str] = set()
    for part in _draft_parts(_one_date(draft)):
        words, stated = facts(part)
        if stated and not words - _ONLY_A_PRICE - _ONLY_WHEN:
            words = words | spoken_of  # "…which begins on May 2nd" names no subject of its own: it speaks of what came before
        spoken_of |= words
        if not stated or any(stated <= figures for _about, figures in held):
            continue
        near = [(len(words & about), passage, line, about, figures) for passage, line, about, figures in lines if stated <= figures and words & about]
        if near:
            _shared, passage, line, about, figures = max(near, key=lambda item: item[0])
            added.append({"evidence": passage["evidence"], "quote": line})
            held.append((about, figures))
    return (*citations, *added)


def _withhold_unverified_restricted(envelope: dict[str, Any], *, faithful: bool = False, reply: bool = False) -> dict[str, Any]:
    """Never publish a Finance or Health draft whose figures, dates or facts are unproven, or echo invented figures as diagnostics. A draft that is
    faithful to its cited text is published in the model's own words, with the status that says its wording was not matched word for word."""
    proof = envelope["verification"]
    status = proof["status"]
    if status == "failed" or envelope["answer"] in {NO_EVIDENCE_TEXT, NO_MODEL_TEXT, _RESTRICTED_WITHHELD}:
        return envelope
    if reply and not envelope["citations"]:
        return envelope  # the model talking: no record is stated, and the status already says nothing was verified
    if status == "verified" and not proof["unproven_figures"] and not proof["unproven_dates"] and "partial_work" not in envelope["limitations"]:
        return envelope
    if faithful and status == "partially_verified" and not proof["unproven_figures"] and not proof["unproven_dates"]:
        return envelope
    limitations = [flag for flag in envelope["limitations"] if flag not in {"figures_unproven", "dates_unproven"}]
    return {
        **envelope,
        "answer": _RESTRICTED_WITHHELD,
        "verification": {**proof, "status": "partially_verified" if status == "verified" else status, "unproven_figures": [], "unproven_dates": []},
        "limitations": list(dict.fromkeys([*limitations, "partial_work"])),
    }


def _attribution_supported(item: AnswerInput, cited: list[str], checked_citations: Sequence[dict[str, Any]], store: SourceStore, status_mismatch: bool) -> bool:
    """True when every reference, every qualitative claim is supported by the cited sources, and no status claim is contradicted."""
    return (
        _reference_attributions_supported(item.draft, cited)
        and _qualitative_claims_supported(item.draft, cited, checked_citations, store)
        and not status_mismatch
    )


def _not_searched(item: AnswerInput, rules: Rules) -> tuple[list[dict[str, Any]], bool]:
    """The source types that were denied or not searched, and whether attachments are disclosed as not searched."""
    not_searched = [dict(d) for d in item.denied]
    disclose = rules.discloses_attachments(item.requested)
    if disclose and all(n["source_type"] != rules.attachment_type for n in not_searched):
        not_searched.append({"source_type": rules.attachment_type, "reason_code": "deferred_decision"})  # attachment contents are not searched until G-O18
    return not_searched, disclose


def _envelope_limits(
    item: AnswerInput,
    language_limits: list[str],
    disclose: bool,
    figures: list[str],
    dates: list[str],
    status_mismatch: bool,
    attribution_supported: bool,
) -> list[str]:
    """The limitation flags the owner sees with the answer, in the order they were decided."""
    limits = [*language_limits, *(["attachments_not_searched"] if disclose else [])]
    limits += ["source_type_not_searched"] if item.denied else []
    limits += ["figures_unproven"] if figures else []
    limits += ["status_unproven"] if status_mismatch else []
    limits += ["dates_unproven"] if dates else []
    limits += ["context_truncated"] if item.truncated else []
    limits += ["partial_work"] if item.partial or not attribution_supported else []
    limits += ["sensitive_items_excluded"] if item.excluded_sensitive else []
    return limits


# "14.27 EUR (1)": some models point at their source with a number in brackets. The sources are shown beside the answer, so the mark is
# dropped before anything is checked, where it would pass for a second amount.
_SOURCE_MARK = re.compile(r"(\d[ \t\u00a0]*(?:€|EUR\b|euros?\b))[ \t\u00a0]*\(\d{1,2}\)(?![ \t]*(?:€|EUR\b|euros?\b))", re.IGNORECASE)


def build_envelope(item: AnswerInput, store: SourceStore, rules: Rules | None = None) -> dict[str, Any]:
    """Check the draft answer citations and wrap the answer with its evidence into a response envelope."""
    rules = rules or load_rules()
    item = replace(item, draft=_SOURCE_MARK.sub(r"\1", item.draft))
    cited, failed = _check_citations(item.citations, store, item.retrieved)
    checked_citations = () if failed else item.citations
    figures = sorted(
        set(unproven_figures(item.draft, cited or [""])) | set(unproven_marked_figures(item.draft, cited + _typed_money_marks(checked_citations, store)))
    )
    dates = _unproven_dates(item.draft, cited)
    status_mismatch = _status_contradicts(item.draft, cited)  # audit finding 17: a paid/unpaid claim the source contradicts is named, not silently delivered
    attribution_supported = _attribution_supported(item, cited, checked_citations, store, status_mismatch)
    if item.computed:
        figures, dates, status_mismatch, attribution_supported = [], [], False, True
    language, language_limits = _language(item.language, rules)
    not_searched, disclose = _not_searched(item, rules)
    limits = _envelope_limits(item, language_limits, disclose, figures, dates, status_mismatch, attribution_supported)
    status = _status(failed, item.citations, figures, dates, language["support_status"], attribution_supported=attribution_supported)
    envelope = {
        "task_id": item.task_id,
        "answer": SAFE_TEXT if failed else item.draft,
        "citations": list(item.citations),
        "verification": {"status": status, "unproven_figures": figures, "unproven_dates": dates, "citation_failures": failed},
        "language": language,
        "limitations": list(dict.fromkeys(limits)),
        "not_searched": not_searched,
    }
    if not item.computed and any(rules.is_restricted(source) for source in item.requested):
        faithful = not failed and not item.partial and _faithful(item.draft, cited, checked_citations, store)
        envelope = _withhold_unverified_restricted(envelope, faithful=faithful, reply=item.reply)
    validate("AnswerEnvelope", envelope)
    return envelope


def keeps_facts(draft: str, citations: Sequence[dict[str, Any]], store: SourceStore) -> bool:
    """Whether a finished answer, in whatever words, still says only what its checked citations say."""
    cited, failed = _check_citations(citations, store, [citation["evidence"] for citation in citations])
    return not failed and _faithful(draft, cited, citations, store)


def holds(envelope: dict[str, Any]) -> bool:
    """Whether the owner would be shown the model's answer, and not the sentence that takes its place."""
    return envelope["answer"] not in {SAFE_TEXT, _RESTRICTED_WITHHELD}


_SENTENCE_END = re.compile(r"((?<=[.!?])[ \t]+(?=[^\W\d_]|[\"“‘*])|\n+)")
MIN_KEPT = 0.5  # with less than half of its sentences standing, an answer is written again and not cut down


def standing(draft: str, stands: Callable[[str], bool], *, last: bool = False) -> str | None:
    """The draft without the sentences that do not stand on their own evidence, or None when too little is left to be the answer. On the `last` try a
    single sentence with a proven figure or date is answer enough: the owner is told what is certain and not that nothing is."""
    pieces = _SENTENCE_END.split(draft)
    said = [(sentence, gap) for sentence, gap in zip(pieces[::2], [*pieces[1::2], ""], strict=True) if sentence.strip()]
    kept = [(sentence, gap) for sentence, gap in said if stands(sentence)]
    while kept and kept[-1][0].rstrip().endswith(":"):  # a heading with nothing left under it
        kept.pop()
    if not kept or (len(kept) < MIN_KEPT * len(said) and not (last and any(_NUMBER_TOKEN.search(sentence) for sentence, _gap in kept))):
        return None
    text = "".join(sentence + gap for sentence, gap in kept).strip()
    return text if stands(text) else None


def recheck_saved_answer(
    envelope: dict[str, Any], sources: SourceStore, *, restricted: bool = False, reply: bool = False, computed: bool = False
) -> dict[str, Any]:
    """Revalidate cited source versions and modern evidence rules before showing a saved answer."""
    restricted = restricted and not computed  # a list code wrote from the ledger states only what code found in the items
    if envelope["verification"]["status"] not in {"verified", "partially_verified"} or not envelope["citations"]:
        return _withhold_unverified_restricted(envelope, reply=reply) if restricted else envelope
    try:
        cited = [check_citation(citation, sources) for citation in envelope["citations"]]
    except CitationError:
        return {
            **envelope,
            "answer": "A cited source changed or is no longer available. Ask again to check the current sources.",
            "citations": [],
            "verification": {"status": "unverified", "unproven_figures": [], "unproven_dates": [], "citation_failures": []},
        }
    if computed:
        return envelope
    refreshed = _restore_evidence_limits(envelope, cited, sources)
    return (
        _withhold_unverified_restricted(refreshed, faithful=_faithful(envelope["answer"], cited, envelope["citations"], sources)) if restricted else refreshed
    )


def _restore_evidence_limits(envelope: dict[str, Any], cited: list[str], sources: SourceStore) -> dict[str, Any]:
    missing = unproven_marked_figures(envelope["answer"], cited + _typed_money_marks(envelope["citations"], sources))
    attribution_supported = _reference_attributions_supported(envelope["answer"], cited) and _qualitative_claims_supported(
        envelope["answer"], cited, envelope["citations"], sources
    )
    verification = envelope["verification"]
    figures = sorted(set(verification["unproven_figures"]) | set(missing))
    dates = sorted(set(verification["unproven_dates"]) | set(_unproven_dates(envelope["answer"], cited)))
    limitations = list(envelope["limitations"])
    if missing and "figures_unproven" not in limitations:
        limitations.append("figures_unproven")
    if dates and "dates_unproven" not in limitations:
        limitations.append("dates_unproven")
    if not attribution_supported and "partial_work" not in limitations:
        limitations.append("partial_work")
    if figures == verification["unproven_figures"] and dates == verification["unproven_dates"] and limitations == envelope["limitations"]:
        return envelope
    return {
        **envelope,
        "verification": {**verification, "status": "partially_verified", "unproven_figures": figures, "unproven_dates": dates},
        "limitations": limitations,
    }


def denied_envelope(task_id: str, requested: Sequence[str], denied: Sequence[dict[str, str]]) -> dict[str, Any]:
    """The answer for a task whose sources were all denied: nothing was searched, and it says so."""
    not_searched = [dict(d) for d in denied] or [{"source_type": s, "reason_code": "no_grant"} for s in requested]
    envelope = {
        "task_id": task_id,
        "answer": denied_text(not_searched),
        "citations": [],
        "verification": {"status": "unverified", "unproven_figures": [], "unproven_dates": [], "citation_failures": []},
        "language": {"support_status": "unmeasured"},
        "limitations": ["source_type_not_searched"],
        "not_searched": not_searched,
    }
    validate("AnswerEnvelope", envelope)
    return envelope


def _after_retrieval(
    task_id: str, text: str, limitation: str, denied: Sequence[dict[str, str]], confirmed: Collection[str], attempted: Collection[str]
) -> dict[str, Any]:
    """An answer for a task that stopped after a search had started. Three honest categories: retrieval CONFIRMED (withheld_sources), search only ATTEMPTED with nothing durably
    recorded (search_attempted_sources: whether anything was retrieved is not established), and never started (not_searched)."""
    envelope = {
        "task_id": task_id,
        "answer": text,
        "citations": [],
        "verification": {"status": "unverified", "unproven_figures": [], "unproven_dates": [], "citation_failures": []},
        "language": {"support_status": "unmeasured"},
        "limitations": [limitation],
        "not_searched": [dict(d) for d in denied if d["source_type"] not in confirmed and d["source_type"] not in attempted],
        "withheld_sources": [dict(d) for d in denied if d["source_type"] in confirmed],
        "search_attempted_sources": [dict(d) for d in denied if d["source_type"] in attempted and d["source_type"] not in confirmed],
    }
    validate("AnswerEnvelope", envelope)
    return envelope


def withheld_envelope(task_id: str, denied: Sequence[dict[str, str]], confirmed: Collection[str], attempted: Collection[str] = ()) -> dict[str, Any]:
    """An answer WAS produced, then permission to a source it was built from was revoked: the previous answer is withheld."""
    return _after_retrieval(task_id, WITHHELD_TEXT, "answer_withheld", denied, confirmed, attempted)


def stopped_envelope(task_id: str, denied: Sequence[dict[str, str]], confirmed: Collection[str], attempted: Collection[str] = ()) -> dict[str, Any]:
    """A search had started (confirmed or only attempted) but no answer had been produced when permission changed: the task stopped and there is nothing to withhold."""
    return _after_retrieval(task_id, STOPPED_TEXT, "task_stopped_no_answer", denied, confirmed, attempted)
