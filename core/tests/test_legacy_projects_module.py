"""Reviewed legacy project copies (atlas_core.legacy_projects): the refusal contract, checked before anything is opened."""

import pytest

from atlas_core.errors import CoreError
from atlas_core.legacy_projects import prepare_checked_legacy_projects


def request(**over):
    body = {"path": "/owner/archive.sqlite", "phrase": "correct horse battery", "database_sha256": "a" * 64, "items": [], "date": "2026-12-20"}
    body.update(over)
    return body


def refused_code(incoming):
    with pytest.raises(CoreError) as refused:
        prepare_checked_legacy_projects(incoming, owner_active=lambda: True)
    return refused.value.code


def test_a_request_with_an_extra_field_is_refused_as_invalid_request():
    assert refused_code(request(extra="x")) == "invalid_request"


def test_a_relative_archive_path_is_refused_as_invalid_request():
    assert refused_code(request(path="archive.sqlite")) == "invalid_request"


def test_a_phrase_shorter_than_the_minimum_is_refused_as_invalid_request():
    assert refused_code(request(phrase="short")) == "invalid_request"
