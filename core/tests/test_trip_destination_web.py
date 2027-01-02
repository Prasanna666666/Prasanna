"""The website's chat sentence "set the Lisbon trip destination to Lisbon" saves the destination and shows one confirmation line, over a real Core and
synthetic trips. No Travel grant is needed: the owner's own local trip records are written by the owner's sentence and nothing leaves the app."""

from __future__ import annotations

import re

from test_web_conversation import chat  # noqa: F401  (fixture)


def test_the_chat_sentence_saves_the_trip_destination_and_confirms_it(chat):  # noqa: F811
    chat.link._client.post_json(
        "/v1/actions",
        {
            "action": "travel.create",
            "payload": {"id": "trip-lisbon", "date": "2027-01-10", "title": "Lisbon city break", "fields": {"starts": "2027-01-10T09:00:00Z"}},
            "idempotency_key": "dest-web-create",
        },
    )
    status, _location, body = chat.request("POST", "/chat", {"q": "set the Lisbon trip destination to Lisbon"})
    assert status == 200
    assert "Destination of Lisbon city break set to Lisbon." in re.findall(r"role='status'>(.*?)</p>", body)
    assert chat.link.fetch("/v1/records/travel")["records"][0]["fields"]["destination"] == "Lisbon"
