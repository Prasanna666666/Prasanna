"""The local folder bridge: names, sizes and dates only; no contents; no writes; token required; loopback only.
Real local HTTP server, synthetic files."""

import pytest

from atlas_core.connectors import RestProfileAdapter, catalogue, urllib_transport
from atlas_core.local_files_bridge import LocalFilesBridge


@pytest.fixture
def bridge(tmp_path):
    folder = tmp_path / "chosen"
    (folder / "sub").mkdir(parents=True)
    (folder / "bill.txt").write_text("SECRET CONTENT", encoding="utf-8")
    (folder / "sub" / "photo.jpg").write_bytes(b"jpg")
    (folder / ".hidden").write_text("x", encoding="utf-8")
    (folder / "link.txt").symlink_to(tmp_path / "outside.txt")
    (tmp_path / "outside.txt").write_text("outside", encoding="utf-8")
    running = LocalFilesBridge(folder)
    running.start()
    yield running
    running.stop()


def creds(bridge, token=None):
    return {"address": bridge.address, "token": bridge.token if token is None else token}


def test_the_connector_profile_checks_the_bridge_with_the_right_token_only(bridge):
    adapter = RestProfileAdapter(urllib_transport)
    assert adapter.check(creds(bridge)) == "ok"
    assert adapter.check(creds(bridge, token="wrong")) == "unauthorised"


def test_a_read_lists_names_sizes_and_dates_but_never_contents(bridge):
    adapter = RestProfileAdapter(urllib_transport)
    data = adapter.read("files", creds(bridge))
    names = [f["name"] for f in data["files"]]
    assert names == ["bill.txt", "sub/photo.jpg"]  # hidden and symlinked files are not listed
    assert all(set(f) == {"name", "size", "modified"} for f in data["files"])
    assert "SECRET CONTENT" not in repr(data) and data["truncated"] is False


def test_there_are_no_actions_and_a_write_attempt_is_refused(bridge):
    adapter = RestProfileAdapter(urllib_transport)
    with pytest.raises(OSError):
        adapter.act("delete", {"name": "bill.txt"}, creds(bridge))


def test_the_bridge_listens_on_loopback_only(bridge):
    assert bridge.address.startswith("http://127.0.0.1:")


def test_the_catalogue_offers_the_chosen_folder_as_a_read_only_connector():
    entry = catalogue()["local_files"]
    assert entry.read_scopes == ("files",) and entry.writes == ()


def test_a_symlinked_folder_pointing_outside_is_never_listed(tmp_path):
    folder = tmp_path / "chosen"
    outside = tmp_path / "elsewhere"
    folder.mkdir()
    outside.mkdir()
    (outside / "private-name.txt").write_text("outside", encoding="utf-8")
    (folder / "inside.txt").write_text("inside", encoding="utf-8")
    (folder / "linked").symlink_to(outside, target_is_directory=True)
    listed = LocalFilesBridge(folder).listing()
    assert [f["name"] for f in listed["files"]] == ["inside.txt"]
