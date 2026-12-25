"""The optional visual reader uses the existing offline packet reader and clears its previous view."""

from pathlib import Path

from atlas_emergency_reader_gui import FAILED, show_snapshot

from atlas_core.emergency_packet import seal_packet


def test_reader_displays_only_the_snapshot_and_clears_previous_text_on_refusal(tmp_path: Path):
    note = "Only the reviewed instructions.\n"
    packet, code = seal_packet(note)
    selected = tmp_path / "packet.atlasemergency"
    selected.write_bytes(packet)
    view = []
    assert show_snapshot(selected, code, view.append).startswith("Snapshot opened.")
    assert view == ["", note]
    assert show_snapshot(selected, "invalid", view.append) == FAILED
    assert view == ["", note, ""]
    assert show_snapshot(tmp_path / "missing", code, view.append) == FAILED
    assert view[-1] == ""
    assert list(tmp_path.iterdir()) == [selected]


def test_damaged_packet_replaces_view_with_nothing(tmp_path: Path):
    packet, code = seal_packet("Private snapshot, not an Atlas connection.")
    selected = tmp_path / "damaged.atlasemergency"
    selected.write_bytes(packet[:-1])
    view = ["previous"]
    assert show_snapshot(selected, code, view.append) == FAILED
    assert view[-1] == ""
