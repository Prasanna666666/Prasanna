"""SEC-MAIL: the mail malware check. Synthetic files only; clamd is a small local stand-in that speaks its INSTREAM protocol."""

from __future__ import annotations

import io
import shutil
import socket
import struct
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import pytest

from atlas_core.mail_safety import BLOCKED, CLEAN, UNCHECKED, Part, ScannerUnavailable, check_mail, clamd_scan


def _clean(_data: bytes) -> None:
    return None


def _zip(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return out.getvalue()


def test_ordinary_mail_with_a_pdf_and_a_word_file_is_clean() -> None:
    parts = [Part("", b"The invoice is attached."), Part("invoice.pdf", b"%PDF-1.7 total 10"), Part("letter.docx", _zip({"word/document.xml": b"<w/>"}))]
    assert check_mail(parts, _clean).state == CLEAN


@pytest.mark.parametrize(
    ("name", "data", "reason"),
    [
        ("invoice.pdf.exe", b"x", "runs_code"),
        ("photo.jpg", b"MZ\x90\x00", "program"),
        ("sheet.xlsm", b"PK", "runs_code"),
        ("letter.docx", _zip({"word/vbaProject.bin": b"x"}), "macro"),
        ("form.pdf", b"%PDF-1.7 << /OpenAction /JavaScript >>", "active_pdf"),
        ("files.zip", _zip({"read me.txt": b"hi", "run.command": b"x"}), "runs_code"),
        ("deck.pptx", _zip({"ppt/embeddings/oleObject1.bin": b"x"}), "macro"),
        ("outer.zip", _zip({"inner.zip": _zip({"a.scr": b"x"})}), "runs_code"),
    ],
)
def test_what_runs_code_is_blocked(name: str, data: bytes, reason: str) -> None:
    verdict = check_mail([Part("", b"see attached"), Part(name, data)], _clean)
    assert verdict.state == BLOCKED and reason in verdict.reasons and not verdict.usable


def test_a_signature_from_the_scanner_blocks_the_whole_mail() -> None:
    verdict = check_mail([Part("", b"hello"), Part("a.txt", b"bad")], lambda data: "Test.Signature" if data == b"bad" else None)
    assert verdict.state == BLOCKED and verdict.reasons == ("malware:Test.Signature",)


def test_nothing_is_used_when_the_check_could_not_run() -> None:
    def missing(_data: bytes) -> None:
        raise ScannerUnavailable("no_scanner")

    assert check_mail([Part("", b"hello")], missing).state == UNCHECKED
    assert check_mail([], _clean).state == UNCHECKED
    assert check_mail([Part("statement.pdf", b"%PDF-1.7 /Encrypt 5 0 R")], _clean).state == UNCHECKED
    assert check_mail([Part("a.rar", b"Rar!\x1a")], _clean).state == UNCHECKED
    with pytest.raises(ScannerUnavailable):
        clamd_scan(b"x", "/nonexistent/clamd.sock")


def _stand_in(version: bytes, reply: bytes, received: bytearray) -> tuple[socket.socket, Path]:
    folder = Path(tempfile.mkdtemp(prefix="c", dir="/tmp"))  # a Unix socket path must stay short
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(folder / "s"))
    server.listen(2)

    def serve() -> None:
        for _ in range(2):
            try:
                link, _addr = server.accept()
            except OSError:
                return
            with link, link.makefile("rb") as stream:
                command = bytearray()
                while not command.endswith(b"\0"):
                    command.extend(stream.read(1))
                if command == b"zVERSION\0":
                    link.sendall(version)
                    continue
                while length := struct.unpack("!L", stream.read(4))[0]:
                    received.extend(stream.read(length))
                link.sendall(reply)

    threading.Thread(target=serve, daemon=True).start()
    return server, folder


def _version(age_days: int) -> bytes:
    return f"ClamAV 1.4.2/27500/{time.ctime(time.time() - age_days * 86400)}\0".encode()


@pytest.mark.parametrize(("reply", "found"), [(b"stream: OK\0", None), (b"stream: Eicar-Signature FOUND\0", "Eicar-Signature")])
def test_clamd_protocol(reply: bytes, found: str | None) -> None:
    received = bytearray()
    server, folder = _stand_in(_version(0), reply, received)
    try:
        assert clamd_scan(b"z" * 70000, str(folder / "s")) == found
        assert bytes(received) == b"z" * 70000
    finally:
        server.close()
        shutil.rmtree(folder)


def test_old_definitions_are_not_a_check() -> None:
    server, folder = _stand_in(_version(10), b"stream: OK\0", bytearray())
    try:
        with pytest.raises(ScannerUnavailable, match="old_definitions"):
            clamd_scan(b"x", str(folder / "s"))
    finally:
        server.close()
        shutil.rmtree(folder)
