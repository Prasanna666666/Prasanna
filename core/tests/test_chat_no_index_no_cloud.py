"""CHAT-01: the installed local model endpoint must stay on-device or on the owner's private network."""

from __future__ import annotations

import pytest
from kit.llm import OllamaClient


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
