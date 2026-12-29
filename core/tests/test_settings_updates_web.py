"""UC-038: Settings exposes incremental document/photo controls, not a 5 AM mail schedule."""

from types import SimpleNamespace

import atlas_setup_web as web
import pytest


def _site(tmp_path, *rows):
    link = SimpleNamespace(fetch=lambda path: {"watchers": list(rows)} if path == "/v1/watchers" else None, post=lambda *_: None)
    return SimpleNamespace(docs=tmp_path, photos=tmp_path / "photos", core_link=link)


def _row(source, pace="asked", **more):
    return {"watcher_id": source, "pace": pace, "state": "active", "last_poll_at": None, **more}


def test_settings_keeps_incremental_document_and_photo_controls_only(tmp_path):
    page = web.settings_page(_site(tmp_path, _row("mail"), _row("notes"), _row("documents"), _row("photos"))).decode()
    assert "Documents" in page and "Photos" in page
    assert "Every morning" not in page and "05:00" not in page
    assert "Update mail automatically" not in page and "Read mail attachments" not in page


def test_settings_does_not_offer_a_mail_or_notes_watcher_action(tmp_path):
    page = web.settings_page(_site(tmp_path, _row("mail"), _row("notes"))).decode()
    assert "Update mail" not in page and "Update notes" not in page
    assert web.update_requests({"source": "mail", "now": "yes"}) == []
    assert web.update_requests({"source": "notes", "auto": "on"}) == []
    assert web.update_requests({"source": "mail", "files": "off"}) == []


def test_what_to_look_for_in_photos_has_a_switch_each(tmp_path):
    page = web.settings_page(_site(tmp_path, _row("photos", detects=dict.fromkeys(web.DETECTS, True) | {"people": False}))).decode()
    assert page.count("Look for ") >= len(web.DETECTS)
    assert "aria-checked='false' aria-label='Look for people in photos'" in page and "What to look for in photos" in page
    assert web.update_requests({"source": "photos", "kind": "people", "look": "on"}) == [{"watcher_id": "photos", "detects": {"people": True}}]
    assert web.update_requests({"source": "photos", "kind": "secrets", "look": "on"}) == []


def test_nothing_is_offered_without_the_core(tmp_path):
    page = web.settings_page(SimpleNamespace(docs=tmp_path, photos=tmp_path, core_link=None)).decode()
    assert "Index now" not in page


@pytest.mark.parametrize(
    ("form", "body"),
    [
        ({"source": "photos", "now": "yes"}, [{"watcher_id": "photos", "update_now": True}]),
        ({"source": "documents", "now": "yes"}, [{"watcher_id": "documents", "update_now": True}]),
        ({"source": "mail", "auto": "off"}, []),
        ({"source": "notes", "auto": "on"}, []),
        ({"source": "connector_home", "now": "yes"}, []),
        ({}, []),
    ],
)
def test_a_control_asks_only_for_what_it_says(form, body):
    assert web.update_requests(form) == body
