"""Interoperable emergency packet format and disconnected reader boundaries."""

from __future__ import annotations

import base64
import io
import os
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
