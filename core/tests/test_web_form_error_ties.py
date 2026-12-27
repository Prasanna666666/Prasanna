"""WCAG 3.3.1 (an error that belongs to one field is tied to that field) on the emergency, letter and mail-question forms. Synthetic data only."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_decision_web as decision
import atlas_emergency_web as emergency
import atlas_letter_web as letters
import atlas_mail_gmail_web as mail

from atlas_core.official_letter import read_letter


def _tag(page: str, pattern: str) -> str:
    match = re.search(pattern, page)
    assert match, pattern
    return match.group(0)


def test_the_emergency_textarea_points_at_its_error_and_the_error_stays_an_alert():
    page = emergency.page("", "Use non-empty plain text of at most 16 KiB.").body.decode()
    alert = _tag(page, r"<p id='instructions-error' role='alert'>[^<]*</p>")
    assert "Use non-empty plain text" in alert
    textarea = _tag(page, r"<textarea id='instructions'[^>]*>")
    assert "aria-describedby='instructions-error'" in textarea and "aria-invalid='true'" in textarea


def test_the_emergency_textarea_has_no_error_tie_without_an_error():
    page = emergency.page("Synthetic note").body.decode()
    assert "aria-describedby" not in page and "aria-invalid" not in page and "role='alert'" not in page


def test_the_ambiguous_deadline_message_is_tied_to_the_deadline_input():
    reading = read_letter("Please reply by 03/04/2027.")
    page = letters._proposal(reading, "Synthetic Office", "Please reply by 03/04/2027.", "nonce-1")
    alert = _tag(page, r"<p id='deadline-error' role='alert'>[^<]*</p>")
    assert "ambiguous date" in alert and "03/04/2027" in alert
    deadline = _tag(page, r"<input type='date' name='due_on'[^>]*>")
    assert "aria-describedby='deadline-error'" in deadline and "aria-invalid='true'" in deadline


def test_a_letter_without_an_ambiguous_date_has_no_deadline_error():
    reading = read_letter("Synthetic letter with no date.")
    page = letters._proposal(reading, "Synthetic Office", "Synthetic letter with no date.", "nonce-2")
    assert "deadline-error" not in page and "role='alert'" not in page
    assert "name='due_on'" in page and "aria-describedby" not in page


def test_an_invalid_mail_question_is_tied_to_the_question_input(monkeypatch):
    pick = SimpleNamespace(subject="Synthetic subject", question="")
    monkeypatch.setattr(mail, "_picked", lambda connect, picks, values: ("ticket-1", 1, pick))
    body = mail.ask_post(None, None, {}, {"question": "   "}).decode()
    alert = _tag(body, r"<p id='question-error' role='alert'>[^<]*</p>")
    assert "Type a question" in alert
    field = _tag(body, r"<input type='text' name='question'[^>]*>")
    assert "aria-describedby='question-error'" in field and "aria-invalid='true'" in field


def test_a_valid_mail_question_has_no_error_tie():
    form = mail._question_form("ticket-1", 1, "What is due?")
    assert "aria-describedby" not in form and "aria-invalid" not in form


def test_a_bad_month_count_is_tied_to_the_months_input():
    page = decision.section(form={"months": "abc", "currency": "GBP", "priority": "cost"}, evidence=())
    alert = _tag(page, r"<p id='months-error' role='alert'>[^<]*</p>")
    assert "Enter the number of months" in alert
    months = _tag(page, r"<input name='months'[^>]*>")
    assert "aria-describedby='months-error'" in months and "aria-invalid='true'" in months


def test_a_missing_priority_is_tied_to_the_priority_select():
    page = decision.section(form={"months": "12", "currency": "GBP"}, evidence=())
    alert = _tag(page, r"<p id='priority-error' role='alert'>[^<]*</p>")
    assert "Select what matters most" in alert
    select = _tag(page, r"<select name='priority'[^>]*>")
    assert "aria-describedby='priority-error'" in select and "aria-invalid='true'" in select


def test_valid_decision_months_and_priority_have_no_error_tie():
    page = decision.section(form={"months": "12", "currency": "GBP", "priority": "cost"}, evidence=())
    assert "months-error" not in page and "priority-error" not in page
    assert "aria-describedby='months-error'" not in page and "aria-describedby='priority-error'" not in page
