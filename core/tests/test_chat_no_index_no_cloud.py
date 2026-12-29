"""The live mail path stays ephemeral, and model endpoints remain local-only."""

from __future__ import annotations

import pytest
from kit.llm import OllamaClient

from test_live_mail_evidence import Access, Clients, ProviderPort

from atlas_core.live_mail_evidence import LiveMailEvidence


def test_live_mail_retrieval_writes_no_mailbox_or_attachment_index(tmp_path):
    live = LiveMailEvidence(ProviderPort(), Clients(), Access(), ("gmail",))
    assert live.search("mail", "invoice")
    assert live.search("mail_attachment", "invoice")
    assert list(tmp_path.rglob("*")) == []


@pytest.mark.parametrize(
    "address",
    [
        "http://api.example.com:11434",
        "https://models.example.org",
        "http://8.8.8.8:11434",
        "http://ollama:11434",
    ],
)
def test_the_model_server_is_refused_anywhere_but_this_computer_or_its_private_network(address):
    with pytest.raises(ValueError, match="must be on this computer"):
        OllamaClient(address)


def test_the_model_server_on_this_computer_is_accepted():
    assert OllamaClient("http://127.0.0.1:11434").base == "http://127.0.0.1:11434"
