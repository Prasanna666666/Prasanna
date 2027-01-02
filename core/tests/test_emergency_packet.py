"""Interoperable emergency packet format and disconnected reader boundaries."""

from __future__ import annotations

import base64
import errno
import io
import os
import stat
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from atlas_core import emergency_packet as reader

HEADER = b"ATLAS-EMERGENCY-1\n"
KEY = bytes(range(32))
CODE = base64.b64encode(KEY).decode()
NONCE = bytes(range(12))
NOTE = "Emergency instructions\nCall café support.\n"


def _pack(note: bytes) -> bytes:
    return HEADER + NONCE + AESGCM(KEY).encrypt(NONCE, note, HEADER)


def test_packet_round_trip_and_exact_payload(tmp_path: Path) -> None:
    packet = _pack(NOTE.encode())
    path = tmp_path / "example.atlasemergency"
    path.write_bytes(packet)
    assert NOTE.encode() not in packet
    assert reader.read_packet(path, CODE) == NOTE
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("which", ["header", "tag", "truncated", "trailing", "overlarge", "wrong key", "noncanonical"])
def test_damage_or_wrong_code_withholds_all_content(which: str) -> None:
    packet = _pack(NOTE.encode())
    code = CODE
    if which == "header":
        packet = b"?" + packet[1:]
    elif which == "tag":
        packet = packet[:-1] + bytes([packet[-1] ^ 1])
    elif which == "truncated":
        packet = packet[:-8]
    elif which == "trailing":
        packet += b"."
    elif which == "overlarge":
        packet += bytes(17000)
    elif which == "wrong key":
        code = base64.b64encode(bytes(32)).decode()
    else:
        code = "\n" + code
    with pytest.raises(ValueError) as error:
        reader.open_packet(packet, code)
    assert "café" not in str(error.value)


@pytest.mark.parametrize("note", [b"", b" \n", b"\x1b[2J", b"\xff", "abc\u202e".encode()])
def test_refuses_unsafe_or_empty_plain_text(note: bytes) -> None:
    with pytest.raises(ValueError):
        reader.open_packet(_pack(note), CODE)


def test_files_boundary_never_reads_link_or_pipe(tmp_path: Path) -> None:
    path = tmp_path / "packet"
    path.write_bytes(_pack(NOTE.encode()))
    link = tmp_path / "link"
    link.symlink_to(path)
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(OSError):
        reader.read_packet(link, CODE)
    with pytest.raises(ValueError):
        reader.read_packet(fifo, CODE)


def test_cli_checks_interactive_boundary_before_read_or_code(monkeypatch, capsys) -> None:
    monkeypatch.setattr(reader.sys, "stdin", io.StringIO())

    def unexpected(*_args):
        pytest.fail("No code or packet read when output is redirected")

    monkeypatch.setattr(reader.getpass, "getpass", unexpected)
    monkeypatch.setattr(reader, "read_packet", unexpected)
    assert reader.main(["unused.atlasemergency"]) == 2
    assert "interactive terminal" in capsys.readouterr().err


def test_fixture_shared_with_native_reader() -> None:
    expected = "QVRMQVMtRU1FUkdFTkNZLTEKAAECAwQFBgcICQoLAm+zaaKArHj0Yf7lwp0KGOCi7lueCFU/WQuJpX4IZnGoMN2J37F96gCKdWkETzmm7n4ghHjYPqw9HU0="
    packet = base64.b64decode(expected)
    assert packet == _pack(NOTE.encode())
    assert reader.open_packet(packet, CODE) == NOTE


def test_cli_opens_selected_packet_without_exposing_code(tmp_path: Path, monkeypatch, capsys) -> None:
    path = tmp_path / "packet"
    path.write_bytes(_pack(NOTE.encode()))
    for stream in (reader.sys.stdin, reader.sys.stdout, reader.sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    monkeypatch.setattr(reader.getpass, "getpass", lambda _prompt: CODE)
    assert reader.main([str(path)]) == 0
    captured = capsys.readouterr()
    assert NOTE in captured.out
    assert CODE not in captured.out + captured.err


def test_owner_writes_reviews_and_saves_a_packet_the_offline_reader_shows_exactly(tmp_path: Path, monkeypatch, capsys) -> None:
    path = tmp_path / "new.atlasemergency"
    typed = iter([*NOTE.splitlines(), ".", "save"])
    for stream in (reader.sys.stdin, reader.sys.stdout, reader.sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(typed))
    assert reader.main(["--write", str(path)]) == 0
    written = capsys.readouterr().out
    assert f"Review the exact instructions:\n{NOTE}" in written
    code = written.split("keep it apart from the file): ")[1].splitlines()[0]
    assert NOTE.encode() not in path.read_bytes() and code.encode() not in path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600 and list(tmp_path.iterdir()) == [path]

    monkeypatch.setattr(reader.getpass, "getpass", lambda _prompt: code)
    assert reader.main([str(path)]) == 0
    assert capsys.readouterr().out == f"{NOTE}\n"


@pytest.mark.parametrize("which", ["not confirmed", "existing file", "empty", "unsafe"])
def test_writer_saves_nothing_without_review_and_never_replaces_a_file(which: str, tmp_path: Path, monkeypatch, capsys) -> None:
    path = tmp_path / "new.atlasemergency"
    if which == "existing file":
        path.write_bytes(b"keep")
    typed = iter([*({"empty": [], "unsafe": ["\x1b[2J"]}.get(which, ["Call support."])), ".", "no" if which == "not confirmed" else "save"])
    for stream in (reader.sys.stdin, reader.sys.stdout, reader.sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(typed))
    assert reader.main(["--write", str(path)]) == 1
    assert "Access code" not in capsys.readouterr().out
    assert path.read_bytes() == b"keep" if which == "existing file" else not path.exists()


def test_multilingual_joining_characters_are_preserved_exactly() -> None:
    note = "فارسی: می\u200cروم\nಕನ್ನಡ: ಕ್\u200dಷ\nFamily: 👩\u200d👧\n"
    packet, code = reader.seal_packet(note)
    assert reader.open_packet(packet, code) == note
    assert note.encode() not in packet
    for empty in ("\u200c\u200d", " \u200c\n"):
        with pytest.raises(ValueError):
            reader.seal_packet(empty)


@pytest.mark.parametrize("existing", [False, True])
def test_writer_cleans_private_temporary_file_after_failed_save(existing, tmp_path: Path, monkeypatch, capsys) -> None:
    destination = tmp_path / "packet.atlasemergency"
    if existing:
        destination.write_bytes(b"keep this existing file")
    for stream in (reader.sys.stdin, reader.sys.stdout, reader.sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    typed = iter(["Call the synthetic support desk.", ".", "save"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(typed))

    def fail(_descriptor):
        raise OSError("synthetic filesystem failure")

    monkeypatch.setattr(reader.os, "fsync", fail)
    assert reader.main(["--write", str(destination)]) == 1
    captured = capsys.readouterr()
    assert "Access code" not in captured.out
    assert "Couldn't save the packet" in captured.err
    if existing:
        assert destination.read_bytes() == b"keep this existing file"
        assert list(tmp_path.iterdir()) == [destination]
    else:
        assert list(tmp_path.iterdir()) == []


ENGLAND_FLAG = "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"
SCOTLAND_FLAG = "\U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f"
WALES_FLAG = "\U0001f3f4\U000e0067\U000e0062\U000e0077\U000e006c\U000e0073\U000e007f"


@pytest.mark.parametrize("flag", [ENGLAND_FLAG, SCOTLAND_FLAG, WALES_FLAG])
def test_flag_tag_sequences_are_preserved_exactly(flag: str) -> None:
    note = f"Meet at the station {flag} after the call.\n"
    packet, code = reader.seal_packet(note)
    assert reader.open_packet(packet, code) == note


@pytest.mark.parametrize(
    "stray",
    [
        "Tag \U000e0067 alone.",  # tag letter with no flag base
        f"{ENGLAND_FLAG[:1]} \U000e0067 bare",  # flag base without a terminating cancel tag
        "\U0001f3f4\U000e007f",  # cancel tag with no payload
        f"{ENGLAND_FLAG[:-1]}\U000e0020",  # tag run that does not end with the cancel tag
        f"{ENGLAND_FLAG}\U000e0067",  # stray tag directly after a complete sequence
        "x\U000e007f",  # cancel tag without a base
    ],
)
def test_tag_characters_outside_a_flag_sequence_are_refused(stray: str) -> None:
    with pytest.raises(ValueError):
        reader.seal_packet(f"Note {stray}\n")
    with pytest.raises(ValueError):
        reader.open_packet(_pack(f"Note {stray}\n".encode()), CODE)


@pytest.mark.parametrize("mark", ["\u200e", "\u200f"])
def test_left_and_right_to_left_marks_are_preserved_in_mixed_text(mark: str) -> None:
    note = f"مرحبا{mark} call 555-0100 {mark}שלום\n"
    packet, code = reader.seal_packet(note)
    assert reader.open_packet(packet, code) == note


@pytest.mark.parametrize("control", ["\u202a", "\u202e", "\u2066", "\u2069"])
def test_bidi_overrides_and_isolates_stay_refused_beside_marks(control: str) -> None:
    with pytest.raises(ValueError):
        reader.seal_packet(f"Call\u200e {control} support\n")


def test_publish_fsyncs_the_parent_directory_after_the_link(tmp_path: Path, monkeypatch) -> None:
    if os.name == "nt":
        pytest.skip("directory fsync is not available on this platform")
    synced: list[bool] = []
    real_fsync = os.fsync

    def record(descriptor):
        is_directory = stat.S_ISDIR(os.fstat(descriptor).st_mode)
        synced.append(is_directory)
        real_fsync(descriptor)

    monkeypatch.setattr(reader.os, "fsync", record)
    reader._save_new_packet(tmp_path / "new.atlasemergency", _pack(NOTE.encode()))
    assert synced == [False, True]
    assert reader.read_packet(tmp_path / "new.atlasemergency", CODE) == NOTE


def test_unsupported_directory_fsync_still_publishes(tmp_path: Path, monkeypatch) -> None:
    if os.name == "nt":
        pytest.skip("directory fsync is not available on this platform")
    real_fsync = os.fsync

    def unsupported(descriptor):
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "directory fsync not supported here")
        real_fsync(descriptor)

    monkeypatch.setattr(reader.os, "fsync", unsupported)
    path = tmp_path / "new.atlasemergency"
    reader._save_new_packet(path, _pack(NOTE.encode()))
    assert reader.read_packet(path, CODE) == NOTE


def test_failed_directory_fsync_withdraws_the_unconfirmed_packet(tmp_path: Path, monkeypatch, capsys) -> None:
    if os.name == "nt":
        pytest.skip("directory fsync is not available on this platform")
    real_fsync = os.fsync

    def failing(descriptor):
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(errno.EIO, "synthetic directory sync failure")
        real_fsync(descriptor)

    monkeypatch.setattr(reader.os, "fsync", failing)
    for stream in (reader.sys.stdin, reader.sys.stdout, reader.sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    typed = iter(["Call the synthetic support desk.", ".", "save"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(typed))
    destination = tmp_path / "packet.atlasemergency"
    assert reader.main(["--write", str(destination)]) == 1
    captured = capsys.readouterr()
    assert "Access code" not in captured.out
    assert "Couldn't save the packet" in captured.err
    assert list(tmp_path.iterdir()) == []
