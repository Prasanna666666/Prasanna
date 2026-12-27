"""Observability 2: kit's operational logger refuses any field outside its allow-list, the same rule the Core's SafeLog enforces, so a
content-bearing value cannot be logged by a new call site. Synthetic data only."""

from __future__ import annotations

import pytest

from kit import log


def test_an_allowed_field_is_accepted_and_written_to_the_log_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    monkeypatch.setattr(log, "_NAME", "kit-test-allow")
    log.event("request failed", count=3, path="/v1/x")
    for handler in log.logger().handlers:
        handler.flush()
    assert '"event": "request failed"' in (tmp_path / "atlas.log").read_text(encoding="utf-8")


def test_a_field_outside_the_allow_list_is_refused_and_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    monkeypatch.setattr(log, "_NAME", "kit-test-refuse")
    with pytest.raises(ValueError, match="body"):
        log.event("request failed", body="Your balance is 1250.50")
    with pytest.raises(ValueError, match="subject"):
        log.failed("fts5 query failed", KeyError("x"), subject="Quarterly tax letter")
    assert not (tmp_path / "atlas.log").exists() or "balance" not in (tmp_path / "atlas.log").read_text(encoding="utf-8")


def test_failed_keeps_its_error_type_and_place_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    monkeypatch.setattr(log, "_NAME", "kit-test-failed")
    log.failed("fts5 unavailable", RuntimeError("secret text"), where=log.where(RuntimeError("x")))
    for handler in log.logger().handlers:
        handler.flush()
    text = (tmp_path / "atlas.log").read_text(encoding="utf-8")
    assert '"error": "RuntimeError"' in text and "secret text" not in text
