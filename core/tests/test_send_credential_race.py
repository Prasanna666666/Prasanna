"""Reviewer P1 send/credential race effects (synthetic data and fake transports only; no account, no network).

1. Gmail website: a message selected while connected must not be rendered after the connection is revoked between retrieval and rendering
   (core/tools/atlas_mail_gmail_web.py read_page, core/src/atlas_core/provider_mail_connect.py read).
2. Connector credentials (PRD-4-23 / GH-01): a replaced adapter must never receive the previous credential, whichever side of
   install() a read or a check interleaves with (core/src/atlas_core/connectors.py install, check, link).
"""

from __future__ import annotations

import base64
import contextlib
import json
import sys
import threading
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_mail_gmail_web import read_page, search_page

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.errors import CoreError
from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
ALWAYS = lambda: True  # noqa: E731
SYNTHETIC_SUBJECT = "Synthetic race subject"
SYNTHETIC_BODY = "Synthetic race body."


def _raw() -> str:
    message = EmailMessage()
    message["Subject"] = SYNTHETIC_SUBJECT
    message["From"] = "sender@example.com"
    message["To"] = "owner@example.com"
    message.set_content(SYNTHETIC_BODY)
    return base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")


def _connected_gmail() -> ProviderMailConnect:
    raw = _raw()

    def transport(method, path, headers, body, *, require_public, before_send):
        if "/messages?" in path:
            return 200, json.dumps({"messages": [{"id": "msg1"}]}).encode()
        return 200, json.dumps({"id": "msg1", "raw": raw}).encode()

    sessions = ProviderMailSession(ProviderMailSearch(transport=transport))
    sessions.install("owner", MailCredentials("gmail", SCOPE, 10**12, "syntheticToken", None), owner_current=ALWAYS)
    return ProviderMailConnect(sessions)


class DisconnectAfterRead:
    """Synthetic race: the provider returns the selected message, then the owner's connection is revoked before the page is rendered."""

    def __init__(self, connect: ProviderMailConnect) -> None:
        self._connect = connect

    def read(self, owner, provider, ticket, position, *, owner_current):
        result = self._connect.read(owner, provider, ticket, position, owner_current=owner_current)
        self._connect.disconnect(owner, provider)
        return result


def test_gmail_message_is_not_rendered_after_disconnect_between_read_and_render():
    connect = _connected_gmail()
    page = search_page(connect, {"q": ["synthetic"]}).decode()
    ticket = page.split("ticket=")[1].split("&amp;")[0]
    shown = read_page(DisconnectAfterRead(connect), {"ticket": [ticket], "n": ["1"]}).decode()
    assert SYNTHETIC_SUBJECT not in shown and SYNTHETIC_BODY not in shown
    assert "Gmail is not connected on this computer" in shown


def test_gmail_message_still_renders_while_connected():
    connect = _connected_gmail()
    page = search_page(connect, {"q": ["synthetic"]}).decode()
    ticket = page.split("ticket=")[1].split("&amp;")[0]
    shown = read_page(connect, {"ticket": [ticket], "n": ["1"]}).decode()
    assert SYNTHETIC_SUBJECT in shown and SYNTHETIC_BODY in shown


PREVIOUS_ADDRESS = "http://127.0.0.1:9100/atlas"
NEW_ADDRESS = "http://127.0.0.1:9200/atlas"
PREVIOUS_TOKEN = "synthetic-previous-token"


class PreviousService:
    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        return {"previous_service": credentials.get("token") == PREVIOUS_TOKEN}

    def act(self, action, payload, credentials):
        raise OSError("act_failed")


class NewService:
    """The replacement adapter. It records every credential it is ever handed."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def check(self, credentials):
        self.seen.append(credentials.get("token", ""))
        return "ok"

    def read(self, scope, credentials):
        self.seen.append(credentials.get("token", ""))
        return {"new_service": True}

    def act(self, action, payload, credentials):
        raise OSError("act_failed")


class HookedAdapters(dict):
    """Synthetic interleaving point: runs one callback at a chosen dict access, so a replacement lands in the gap under test."""

    def __init__(self, base: dict) -> None:
        super().__init__(base)
        self.on_set = None
        self.on_get = None

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if self.on_set is not None:
            hook, self.on_set = self.on_set, None
            hook()

    def __getitem__(self, key):
        if self.on_get is not None:
            hook, self.on_get = self.on_get, None
            hook()
        return super().__getitem__(key)


def _linked_hub():
    secrets = MemorySecrets()
    hub = ConnectorHub(ActionGateway(), secrets, {"work": PreviousService()})
    assert hub.link("work", {"address": PREVIOUS_ADDRESS, "token": PREVIOUS_TOKEN})["state"] == "connected"
    hub._adapters = HookedAdapters(hub._adapters)
    return hub, secrets


def test_read_during_replacement_never_hands_the_new_adapter_the_previous_credential():
    hub, _ = _linked_hub()
    replacement = NewService()
    results = []

    def read_in_gap():
        try:
            results.append(hub.read("work", "tasks"))
        except CoreError as error:
            results.append(error.code)

    hub._adapters.on_set = read_in_gap  # between publishing the new adapter and revoking the old link
    hub.install("work", replacement)
    assert PREVIOUS_TOKEN not in replacement.seen, "new adapter received the previous credential during replacement"
    assert results and results[0] == "source_denied"


def test_check_during_replacement_never_hands_the_new_adapter_the_previous_credential():
    hub, _ = _linked_hub()
    replacement = NewService()
    installers = []

    def replace_from_another_thread():
        # A concurrent replacement tries to land between the check's credential read and its adapter resolution.
        worker = threading.Thread(target=hub.install, args=("work", replacement))
        worker.start()
        worker.join(timeout=1)  # the check holds the authority lock here: a correct hub makes the replacement wait
        installers.append(worker)

    hub._adapters.on_get = replace_from_another_thread
    with contextlib.suppress(CoreError):
        hub.check("work")
    for worker in installers:
        worker.join(timeout=5)
    assert PREVIOUS_TOKEN not in replacement.seen, "new adapter was checked with the previous credential"
