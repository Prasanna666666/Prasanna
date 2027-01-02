"""CON-02 (PR #8 comment 7990267620): revocation of a refused relink stays durable when the credential store fails to delete.

The earlier credential must never be restored by a scheduled reauthentication or by a reload, and read and watch stay revoked.

Synthetic data only: loopback address and placeholder tokens. No network: the adapter is a fake."""

from __future__ import annotations

import pytest

from atlas_core.actions import ActionGateway
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.errors import CoreError

ADDRESS = "http://127.0.0.1:9100/atlas"
GOOD_TOKEN = "synthetic-previous-token"
BAD_TOKEN = "synthetic-invalid-token"


class TokenAdapter:
    """Accepts only GOOD_TOKEN. Reads return a marker so a leaked read is visible."""

    def check(self, credentials):
        return "ok" if credentials.get("token") == GOOD_TOKEN else "unauthorised"

    def read(self, scope, credentials):
        return {"previous": True, "scope": scope}

    def act(self, action, payload, credentials):
        raise OSError("act_failed")


class FailingDeleteSecrets(MemorySecrets):
    """A credential store whose deletion fails, as a locked or unavailable Keychain does."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_delete = False

    def delete(self, name: str) -> None:
        if self.fail_delete:
            raise OSError("store_unavailable")
        super().delete(name)


def _hub(secrets: FailingDeleteSecrets) -> ConnectorHub:
    return ConnectorHub(ActionGateway(), secrets, {"work": TokenAdapter()}, owner_is_active=lambda _: True)


def _refused_relink_with_failed_delete():
    secrets = FailingDeleteSecrets()
    hub = _hub(secrets)
    assert hub.link("work", {"address": ADDRESS, "token": GOOD_TOKEN})["state"] == "connected"
    assert hub.may_watch("work") is True
    secrets.fail_delete = True
    with pytest.raises(OSError):
        hub.link("work", {"address": ADDRESS, "token": BAD_TOKEN})
    return hub, secrets


def test_failed_delete_still_revokes_watch_and_read():
    hub, _secrets = _refused_relink_with_failed_delete()
    assert hub.may_watch("work") is False
    with pytest.raises(CoreError):
        hub.read("work", "tasks")
    with pytest.raises(CoreError):
        hub.check("work")


def test_failed_delete_is_not_restored_by_scheduled_reauthentication():
    hub, _secrets = _refused_relink_with_failed_delete()
    hub.verify_all()
    assert hub.may_watch("work") is False
    with pytest.raises(CoreError):
        hub.read("work", "tasks")


def test_failed_delete_is_not_restored_after_reload():
    _hub_before, secrets = _refused_relink_with_failed_delete()
    reloaded = _hub(secrets)  # the store still refuses deletion
    reloaded.verify_all()
    assert reloaded.may_watch("work") is False
    with pytest.raises(CoreError):
        reloaded.read("work", "tasks")
    assert GOOD_TOKEN not in (secrets.get("connector-work") or "")


def test_failed_delete_leaves_no_usable_previous_token_in_store():
    _hub_before, secrets = _refused_relink_with_failed_delete()
    stored = secrets.get("connector-work") or ""
    assert GOOD_TOKEN not in stored
    assert BAD_TOKEN not in stored


def test_relink_after_failed_delete_can_connect_again():
    hub, secrets = _refused_relink_with_failed_delete()
    secrets.fail_delete = False
    again = hub.link("work", {"address": ADDRESS, "token": GOOD_TOKEN})
    assert again["state"] == "connected"
    assert hub.may_watch("work") is True
    assert hub.read("work", "tasks") == {"previous": True, "scope": "tasks"}
