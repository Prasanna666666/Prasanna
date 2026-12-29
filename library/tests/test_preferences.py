from __future__ import annotations

import json

import pytest

from library import preferences


def test_document_indexing_preference_is_persisted_without_mail_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    assert preferences.get_preferences() == {
        "documents_auto": False,
        "photos_auto": False,
        "photos_configured": False,
    }

    saved = preferences.set_preferences({"documents_auto": True})

    assert saved == {"documents_auto": True, "photos_auto": False, "photos_configured": False}
    assert preferences.get_preferences() == saved
    raw = json.loads((tmp_path / "indexing-preferences.json").read_text())
    assert raw == {"documents_auto": True}
    assert "mail" not in raw


def test_document_indexing_preference_can_be_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    preferences.set_preferences({"documents_auto": True})

    assert preferences.set_preferences({"documents_auto": False}) == {
        "documents_auto": False,
        "photos_auto": False,
        "photos_configured": False,
    }


def test_non_boolean_preference_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    with pytest.raises(ValueError):
        preferences.set_preferences({"documents_auto": "yes"})


def test_photo_auto_preference_updates_existing_photo_settings(tmp_path, monkeypatch):
    from types import SimpleNamespace

    engine = SimpleNamespace(
        settings=SimpleNamespace(auto_scan=False, save=lambda paths: None),
        paths=tmp_path,
    )
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    monkeypatch.setattr(preferences.pictures, "configured", lambda: True)
    monkeypatch.setattr(preferences.pictures, "build_engine", lambda: engine)

    saved = preferences.set_preferences({"photos_auto": True})

    assert saved == {"documents_auto": False, "photos_auto": True, "photos_configured": True}
    assert engine.settings.auto_scan is True
