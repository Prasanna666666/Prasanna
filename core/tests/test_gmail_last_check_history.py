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


def test_disconnect_after_restart_clears_persisted_history_without_an_active_link(tmp_path):
    path = tmp_path / "mail-checks.json"
    _session(path).install("owner", _credentials(), owner_current=lambda: True)

    restarted = _session(path)
    assert restarted.connected("owner", "gmail") is False
    assert restarted.last_check("owner", "gmail") == (WHEN, True)

    assert restarted.disconnect("owner", "gmail") is True
    assert restarted.last_check("owner", "gmail") == (None, False)
    assert _session(path).last_check("owner", "gmail") == (None, False)


def test_failed_disconnect_history_write_after_restart_keeps_the_saved_time_visible(tmp_path):
    path = tmp_path / "mail-checks.json"
    _session(path).install("owner", _credentials(), owner_current=lambda: True)
    restarted = _session(path)

    class Refuses:
        def load(self):
            return {}

        def save(self, _rows):
            raise OSError("synthetic write failure")

    restarted._history = Refuses()
    assert restarted.disconnect("owner", "gmail") is False
    assert restarted.last_check("owner", "gmail") == (WHEN, True)
    assert restarted.history_saved() is False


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


def test_the_card_shows_one_core_owned_gmail_connector_without_duplicate_sign_ins():
    from atlas_connections_web import Gmail, _gmail_card

    card = _gmail_card(Gmail(status="connected"))

    assert "<strong>Connected</strong>" in card
    assert "Home chat and shared pages" in card
    assert "Website sign-in:" not in card and "Core sign-in for answers:" not in card
    assert "Last successful check" not in card and "Account:" not in card


def test_the_card_shows_the_account_and_last_check_returned_by_the_core():
    from atlas_connections_web import Gmail, _gmail_card

    card = _gmail_card(Gmail(status="connected", account="owner@example.test", last_check=WHEN))

    assert "Account: <strong>owner@example.test</strong>" in card
    assert "Last successful check:" in card
    assert "Website sign-in:" not in card and "Core sign-in for answers:" not in card


def test_the_card_escapes_the_stored_check_address_and_shows_none_when_none_was_named():
    from atlas_connections_web import Gmail, _gmail_card

    hostile = "<img src=x>@example.test"
    card = _gmail_card(Gmail(status="not_connected", last_check=WHEN, account=hostile))
    assert "made for <strong>&lt;img src=x&gt;@example.test</strong>" in card and "<img" not in card
    assert "before restart; not checked since restart" in card
    assert "made for" not in _gmail_card(Gmail(status="not_connected", last_check=WHEN))
    assert "made for" not in _gmail_card(Gmail(status="not_connected", account=hostile))


# R106 (connections storage): the history lives in protected storage, sealed; a clear reports only a durable write.
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_cache_box as box  # noqa: E402
import atlas_mail_connect_web as connect_web  # noqa: E402

from atlas_core.provider_mail_connect import ProviderMailConnect  # noqa: E402
from atlas_core.provider_mail_session import FileHistory  # noqa: E402


@pytest.fixture
def key():
    box.activate(bytes(range(32)))
    yield
    box.deactivate()


class Toggle:
    """A history store that counts writes and can be made to fail, as a read-only or full folder would."""

    def __init__(self, path):
        self.inner, self.broken, self.saves = FileHistory(path), False, 0

    def load(self):
        return self.inner.load()

    def save(self, rows):
        self.saves += 1
        if self.broken:
            raise OSError("mail_history_not_cleared")
        self.inner.save(rows)


def _toggle_session(store) -> ProviderMailSession:
    return ProviderMailSession(ProviderMailSearch(transport=Google()), history=store, wall=lambda: WHEN)


def test_the_check_time_survives_a_restart_from_sealed_protected_storage(tmp_path, key):
    protected = tmp_path / "Library" / "Application Support" / "Atlas" / "website-mail-checks.sealed.json"
    before = _toggle_session(connect_web.SealedHistory(protected))
    before.install("owner", _credentials(), owner_current=lambda: True)

    after = _toggle_session(connect_web.SealedHistory(protected))

    assert after.last_check("owner", "gmail") == (WHEN, True)
    raw = protected.read_text(encoding="utf-8")
    assert "owner" not in raw and WHEN.isoformat() not in raw  # sealed: neither the identifier nor the time is in clear


def test_uc027_sealed_history_is_read_only_by_a_session_built_after_the_key_is_active(tmp_path):
    """UC-027 (e) launcher order: the website activates the Keychain key before it builds the mail session. A session built while the
    key is locked reads nothing; one built after activation loads the sealed time."""
    protected = tmp_path / "protected.json"
    box.activate(bytes(range(32)))
    try:
        _toggle_session(connect_web.SealedHistory(protected)).install("owner", _credentials(), owner_current=lambda: True)
    finally:
        box.deactivate()

    locked_start = _toggle_session(connect_web.SealedHistory(protected))
    assert locked_start.last_check("owner", "gmail") == (None, False)

    box.activate(bytes(range(32)))
    try:
        unlocked_start = _toggle_session(connect_web.SealedHistory(protected))
        assert unlocked_start.last_check("owner", "gmail") == (WHEN, True)
    finally:
        box.deactivate()


def test_without_the_key_nothing_is_read_or_written(tmp_path):
    protected = tmp_path / "protected.json"
    store = connect_web.SealedHistory(protected)

    with pytest.raises(OSError):
        store.save({"gmail": {"owner": "owner", "at": WHEN.isoformat()}})

    assert not protected.exists()
    assert store.load() is None


def test_a_failed_clear_is_reported_as_failed_and_the_time_stays(tmp_path, key):
    store = Toggle(tmp_path / "mail-checks.json")
    _toggle_session(store).install("owner", _credentials(), owner_current=lambda: True)
    restarted = _toggle_session(store)
    store.broken = True

    with pytest.raises(OSError):
        restarted.forget_history("owner", "gmail")

    assert restarted.last_check("owner", "gmail") == (WHEN, True)
    store.broken = False
    assert _toggle_session(store).last_check("owner", "gmail") == (WHEN, True)


def test_a_failed_clear_on_revocation_is_reported_but_the_link_still_goes(tmp_path, key):
    store = Toggle(tmp_path / "mail-checks.json")
    session = _toggle_session(store)
    session.install("owner", _credentials(), owner_current=lambda: True)
    store.broken = True

    assert session.disconnect("owner", "gmail") is False
    assert session.connected("owner", "gmail") is False


def test_a_refused_clear_writes_nothing(tmp_path, key):
    store = Toggle(tmp_path / "mail-checks.json")
    session = _toggle_session(store)
    session.install("owner", _credentials(), owner_current=lambda: True)
    writes = store.saves

    assert session.forget_history("owner", "gmail") is False  # connected: nothing changes
    assert session.forget_history("someone-else", "gmail") is True  # not theirs: nothing to clear, nothing written
    assert store.saves == writes
    assert _toggle_session(store).last_check("owner", "gmail") == (WHEN, True)


def test_the_website_names_a_failed_clear_and_does_not_claim_it(tmp_path, key):
    store = Toggle(tmp_path / "mail-checks.json")
    _toggle_session(store).install("owner", _credentials(), owner_current=lambda: True)
    restarted = _toggle_session(store)
    store.broken = True
    connect = ProviderMailConnect(restarted)

    notice = connect_web.forget_history(connect)

    assert notice == connect_web.HISTORY_NOT_CLEARED and "Cleared" not in notice
    assert connect_web.forget_history(None) == "Gmail sign-in is not available right now."
    store.broken = False
    assert connect_web.forget_history(connect) == "Cleared the last successful check for Gmail."


def test_the_production_history_lives_in_protected_application_storage():
    """CON-01 (R105 placement): the website's last-check history is written only to the sealed file under Application Support/Atlas."""
    store = connect_web.history_store()

    assert store._path == connect_web.HISTORY_FILE
    assert store._path.relative_to(Path.home()) == Path("Library/Application Support/Atlas/website-mail-checks.sealed.json")
    assert isinstance(store, connect_web.SealedHistory)


def test_the_history_folder_is_owner_only_and_the_file_is_owner_read_write(tmp_path, key):
    store = connect_web.SealedHistory(tmp_path / "Library" / "Application Support" / "Atlas" / "website-mail-checks.sealed.json")

    store.save({"gmail": {"owner": "owner", "at": WHEN.isoformat()}})

    folder, file = store._path.parent, store._path
    assert folder.stat().st_mode & 0o777 == 0o700
    assert file.stat().st_mode & 0o777 == 0o600
    assert store.load() == {"gmail": {"owner": "owner", "at": WHEN.isoformat()}}


ADDRESS = "owner@example.test"


def _mailbox_session(path, clock=None):
    now = [WHEN] if clock is None else clock
    return ProviderMailSession(ProviderMailSearch(transport=Mailbox()), history=path, wall=lambda: now[0])


def test_a_check_records_the_address_it_was_made_for_and_it_survives_a_restart(tmp_path):
    """CON-01 (identity): the stored last successful check names the Google address it was made for, shown as history only."""
    path = tmp_path / "mail-checks.json"
    session = _mailbox_session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    session.learn_account("owner", "gmail", owner_current=lambda: True)
    session.search("owner", "gmail", "papers", owner_current=lambda: True)

    restarted = _mailbox_session(path)

    assert restarted.connected("owner", "gmail") is False
    assert restarted.last_check_account("owner", "gmail") == ADDRESS
    assert restarted.last_check("owner", "gmail") == (WHEN, True)


def test_a_sign_in_whose_address_is_learned_later_records_it_on_the_stored_check(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _mailbox_session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    assert session.last_check_account("owner", "gmail") is None  # not named yet, so none is claimed

    session.learn_account("owner", "gmail", owner_current=lambda: True)

    assert _mailbox_session(path).last_check_account("owner", "gmail") == ADDRESS


def test_the_identity_of_a_check_is_for_its_owner_only_and_older_histories_name_none(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _mailbox_session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    session.learn_account("owner", "gmail", owner_current=lambda: True)

    assert _mailbox_session(path).last_check_account("someone-else", "gmail") is None

    path.write_text(json.dumps({"gmail": {"owner": "owner", "at": WHEN.isoformat()}}))  # written before this field existed
    restarted = _mailbox_session(path)
    assert restarted.last_check("owner", "gmail") == (WHEN, True)
    assert restarted.last_check_account("owner", "gmail") is None


def test_clearing_the_history_also_clears_the_address_it_was_made_for(tmp_path):
    path = tmp_path / "mail-checks.json"
    session = _mailbox_session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    session.learn_account("owner", "gmail", owner_current=lambda: True)
    session.disconnect("owner", "gmail")  # ending the sign-in keeps no history at all

    before_restart = _mailbox_session(path)
    before_restart.install("owner", _credentials(), owner_current=lambda: True)
    before_restart.learn_account("owner", "gmail", owner_current=lambda: True)
    before_restart.disconnect("owner", "gmail")
    assert _mailbox_session(path).last_check_account("owner", "gmail") is None

    # a check made in an earlier run, then a restart: history only, which the owner can clear
    earlier = _mailbox_session(path)
    earlier.install("owner", _credentials(), owner_current=lambda: True)
    earlier.learn_account("owner", "gmail", owner_current=lambda: True)
    earlier.close()
    restarted = _mailbox_session(path)
    assert restarted.last_check_account("owner", "gmail") == ADDRESS

    assert restarted.forget_history("owner", "gmail") is True
    cleared = _mailbox_session(path)
    assert cleared.last_check("owner", "gmail") == (None, False)
    assert cleared.last_check_account("owner", "gmail") is None


class _Connect:
    """Fake sign-in coordinator: only the status answer and close are used."""

    def __init__(self, state="connected"):
        self.state = state

    def status(self, owner, provider, *, owner_current):
        return self.state

    def close(self):
        pass


def test_the_status_reply_carries_the_core_last_check_time_and_account_and_still_validates(tmp_path):
    from atlas_core import contracts
    from atlas_core.provider_mail_connect import DesktopMailPort

    session = _session(tmp_path / "mail-checks.json")
    session.install("owner", _credentials(), owner_current=lambda: True)
    session.learn_account("owner", "gmail", owner_current=lambda: True)
    port = DesktopMailPort({"gmail": "fixture-client"}, session, _Connect("connected"))

    body, _ = port.request("owner", "gmail", "status", {}, lambda: True)

    assert body == {"status": "connected", "last_check": WHEN.isoformat(), "account": "owner@example.test"}
    contracts.validate("DirectMailState", body, "1.1")


def test_the_status_reply_after_a_restart_is_history_with_no_account_and_the_old_shape_still_validates(tmp_path):
    from atlas_core import contracts
    from atlas_core.provider_mail_connect import DesktopMailPort

    path = tmp_path / "mail-checks.json"
    session = _session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    restarted = _session(path)
    port = DesktopMailPort({"gmail": "fixture-client"}, restarted, _Connect("not_connected"))

    body, _ = port.request("owner", "gmail", "status", {}, lambda: True)

    assert body == {"status": "not_connected", "last_check": WHEN.isoformat(), "account": None}
    contracts.validate("DirectMailState", body, "1.1")
    contracts.validate("DirectMailState", {"status": "not_connected"}, "1.1")


def test_the_status_reply_never_carries_an_account_the_contract_would_refuse(tmp_path):
    from atlas_core.provider_mail_connect import DesktopMailPort

    session = _session(tmp_path / "mail-checks.json")
    port = DesktopMailPort({"gmail": "fixture-client"}, session, _Connect("waiting"))
    session.account = lambda owner, provider: "not an address"  # a provider answer that breaks the shape is dropped, not echoed

    body, _ = port.request("owner", "gmail", "status", {}, lambda: True)

    assert body["account"] is None and body["last_check"] is None


# UC-027 (Core side): the Core's own last-check time and account are sealed in its data folder and survive a Core restart.
CORE_KEY = bytes(range(32))


def _core_session(path, key=CORE_KEY) -> ProviderMailSession:
    from atlas_core.provider_mail_session import SealedFileHistory

    return ProviderMailSession(ProviderMailSearch(transport=Google()), history=SealedFileHistory(path, key), wall=lambda: WHEN)


def test_the_core_status_reply_after_a_restart_carries_the_sealed_time_and_account(tmp_path):
    from atlas_core import contracts
    from atlas_core.provider_mail_connect import DesktopMailPort

    path = tmp_path / "core-mail-checks.sealed"
    session = _core_session(path)
    session.install("owner", _credentials(), owner_current=lambda: True)
    session._accounts["gmail"] = ADDRESS
    session._remember("owner", "gmail", WHEN, ADDRESS)
    restarted = _core_session(path)

    body, _ = DesktopMailPort({"gmail": "fixture-client"}, restarted, _Connect("not_connected")).request("owner", "gmail", "status", {}, lambda: True)

    assert body == {"status": "not_connected", "last_check": WHEN.isoformat(), "account": ADDRESS}
    contracts.validate("DirectMailState", body, "1.1")
    raw = path.read_text(encoding="ascii")
    assert "owner" not in raw and ADDRESS not in raw and WHEN.isoformat() not in raw
    assert _core_session(path, key=bytes(32)).last_check("owner", "gmail") == (None, False)
    assert _core_session(tmp_path / "missing.sealed").last_check("owner", "gmail") == (None, False)


def test_a_check_that_cannot_be_stored_is_reported_on_the_status_reply_and_the_card(tmp_path):
    from atlas_connections_web import Gmail, _gmail_card
    from atlas_core import contracts
    from atlas_core.provider_mail_connect import DesktopMailPort

    (tmp_path / "blocked").write_text("a file where the folder should be", encoding="utf-8")
    session = _core_session(tmp_path / "blocked" / "checks.sealed")
    session.install("owner", _credentials(), owner_current=lambda: True)
    body, _ = DesktopMailPort({"gmail": "fixture-client"}, session, _Connect("connected")).request("owner", "gmail", "status", {}, lambda: True)

    assert body["last_check_saved"] is False and session.history_saved() is False
    contracts.validate("DirectMailState", body, "1.1")
    card = _gmail_card(Gmail(status="connected", history_saved=False))
    assert "last successful check time could not be saved" in card


def test_the_gmail_card_shows_the_core_time_and_account_without_a_second_sign_in():
    from atlas_connections_web import Gmail, _gmail_card
    from atlas_mail_connect_web import status

    class Link:
        def mail(self, operation, body):
            return {"status": "not_connected", "last_check": WHEN.isoformat(), "account": ADDRESS}

    current = status(Link())
    assert current == {"status": "not_connected", "last_check": WHEN.isoformat(), "account": ADDRESS}
    card = _gmail_card(Gmail(status=current["status"], last_check=WHEN, account=ADDRESS))
    assert "Last successful check:" in card and f"Account: <strong>{ADDRESS}</strong>" in card
    assert "Website sign-in:" not in card and "Core sign-in for answers:" not in card


def test_a_connected_card_shows_only_the_account_and_last_check_returned_by_the_core():
    from atlas_connections_web import Gmail, _gmail_card

    card = _gmail_card(Gmail(status="connected", account="owner@example.test", last_check=WHEN))
    assert "Last successful check:" in card and "Account: <strong>owner@example.test</strong>" in card
    assert "made for" not in card and "Website sign-in:" not in card


def test_connected_card_escapes_the_account_address_returned_by_the_core():
    from atlas_connections_web import Gmail, _gmail_card

    hostile = "<img src=x>@example.test"
    card = _gmail_card(Gmail(status="connected", account=hostile, last_check=WHEN))
    assert "<img" not in card
    assert "Account: <strong>&lt;img src=x&gt;@example.test</strong>" in card
