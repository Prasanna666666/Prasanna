"""UC-027 (e): the Gmail last successful check is kept across a restart and shown only as history while no link exists.

Synthetic owner, token and clock only; no provider is reached (a fake transport answers the profile request)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
WHEN = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)


class Google:
    def __call__(self, method, path, headers, body, *, require_public, before_send):
        return 200, json.dumps({"emailAddress": "owner@example.test"}).encode()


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
