"""UC-027 (e): the Gmail last successful check is kept across a restart and shown only as history while no link exists.

Synthetic owner, token and clock only; no provider is reached (a fake transport answers the profile request)."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest

from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
WHEN = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)


class Google:
    def __call__(self, method, path, headers, body, *, require_public, before_send):
        return 200, json.dumps({"emailAddress": "owner@example.test"}).encode()


class Mailbox:
    """Synthetic provider: the profile, one message list and one message. Nothing is sent anywhere."""

    def __call__(self, method, path, headers, body, *, require_public, before_send):
        if path.endswith("/users/me/profile"):
            return 200, json.dumps({"emailAddress": "owner@example.test"}).encode()
        if "/messages?" in path:
            return 200, json.dumps({"messages": [{"id": "idA1"}]}).encode()
        raw = EmailMessage()
        raw["Subject"], raw["From"], raw["To"] = "Papers", "Amy <amy@example.invalid>", "owner@example.invalid"
        raw["Date"] = "Mon, 02 Mar 2026 09:00:00 +0000"
        raw.set_content("The synthetic papers are here.")
        return 200, json.dumps({"id": "idA1", "raw": base64.urlsafe_b64encode(raw.as_bytes()).decode().rstrip("=")}).encode()


def _credentials() -> MailCredentials:
    return MailCredentials("gmail", SCOPE, 10**12, "fixtureToken", None)


def _session(path, at: datetime = WHEN) -> ProviderMailSession:
    return ProviderMailSession(ProviderMailSearch(transport=Google()), history=path, wall=lambda: at)


def test_the_last_check_survives_a_restart_as_history_and_implies_no_link(tmp_path):
    path = tmp_path / "mail-checks.json"
    before = _session(path)
    before.install("owner", _credentials(), owner_current=lambda: True)

    after = _session(path)

    assert after.connected("owner", "gmail") is False
    assert after.last_ok("owner", "gmail") is None
    assert after.last_check("owner", "gmail") == (WHEN, True)


def test_a_check_while_connected_is_current_not_history(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)

    assert session.last_check("owner", "gmail") == (WHEN, False)
    assert session.last_ok("owner", "gmail") == WHEN


def test_a_search_moves_the_stored_time_forward(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    later = WHEN + timedelta(hours=2)
    session._wall = lambda: later  # the clock of the next answer from the provider
    session.search("owner", "gmail", "invoice", owner_current=lambda: True)

    assert _session(path).last_check("owner", "gmail") == (later, True)


def test_the_history_is_for_the_owner_who_connected_only(tmp_path):
    path = tmp_path / "mail-checks.json"
    _session(path).install("owner", _credentials(), owner_current=lambda: True)

    assert _session(path).last_check("someone-else", "gmail") == (None, False)


def test_disconnect_forgets_the_history(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    session.disconnect("owner", "gmail")

    assert session.last_check("owner", "gmail") == (None, False)
    assert _session(path).last_check("owner", "gmail") == (None, False)


def test_a_damaged_history_file_is_ignored(tmp_path):
    path = tmp_path / "mail-checks.json"
    path.write_text("{not json")

    assert _session(path).last_check("owner", "gmail") == (None, False)


def test_a_failed_write_keeps_the_time_for_this_run_only(tmp_path):
    session = _session(tmp_path / "missing-folder" / "mail-checks.json")
    session.install("owner", _credentials(), owner_current=lambda: True)

    assert session.last_check("owner", "gmail") == (WHEN, False)


def _moving_session(path, clock: list[datetime]) -> ProviderMailSession:
    return ProviderMailSession(ProviderMailSearch(transport=Mailbox()), history=path, wall=lambda: clock[0])


def test_a_selected_read_moves_the_last_check_to_the_read(tmp_path):
    path = tmp_path / "mail-checks.json"
    clock = [WHEN]
    session = _moving_session(path, clock)
    session.install("owner", _credentials(), owner_current=lambda: True)
    clock[0] = WHEN + timedelta(hours=1)
    ticket, count, _ = session.search("owner", "gmail", "papers", owner_current=lambda: True)
    assert count == 1
    read_at = WHEN + timedelta(hours=2)
    clock[0] = read_at

    session.open("owner", ticket, 1, provider="gmail", owner_current=lambda: True, allow_attachment_only=True)

    assert session.last_ok("owner", "gmail") == read_at
    assert _moving_session(path, [read_at]).last_check("owner", "gmail") == (read_at, True)


def test_a_read_after_disconnect_records_no_check(tmp_path):
    path = tmp_path / "mail-checks.json"
    clock = [WHEN]
    session = _moving_session(path, clock)
    session.install("owner", _credentials(), owner_current=lambda: True)
    ticket, _, _ = session.search("owner", "gmail", "papers", owner_current=lambda: True)
    session.disconnect("owner", "gmail")
    clock[0] = WHEN + timedelta(hours=5)

    with pytest.raises(OSError):
        session.open("owner", ticket, 1, provider="gmail", owner_current=lambda: True, allow_attachment_only=True)

    assert session.last_check("owner", "gmail") == (None, False)
    assert _moving_session(path, [WHEN]).last_check("owner", "gmail") == (None, False)


def test_clearing_the_history_while_disconnected_removes_the_stored_time_only_for_its_owner(tmp_path):
    path = tmp_path / "mail-checks.json"
    _session(path).install("owner", _credentials(), owner_current=lambda: True)

    restarted = _session(path)
    restarted.forget_history("someone-else", "gmail")
    assert restarted.last_check("owner", "gmail") == (WHEN, True)

    restarted.forget_history("owner", "gmail")
    assert restarted.last_check("owner", "gmail") == (None, False)
    assert _session(path).last_check("owner", "gmail") == (None, False)


def test_clearing_the_history_does_not_touch_a_connected_sign_in(tmp_path):
    session = _session(tmp_path / "mail-checks.json")
    session.install("owner", _credentials(), owner_current=lambda: True)

    session.forget_history("owner", "gmail")

    assert session.connected("owner", "gmail") and session.last_check("owner", "gmail") == (WHEN, False)


def test_the_card_for_a_core_only_sign_in_shows_no_website_label_check_or_account():
    from atlas_connections_web import Gmail, _gmail_card

    card = _gmail_card(Gmail(site="not_connected", core="connected", account=None, last_check=(None, False)))

    assert "<strong>Core sign-in only</strong>" in card and "<strong>Connected</strong>" not in card
    assert "Website sign-in: not connected." in card and "Core sign-in for answers: connected" in card
    assert "Last successful check" not in card and "Account:" not in card and "Disconnect Gmail (website and Core)" in card


def test_the_card_for_a_dual_sign_in_names_each_sign_in_and_only_the_website_has_a_check_time():
    from atlas_connections_web import Gmail, _gmail_card

    card = _gmail_card(Gmail(site="connected", core="connected", account="owner@example.test", last_check=(WHEN, False)))

    assert "<strong>Connected</strong>" in card and "Website sign-in: connected." in card
    assert "Core sign-in for answers: connected." in card and "this page does not record them" in card
    assert card.count("Last successful check: ") == 1
