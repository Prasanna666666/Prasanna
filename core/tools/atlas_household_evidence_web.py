"""UC-066: explicit selected-original quote review and local-model evidence help. No device or external action."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from html import escape
from typing import Any

import atlas_attach_web
import atlas_chat_web

from atlas_core.errors import CoreError
from atlas_core.household_quote import MAX_TEXT, facts

PROJECTS = "/v1/household/projects"
ASSIST_LIMIT = 40
QUESTIONS = {
    "rooms": "Which exact recorded items are unplaced or share a room? Quote relevant lines, no changes.",
    "shopping": "Which exact recorded groceries still need attention? Quote relevant lines, no purchases.",
    "care": "Which exact recorded maintenance dates or missing care dates need review? Quote relevant lines, no changes.",
}
MONEY = ("total_minor", "labour_minor", "materials_minor", "other_minor", "tax_minor")


def _e(value: Any) -> str:
    return escape(str(value), quote=True)


def _hidden(**values: Any) -> str:
    return "".join(f"<input type='hidden' name='{key}' value='{_e(value)}'>" for key, value in values.items())


def _form(action: str, values: dict[str, Any], text: str) -> str:
    return f"<form method='post' action='/household/{action}'>{_hidden(**values)}<button name='reviewed' value='yes' type='submit'>{_e(text)}</button></form>"


def _alert(text: str) -> str:
    return f"<p role='alert'>{_e(text)}</p>"


def _snapshot(read: Callable[[str], Any], name: str) -> tuple[Any, str]:
    item = read(name)
    if item is None or item.name != name or item.reading.note or not item.reading.text.strip() or len(item.reading.text) > MAX_TEXT:
        raise ValueError("Selected original could not be read completely within the supported quote limit.")
    return item, hashlib.sha256(item.data).hexdigest()


def _model(link: Any, text: str, question: str) -> str:
    sent, whole = atlas_attach_web.passages(text, question)
    digest = hashlib.sha256(sent.encode()).hexdigest()
    result = link.post(atlas_chat_web.FILE_ASK, {"text": sent, "original_sha256": digest, "question": question})
    if not result or result.get("status") != "verified_quotes" or result.get("original_sha256") != digest:
        return _alert("Local model unavailable or no exact evidence was verified. No change was made.")
    # a shown quote must be verbatim in the original text (not only in the sent slice, which may carry separators)
    quotes = [span for span in result.get("quotes", []) if isinstance(span, str) and span.strip() and span in sent and span in text]
    if not quotes:
        return _alert("No exact local-model evidence was verified.")
    model = (result.get("model") or {}).get("model_id")
    return (
        "<section class='card'><h3>Local model evidence · review only</h3>"
        + (f"<p>Model: {_e(model)}</p>" if model else "")
        + ("<p>Only part of the selected text was sent to the local model.</p>" if not whole else "")
        + "".join(f"<pre>{_e(span)}</pre>" for span in quotes)
        + "<p>These are exact excerpts, not a confirmed grouping or task. Use the existing room, shopping or care controls to make changes yourself.</p></section>"
    )


def _proof(lines: list[dict[str, str]]) -> str:
    return "".join(f"<dt>{_e(row['field'])} · {_e(row['locator'])}</dt><dd><pre>{_e(row['excerpt'])}</pre></dd>" for row in lines)


def source_picker(project: dict[str, Any]) -> str:
    """Render the picker that lets the user read a selected original quote for a project."""
    return (
        "<details><summary>Read a selected original quote</summary><form method='post' action='/household/quote-review'>"
        + _hidden(project_id=project["id"], revision=project["revision"])
        + "<label>Quote document <input name='file' maxlength='200' list='home-files' required></label>"
        + "<button type='submit'>Read and review original</button></form></details>"
    )


def _quote_body(form: dict[str, str], fields: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    if not fields.get("supplier") or not fields.get("currency"):
        raise ValueError("This format does not establish a labelled supplier and currency. Add the quote manually if needed.")
    return {
        "op": "quote",
        "revision": int(form["revision"]),
        "project_id": form["project_id"],
        "supplier": fields["supplier"],
        "source": evidence["filename"],
        "currency": fields["currency"],
        **{field: fields.get(field) for field in MONEY},
        "tax_included": fields.get("tax_included"),
        "source_date": None,
        "start_on": None,
        "valid_until": None,
        "duration_days": None,
        "warranty_months": None,
        "includes": [],
        "excludes": [],
        "evidence": evidence,
    }


def _find_quote(link: Any, form: dict[str, str]) -> dict[str, Any] | None:
    result = link.household(PROJECTS, None).get("result") or {}
    return next(
        (
            quote
            for project in result.get("projects", [])
            if project["id"] == form.get("project_id")
            for quote in project["quotes"]
            if quote["id"] == form.get("quote_id")
        ),
        None,
    )


def selected_quote(action: str, form: dict[str, str], link: Any, read: Callable[[str], Any]) -> tuple[str, str]:
    """(in-page review, status) for one explicit selected quote operation."""
    try:
        if action == "quote-source":
            quote = _find_quote(link, form)
            source = (quote or {}).get("evidence")
            if not source:
                raise ValueError("No exact original was recorded for this manually entered quote.")
            item, digest = _snapshot(read, source["filename"])
            if digest != source["sha256"]:
                raise ValueError("The quote original has changed. Nothing from the changed original is shown; the saved figures are historical.")
            _fields, lines = facts(item.reading.text, item.reading.where)
            if lines != source["lines"]:
                raise ValueError("The selected source extraction no longer matches. Review the original again.")
            return (
                f"<section class='card'><h3>Exact original: {_e(source['filename'])}</h3><p>Unchanged source version {_e(digest)}</p><dl>{_proof(lines)}</dl></section>",
                "",
            )
        item, digest = _snapshot(read, form["file"])
        if action in {"quote-model", "quote-save"} and (form.get("reviewed") != "yes" or form.get("sha256") != digest):
            raise ValueError("The quote original changed or was not reviewed. Open and review it again.")
        fields, lines = facts(item.reading.text, item.reading.where)
        evidence = {"filename": item.name, "sha256": digest, "lines": lines}
        body = _quote_body(form, fields, evidence)
        if action == "quote-save":
            current, current_digest = _snapshot(read, item.name)
            if current_digest != digest or facts(current.reading.text, current.reading.where)[1] != lines:
                raise ValueError("The quote original changed before saving. Nothing was saved.")
            result = link.household(PROJECTS, body)
            return "", "Saved reviewed original quote." if "result" in result else "Nothing was saved. The project or source changed; review it again."
        model = ""
        if action == "quote-model":
            model = _model(
                link, item.reading.text, "Find the exact supplier, prices, tax and work scope stated in this quote. Quote only the original wording."
            )
            _, current_digest = _snapshot(read, item.name)
            if current_digest != digest:
                raise ValueError("The quote original changed while the local model worked. No answer is shown.")
        keep = {"file": item.name, "sha256": digest, "project_id": form["project_id"], "revision": form["revision"]}
        summary = "".join(f"<li>{_e(field)}: {_e(value)}</li>" for field, value in fields.items())
        return (
            f"<section class='card'><h3>Review original: {_e(item.name)}</h3><p>Version {_e(digest)}. Only the supported labelled facts below will be saved; other figures, scope and dates remain unknown.</p>"
            f"<ul>{summary}</ul><dl>{_proof(lines)}</dl>{_form('quote-model', keep, 'Ask local model for exact relevant evidence')}"
            f"{_form('quote-save', keep, 'Approve these source-backed facts')}</section>" + model,
            "",
        )
    except ValueError as error:
        return _alert(f"{error} No new quote facts were saved."), ""
    except (KeyError, CoreError, OSError):
        return _alert("The selected quote is unsupported or the review is invalid. No source-backed facts were saved or shown."), ""


def assistance(action: str, form: dict[str, str], link: Any, records: Callable[[Any, str], tuple[list[dict[str, Any]] | None, bool]]) -> str:
    """Handle a household assistance request and return the resulting alert or page."""
    kind = form.get("kind", "")
    if kind not in QUESTIONS:
        return _alert("Choose rooms, shopping or care.")

    def snapshot() -> tuple[str, str, str]:
        rows, whole = records(link, "groceries" if kind == "shopping" else "inventory")
        if rows is None:
            raise ValueError("Unavailable")
        lines = []
        for row in sorted(rows, key=lambda item: item["id"])[:ASSIST_LIMIT]:
            fields = row["fields"]
            keys = (
                ("quantity", "status")
                if kind == "shopping"
                else ("location",)
                if kind == "rooms"
                else ("location", "maintenance_due", "maintenance_last", "warranty_until")
            )
            lines.append(f"{row['id']} (revision {row['version']}): {row['title']}; " + "; ".join(f"{key}={fields.get(key, 'not recorded')}" for key in keys))
        text = "\n".join(lines)
        coverage = f"{len(lines)} of {len(rows)} returned records selected. {'Source is incomplete.' if not whole else ''}"
        return text, hashlib.sha256(text.encode()).hexdigest(), coverage

    try:
        text, digest, coverage = snapshot()
        if not text:
            return _alert("No recorded items to review.")
        if action == "assist-model":
            if form.get("reviewed") != "yes" or form.get("sha256") != digest:
                return _alert("The reviewed household records changed. Review them again.")
            result = _model(link, text, QUESTIONS[kind])
            _, current, _ = snapshot()
            return result if current == digest else _alert("The household records changed while the model worked. No answer is shown.")
        return (
            f"<section class='card'><h3>Review selected {kind} facts</h3><p>{_e(coverage)} Nothing is sent outside Atlas or changed.</p>"
            f"<pre>{_e(text)}</pre>{_form('assist-model', {'kind': kind, 'sha256': digest}, 'Ask local model about these exact facts')}</section>"
        )
    except (ValueError, KeyError):
        return _alert("The selected records are no longer available. Review them again.")
