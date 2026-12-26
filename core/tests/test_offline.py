"""UC-L07: with the Internet unavailable, local capabilities keep working and the web part is reported unavailable, with no error text.
Synthetic fixtures only; no test reaches the Internet (the transport is a fake that fails)."""

from __future__ import annotations

import socket
from time import monotonic

import pytest
from conftest import KEY, Clock
from test_egress import FakeTransport, gateway, private_context

from atlas_core import egress
from atlas_core.egress import Denied
from atlas_core.memory import MemoryStore

PUBLIC = "93.184.216.34"


def test_a_dns_outage_is_a_typed_unavailable_result_for_the_web_part():
    def resolver(_host):
        raise socket.gaierror(socket.EAI_AGAIN, "synthetic DNS outage")

    with pytest.raises(Denied, match="network_unavailable"):
        egress.resolve_public_addresses("museum.example.invalid", resolver, monotonic() + 2)


def test_a_connection_failure_during_a_web_lookup_is_unavailable_without_the_error_text():
    transport = FakeTransport(fail=True)  # the transport's own error text must not reach the answer or the audit
    audit: list = []
    with pytest.raises(Denied) as refused:
        gateway(transport, audit=audit.append).search("museum opening hours Amsterdam", private_context())
    assert "SECRET-DETAIL" not in str(refused.value) and "SECRET-DETAIL" not in repr(audit)


def test_local_memory_still_answers_while_the_web_part_is_unavailable(tmp_path):
    clock = Clock()
    memory = MemoryStore(tmp_path / "memory.db", KEY, clock)
    memory.remember("Dentist appointment is on 10 March", topic="dentist appointment", category="commitment")
    with pytest.raises(Denied):
        gateway(FakeTransport(fail=True)).search("dentist appointment opening hours", private_context())  # the web part fails
    shown = memory.context_preview("dentist appointment")  # local memory still answers
    assert "10 March" in repr(shown)
    memory.close()
