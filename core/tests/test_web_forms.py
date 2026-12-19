"""A public outline reports coarse static control types; it never becomes a browser action."""

import pytest

from atlas_core.web_forms import MAX_FIELDS, MAX_FORMS, form_outline


def test_public_forms_do_not_export_values_names_destinations_or_hidden_controls():
    document = b"""
    <form action="https://elsewhere.example.invalid/submit" method="post" onsubmit="danger()">
      <input type="hidden" name="token" value="hidden-private-fixture">
      <input type="email" name="email-name" value="input-value" required>
      <input type="password" name="secret-id" autocomplete="current-password">
      <input type="file" name="attachment">
      <input type="text" disabled><input type="number" form="other">
      <div hidden><input type="date"><select><option>unsafe-hidden</option></select></div>
      <template><input type="checkbox"></template>
      <script>const text = '<input type="phone">'</script>
      <textarea name="owner-message"></textarea>
      <select><option>private-option</option></select>
    </form>"""
    assert form_outline(document) == {
        "forms": [
            {
                "fields": [
                    {"kind": "email", "required": True},
                    {"kind": "password", "required": False},
                    {"kind": "upload", "required": False},
                    {"kind": "text", "required": False},
                    {"kind": "choice", "required": False},
                ],
                "partial": False,
            }
        ],
        "partial": False,
    }


def test_only_completed_bounded_forms_are_reported():
    assert form_outline(b"<html><p>No static forms</p></html>") is None
    limited = form_outline(b"<form>" + b"<input>" * (MAX_FIELDS + 1) + b"</form>")
    assert limited is not None
    assert len(limited["forms"][0]["fields"]) == MAX_FIELDS and limited["forms"][0]["partial"] is True
    many = form_outline(b"<form><input></form>" * (MAX_FORMS + 1))
    assert many is not None and len(many["forms"]) == MAX_FORMS and many["partial"] is True
    assert form_outline(b"<form><input>") == {"forms": [], "partial": True}


@pytest.mark.parametrize("snippet", [b"<template><form><input></form></template>", b"<form aria-hidden='true'><input></form>"])
def test_hidden_forms_are_not_treated_as_openable_forms(snippet):
    assert form_outline(snippet) is None
