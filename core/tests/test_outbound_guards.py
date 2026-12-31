"""SEC: private text cannot leave through a model web query, and the relay refuses a request Core would read as two."""

import pytest

from atlas_core import chat_web_tool, relay


class _On:
    def get(self):
        return True


@pytest.mark.parametrize(("query", "sent"), [("boiler prices", True), ("Asha Verma diabetes", False), ("boiler prices diabetes", False)])
def test_a_query_cannot_carry_words_from_private_material(query, sent):
    searched = []
    call = f'{{"tool": "web_lookup", "args": {{"query": "{query}"}}}}'
    chat_web_tool.answer(
        call,
        lambda lines: "done",
        _On(),
        lambda q: searched.append(q) or {},
        question="What are boiler prices now?",
        private_text=["Asha Verma: diabetes review, boiler 148 EUR"],
    )
    assert bool(searched) is sent


@pytest.mark.parametrize("value", ["a\n\nPOST /v1/enrol HTTP/1.1", "a\rb", "a\x00b"])
def test_the_relay_refuses_a_control_character_in_a_header(value):
    head = f"GET /v1/version HTTP/1.1\r\nX-Note: {value}".encode("latin-1")
    assert relay._declared(head) is None
