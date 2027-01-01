"""UC-038: the Settings page updates documents and photos from a button, and stops or starts the morning mail update. A fake Core only."""

from types import SimpleNamespace

import atlas_setup_web as web
import pytest


def _site(tmp_path, *rows):
    link = SimpleNamespace(fetch=lambda path: {"watchers": list(rows)} if path == "/v1/watchers" else None, post=lambda *_: None)
    return SimpleNamespace(docs=tmp_path, photos=tmp_path / "photos", core_link=link)


def _row(source, pace, **more):
    return {"watcher_id": source, "pace": pace, "state": "active", "last_poll_at": None, **more}


def test_settings_has_one_global_refresh_button_and_keeps_auto_switches(tmp_path):
    page = web.settings_page(_site(tmp_path, _row("mail", "morning"), _row("documents", "asked"), _row("photos", "asked", updating=True))).decode()
    assert page.count("Refresh now</button>") == 1
    assert "incremental catch-up for documents and photos" in page
    assert "does not rebuild their indexes" in page
    assert "Update now</button>" not in page and "Index now</button>" not in page
    assert "Not updated yet" in page and "Updating now" in page
    assert "role='switch' class='switch' aria-checked='true' aria-label='Update mail automatically'" in page


def test_a_stopped_morning_update_shows_the_switch_off(tmp_path):
    page = web.settings_page(_site(tmp_path, _row("mail", "morning", state="paused"))).decode()
    assert "aria-checked='false' aria-label='Update mail automatically'" in page and "name='auto' value='on'" in page


def test_mail_and_notes_are_switched_one_by_one(tmp_path):
    page = web.settings_page(_site(tmp_path, _row("mail", "morning", state="paused"), _row("notes", "morning"))).decode()
    assert "aria-checked='false' aria-label='Update mail automatically'" in page
    assert "aria-checked='true' aria-label='Update notes, reminders and calendar automatically'" in page


def test_documents_and_photos_auto_indexing_switches_pause_and_resume_incremental_updates(tmp_path):
    page = web.settings_page(_site(tmp_path, _row("documents", "asked"), _row("photos", "asked", state="paused"))).decode()
    assert "aria-checked='true' aria-label='Update documents automatically'" in page
    assert "aria-checked='false' aria-label='Update photos automatically'" in page
    assert web.update_requests({"source": "documents", "auto": "off"}) == [{"watcher_id": "documents", "paused": True}]
    assert web.update_requests({"source": "photos", "auto": "on"}) == [{"watcher_id": "photos", "paused": False}]


def test_attachments_have_a_switch_and_name_what_was_not_opened(tmp_path):
    files = [{"name": "<b>invoice.docm", "reason": "contains_a_program_or_macro"}]
    page = web.settings_page(_site(tmp_path, _row("mail", "morning", attachments=True, unopened=files), _row("notes", "morning"))).decode()
    assert page.count("aria-label='Read mail attachments'") == 1 and "Each file is checked before it is opened" in page
    assert "&lt;b&gt;invoice.docm has a program or macro inside" in page and "1 not opened" in page
    assert web.update_requests({"source": "mail", "files": "off"}) == [{"watcher_id": "mail", "read_attachments": False}]
    assert web.update_requests({"source": "photos", "files": "on"}) == []


def test_what_to_look_for_in_photos_has_a_switch_each(tmp_path):
    page = web.settings_page(_site(tmp_path, _row("photos", "asked", detects=dict.fromkeys(web.DETECTS, True) | {"people": False}))).decode()
    assert page.count("in photos' ") + page.count("in photos'>") == len(web.DETECTS)
    assert "aria-checked='false' aria-label='Look for people in photos'" in page and "What to look for in photos" in page
    assert web.update_requests({"source": "photos", "kind": "people", "look": "on"}) == [{"watcher_id": "photos", "detects": {"people": True}}]
    assert web.update_requests({"source": "photos", "kind": "secrets", "look": "on"}) == []


def test_nothing_is_offered_without_the_core_or_a_mailbox(tmp_path):
    assert "Update now" not in web.settings_page(SimpleNamespace(docs=tmp_path, photos=tmp_path, core_link=None)).decode()
    assert "automatically" not in web.settings_page(_site(tmp_path)).decode()


@pytest.mark.parametrize(
    ("form", "body"),
    [
        ({"source": "all", "now": "yes"}, [{"watcher_id": "all", "update_now": True}]),
        ({"source": "photos", "now": "yes"}, []),
        ({"source": "mail", "auto": "off"}, [{"watcher_id": "mail", "paused": True}]),
        ({"source": "notes", "auto": "on"}, [{"watcher_id": "notes", "paused": False}]),
        ({"source": "documents", "auto": "off"}, [{"watcher_id": "documents", "paused": True}]),
        ({"source": "mail", "auto": "later"}, []),
        ({"source": "connector_home", "now": "yes"}, []),
        ({}, []),
    ],
)
def test_a_control_asks_only_for_what_it_says(form, body):
    assert web.update_requests(form) == body


def test_global_refresh_targets_only_connected_non_stopped_sources():
    rows = [
        _row("mail", "morning"),
        _row("documents", "asked", state="paused"),
        _row("photos", "asked", state="paused"),
        _row("notes", "morning"),
    ]
    # the morning sources first, then documents and photos: a paused automatic schedule still catches up when the owner asks
    assert web.refresh_requests(rows) == [{"watcher_id": source, "update_now": True} for source in ("mail", "notes", "documents", "photos")]
    assert web.refresh_requests([_row("mail", "morning", state="stopped")]) == []
