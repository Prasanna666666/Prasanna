"""PRD-3-04: portable host review artifacts and signed status, not an actual Mac install."""

from __future__ import annotations

import plistlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import atlas_host_plan as plan
import atlas_host_web as web
import pytest


@pytest.fixture
def selected(tmp_path):
    return plan.HostPlan(
        tmp_path / "venv/bin/python3",
        tmp_path / "private/Core",
        tmp_path / "core/tools/atlas_web.py",
        tmp_path / "Documents",
        tmp_path / "Photos",
        tmp_path / "model-public-key",
    )


def test_launch_review_is_user_session_local_core_only_and_never_installs(selected, tmp_path):
    document = plistlib.loads(plan.preview(selected))
    args = document["ProgramArguments"]
    assert args[:3] == [str(selected.python), "-m", "atlas_core.serve"]
    assert args[args.index("--data-dir") + 1] == str(selected.data_dir)
    assert args[args.index("--socket") + 1] == str(selected.socket)
    assert args[args.index("--documents-source") + 1] == f"documents={selected.documents}"
    assert args[args.index("--manifest-pubkey") + 1] == str(selected.manifest_pubkey)
    assert "--allow-custom-factory" not in args and "--relay-bind" not in args
    assert "--public-search-url" not in args and "--bootstrap-code" not in args
    assert document["LimitLoadToSessionType"] == "Aqua" and document["StandardInPath"] == "/dev/null"
    assert document["EnvironmentVariables"] == {}
    assert document["RunAtLoad"] and document["KeepAlive"] == {"Crashed": True}
    assert document["ThrottleInterval"] > 0
    assert list(tmp_path.iterdir()) == []


def test_attach_only_client_uses_same_socket_and_existing_key_without_starting_a_core(selected):
    args = selected.client_arguments()
    assert args is not None
    assert args[:2] == [str(selected.python), str(selected.website_script)]
    assert args[args.index("--core-socket") + 1] == str(selected.socket)
    assert args[args.index("--core-key") + 1] == str(selected.key)
    assert "atlas_core.serve" not in args and "--bootstrap-code" not in args


@pytest.mark.parametrize("bad", [Path("relative"), Path("/"), Path("/tmp/../other"), Path("/tmp/control\npath")])
def test_review_does_not_accept_ambiguous_path(bad):
    with pytest.raises(ValueError):
        plan.HostPlan(Path("/some/python"), bad, Path("/some/atlas_web.py"))


def test_missing_source_selection_and_model_key_are_not_invented():
    selected = plan.HostPlan(Path("/some/python"), Path("/some/Core"), Path("/some/atlas_web.py"))
    args = selected.core_arguments()
    assert "--documents-source" not in args and "--photos-source" not in args and "--manifest-pubkey" not in args
    assert selected.client_arguments() is None


@dataclass(frozen=True)
class SharedObservation:
    state: str
    title: str
    explanation: str


def test_live_contact_and_offline_history_are_distinct(selected):
    now = [datetime(2026, 12, 25, 16, 0, tzinfo=UTC)]
    contact = web.HostContact(clock=lambda: now[0])
    online = contact.record(SharedObservation("online", "Connected", "The private Core answered the current signed request."))
    assert online.state == "online" and online.last_contact == now[0]
    shown = web.page(online, selected).decode()
    assert "The private Core answered" in shown
    assert "Last actual background run / OS uptime</dt><dd>Unavailable" in shown
    assert "Automatic startup is not yet verified" in shown
    assert "No remote access is enabled" in shown
    now[0] += timedelta(days=1)
    offline = contact.record(SharedObservation("unavailable", "Unavailable", "The Core did not answer the current signed request."))
    assert offline.state == "unavailable" and offline.last_contact == online.last_contact
    shown = web.page(offline, selected).decode()
    assert "Current contact</dt><dd>Unavailable" in shown
    assert online.last_contact.isoformat() in shown
    assert "historical when offline" in shown
    assert "The Core did not answer" in shown


def test_a_refused_or_unknown_observation_never_records_a_success():
    contact = web.HostContact()
    refused = contact.record(SharedObservation("needs_owner_signin", "Needs owner sign-in", "Unlock and sign in first."))
    assert refused.last_contact is None
    assert b"Needs owner sign-in" in web.page(refused, None)


def test_owner_can_download_plan_for_review_but_never_install_it(selected, tmp_path):
    assert web.download(None).status == 409
    ready = web.download(selected)
    assert ready.status == 200 and ready.kind == "application/x-plist"
    assert ready.headers["Content-Disposition"] == 'attachment; filename="app.atlas.core.plist"'
    assert plistlib.loads(ready.body)["ProgramArguments"] == selected.core_arguments()
    assert b"Download plan for review" in web.page(web.Observation("unavailable", "Unavailable", "The Core did not answer.", None), selected)
    assert list(tmp_path.iterdir()) == []
