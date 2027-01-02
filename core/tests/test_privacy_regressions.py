"""Privacy regressions P2 (purged text is overwritten on disk), P3 (notification state is sealed) and P4 (stored photo places are rounded).

Synthetic data only: invented sentinels, invented file names, invented coordinates. The plain-text stores below use an empty key so the bytes on
disk can be searched for the sentinel; the encrypted store is covered by the existing tests."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_designation import MAIL
from test_documents import build as document_build
from test_mail import INVOICE, box
from test_mail import build as mail_build

from atlas_core import photo_index
from atlas_core.access import AllowAll
from atlas_core.documents import DocumentIndex
from atlas_core.mail import MailIndex
from atlas_core.photo_index import PhotoIndex, coarse_location
from atlas_core.watchers import Notification, NotificationCenter, read_notification_file

SECRET = "PRIVACY-SENTINEL-6602"
NOTIFICATION_KEY = bytes(range(32))
NOON = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def stored_bytes(path: Path) -> bytes:
    """Every byte of a store: the database file and its write-ahead log and shared-memory sidecars."""
    return b"".join(p.read_bytes() for p in sorted(path.parent.glob(path.name + "*")) if p.is_file())


@pytest.fixture
def plain_stores(monkeypatch):
    for name in ("ATLAS_DB_KEY", "ATLAS_DB_KEY_FILE", "ATLAS_REQUIRE_ENCRYPTION"):
        monkeypatch.delenv(name, raising=False)


class Access:
    def permitted(self, source_type: str) -> bool:
        return True


# ---- P2: purge leaves no deleted text in the store's bytes -------------------------------------------------------------------------------------------


def test_a_purged_document_text_is_not_left_in_the_database_bytes(tmp_path, plain_stores):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.txt").write_text(f"Invoice {SECRET}: the total due is 1250.50 euro.", encoding="utf-8")
    index = DocumentIndex(tmp_path / "index.db", "", root, "documents", access=AllowAll())
    document_build(index)
    assert SECRET.encode() in stored_bytes(tmp_path / "index.db")  # the text was stored, so the check below means something
    index.purge()
    assert SECRET.encode() not in stored_bytes(tmp_path / "index.db")
    index.close()


def test_a_purged_mail_body_is_not_left_in_the_database_bytes(tmp_path, plain_stores):
    message = copy.deepcopy(INVOICE)
    message["body"] = f"Hello,\n\nthe total due is 1250.50 euro. {SECRET}\n\nRegards"
    index = MailIndex(tmp_path / "mail.db", "", box(message), MAIL, access=AllowAll())
    mail_build(index)
    assert SECRET.encode() in stored_bytes(tmp_path / "mail.db")
    index.purge()
    assert SECRET.encode() not in stored_bytes(tmp_path / "mail.db")
    index.close()


def test_a_purged_photo_detail_is_not_left_in_the_database_bytes(tmp_path, plain_stores):
    folder = tmp_path / "photos"
    folder.mkdir()
    (folder / f"{SECRET}.jpg").write_bytes(b"synthetic")
    index = PhotoIndex(tmp_path / "photos.db", "", folder, "photos", access=Access())
    index.run()
    assert SECRET.encode() in stored_bytes(tmp_path / "photos.db")
    index.purge()
    assert SECRET.encode() not in stored_bytes(tmp_path / "photos.db")
    index.close()


# ---- P3: the notification state file is sealed ------------------------------------------------------------------------------------------------------


def _bill(record: str = "tx-0001-private") -> Notification:
    return Notification("bill_due", record, "normal", f"bill_due:{record}:2026-11-21", "finance.review_bill")


def test_the_notification_file_holds_no_record_ids_or_dates_in_plain_text(tmp_path):
    path = tmp_path / "notifications.json"
    NotificationCenter(path, None, lambda: NOON, key=NOTIFICATION_KEY).offer(_bill())
    raw = path.read_bytes()
    assert b"tx-0001-private" not in raw and b"bill_due" not in raw and b"2026-11-21" not in raw
    with pytest.raises(ValueError):
        json.loads(raw.decode("utf-8", errors="replace"))  # not readable as plain JSON
    reloaded = NotificationCenter(path, None, lambda: NOON, key=NOTIFICATION_KEY)
    assert len(reloaded.listing()["notifications"]) == 1  # the owner's kept notification survives a restart
    assert NotificationCenter(path, None, lambda: NOON, key=bytes(32)).listing()["notifications"] == []  # another key reads nothing


def test_a_plain_notification_file_from_before_sealing_is_read_once_and_replaced(tmp_path):
    path = tmp_path / "notifications.json"
    legacy = {
        "seen": ["bill_due:tx-0002:2026-11-21"],
        "off": [],
        "items": [
            {
                "id": "n" + "0" * 31,
                "kind": "bill_due",
                "record_id": "tx-0002",
                "priority": "normal",
                "suggested_action": "finance.review_bill",
                "at": "2026-11-20T12:00:00+00:00",
                "state": "unread",
            }
        ],
        "held": [],
    }
    path.write_text(json.dumps(legacy), encoding="utf-8")
    assert len(NotificationCenter(path, None, lambda: NOON, key=NOTIFICATION_KEY).listing()["notifications"]) == 1
    assert b"tx-0002" not in path.read_bytes()  # replaced by the sealed file at once
    assert read_notification_file(path, NOTIFICATION_KEY) is not None


# ---- P4: a stored photo place is rounded to about 1 km by default -------------------------------------------------------------------------------


def test_coarse_location_rounds_latitude_and_longitude_to_two_places_and_keeps_other_details():
    out = coarse_location({"file_name": "a.jpg", "latitude": "51.507401", "longitude": "-0.127800", "size_bytes": "9"})
    assert out == {"file_name": "a.jpg", "latitude": "51.51", "longitude": "-0.13", "size_bytes": "9"}


def test_a_stored_photo_place_is_coarsened_by_default_and_kept_precise_only_on_opt_in(tmp_path, plain_stores, monkeypatch):
    folder = tmp_path / "photos"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(b"synthetic")
    exact = {"file_name": "a.jpg", "latitude": "51.507401", "longitude": "-0.127800"}
    monkeypatch.setattr(photo_index, "file_details", lambda *_args: dict(exact))

    default = PhotoIndex(tmp_path / "default.db", "", folder, "photos", access=Access())
    default.run()
    row = default._conn.execute("SELECT latitude, longitude, details FROM photos").fetchone()
    assert (row[0], row[1]) == (51.51, -0.13)
    assert json.loads(row[2])["latitude"] == "51.51"
    assert b"51.507401" not in stored_bytes(tmp_path / "default.db")
    default.close()

    precise = PhotoIndex(tmp_path / "precise.db", "", folder, "photos", access=Access(), precise_location=True)
    precise.run()
    row = precise._conn.execute("SELECT latitude, longitude FROM photos").fetchone()
    assert (row[0], row[1]) == (51.507401, -0.1278)
    precise.close()


def test_a_place_stored_precise_before_the_default_is_rounded_when_the_index_is_reopened(tmp_path, plain_stores, monkeypatch):
    folder = tmp_path / "photos"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(b"synthetic")
    monkeypatch.setattr(photo_index, "file_details", lambda *_args: {"file_name": "a.jpg", "latitude": "51.507401", "longitude": "-0.127800"})
    first = PhotoIndex(tmp_path / "photos.db", "", folder, "photos", access=Access(), precise_location=True)
    first.run()
    first.close()
    again = PhotoIndex(tmp_path / "photos.db", "", folder, "photos", access=Access())
    again.run()
    row = again._conn.execute("SELECT latitude FROM photos").fetchone()
    assert row[0] == 51.51
    again.close()
