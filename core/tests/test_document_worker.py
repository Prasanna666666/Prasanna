from __future__ import annotations

import sys

import pytest

from atlas_core import document_worker
from atlas_core.document_formats import ExtractionError


def test_parser_transport_cuts_off_a_stalled_process_even_while_sending_input():
    command = [sys.executable, "-c", "import time; time.sleep(30)"]
    with pytest.raises(ExtractionError, match=r"^timeout$"):
        document_worker._exchange(command, b"x" * 200_000, timeout=0.25)


def test_parser_transport_caps_the_output_and_omits_the_core_environment(monkeypatch):
    monkeypatch.setenv("ATLAS_SYNTHETIC_PRIVATE_ENV", "do not inherit")
    clean = [sys.executable, "-c", "import os; print('ATLAS_SYNTHETIC_PRIVATE_ENV' in os.environ)"]
    assert document_worker._exchange(clean, b"") == b"False\n"

    monkeypatch.setattr(document_worker, "_MAX_REPLY", 64)
    verbose = [sys.executable, "-c", "print('x' * 4096)"]
    with pytest.raises(ExtractionError, match=r"^oversized$"):
        document_worker._exchange(verbose, b"")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux socket denial uses seccomp")
def test_parser_filter_refuses_unix_and_ip_sockets():
    script = """
import errno
import socket
from atlas_core.sandbox import install_network_deny

install_network_deny(allow_unix=False)
for domain in (socket.AF_UNIX, socket.AF_INET, socket.AF_INET6):
    try:
        socket.socket(domain)
    except OSError as error:
        assert error.errno == errno.EPERM, error
    else:
        raise AssertionError(domain)
print('blocked')
"""
    assert document_worker._exchange([sys.executable, "-c", script], b"") == b"blocked\n"


@pytest.mark.parametrize(
    "reply",
    [b'{"text":"abc","blocks":[[0,4]],"pages":[]}', b'{"text":"abc","blocks":[[0,3]],"pages":[1]}', b'{"text":"\\ud800","blocks":[[0,1]],"pages":[]}'],
)
def test_parser_transport_refuses_invalid_passage_offsets_and_text(reply):
    with pytest.raises(ExtractionError, match=r"^unreadable$"):
        document_worker._decode(reply)
