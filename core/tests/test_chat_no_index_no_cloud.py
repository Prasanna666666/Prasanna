"""CHAT-01 (open item, verified here): the home chat sends nothing to a cloud model and indexes no content by default.

Synthetic data only. The mail provider and the model are the test's own fakes, so nothing leaves this computer. The model server
guard is the kit's own: the model may be reached only on this computer or its private network.
"""

from __future__ import annotations

import pytest
from kit.llm import OllamaClient
from test_mail_gmail_web import BOILER, THREE, Quoting, scripted, three

DOC_TEXT = "The deposit for the boiler was EUR 40."


def _index_files(root) -> list[str]:
    """Any file the website or Core could have written as an index or a copy of a document."""
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and ("index" in p.name.lower() or p.suffix in {".db", ".sqlite"}))


def test_a_chat_question_with_nothing_indexed_sends_the_model_only_the_question_and_the_source_names(tmp_path):
    web = three(tmp_path)
    web.site.core_link = Quoting("boiler")
    (web.site.docs / "boiler.txt").write_text(DOC_TEXT + "\n", encoding="utf-8")
    before = sorted(p.name for p in web.site.docs.iterdir())
    seen = scripted(web, BOILER)
    try:
        web.call("/chat", {"q": "What was the boiler deposit?", "also_gmail": "1"})
        assert len(seen) == 1
        question, prompt = seen[0]
        assert question == "What was the boiler deposit?"
        assert "Sources the owner allows: mail, documents" in prompt
        for private in (DOC_TEXT, THREE["idB2"].split("\n")[-1], "boiler.txt", "Mia"):
            assert private not in question and private not in prompt, private  # the model never sees a source's content, only the names
        assert sorted(p.name for p in web.site.docs.iterdir()) == before  # nothing copied, saved or renamed in the folder
        assert _index_files(web.site.docs) == [] and _index_files(tmp_path) == []  # no index or copy written anywhere under the test's data
    finally:
        web.close()


def test_a_chat_question_with_no_model_sends_nothing_to_any_model_and_indexes_nothing(tmp_path):
    web = three(tmp_path)
    (web.site.docs / "boiler.txt").write_text(DOC_TEXT + "\n", encoding="utf-8")
    try:
        assert web.site.tool_model is None
        web.call("/chat", {"q": "What was the boiler deposit?", "also_gmail": "1"})
        assert _index_files(tmp_path) == []
    finally:
        web.close()


@pytest.mark.parametrize("address", ["http://api.example.com:11434", "https://models.example.org", "http://8.8.8.8:11434", "http://ollama:11434"])
def test_the_model_server_is_refused_anywhere_but_this_computer_or_its_private_network(address):
    with pytest.raises(ValueError, match="must be on this computer"):
        OllamaClient(address)


def test_the_model_server_on_this_computer_is_accepted():
    assert OllamaClient("http://127.0.0.1:11434").base == "http://127.0.0.1:11434"
