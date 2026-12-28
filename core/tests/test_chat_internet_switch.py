"""The "Internet for answers" switch: off by default, off means the model's web_lookup makes no outside request, on runs the existing public search once, and the two existing gates still apply.

All data is synthetic: the place is an invented town and the provider is a local fixture."""

import json
from datetime import UTC, datetime

import pytest
from test_egress import PUBLIC
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.chat_internet import OFF, SEARCHED, ChatInternetSwitch, personal_data_refusal, web_lookup
from atlas_core.egress import EgressGateway, Response
from atlas_core.errors import CoreError

SETTINGS = "/v1/settings/public-research"
TEMPLATE = "https://search.example.invalid/?q={query}"


class CountingSearch:
    """A stand-in for the public-only search that records each call."""

    def __init__(self):
        self.calls = []

    def __call__(self, query):
        self.calls.append(query)
        return {"status": "ok", "query": query}


def test_the_switch_is_off_by_default_and_damaged_state_stays_off(tmp_path):
    assert ChatInternetSwitch(tmp_path / "chat-internet.json").get() is False
    path = tmp_path / "chat-internet.json"
    path.write_text("{not json")
    assert ChatInternetSwitch(path).get() is False
    path.write_text('"true"')  # only a JSON boolean true turns it on
    assert ChatInternetSwitch(path).get() is False


def test_off_means_no_outside_request_even_for_a_weather_question(tmp_path):
    search = CountingSearch()
    switch = ChatInternetSwitch(tmp_path / "chat-internet.json")
    assert web_lookup("weather Lakeview", switch, search) == {"status": OFF}
    assert search.calls == []


def test_on_lets_the_model_call_the_existing_search_once_with_its_own_query(tmp_path):
    search = CountingSearch()
    switch = ChatInternetSwitch(tmp_path / "chat-internet.json")
    switch.set(True)
    result = web_lookup("weather Lakeview tomorrow", switch, search)
    assert result["status"] == SEARCHED
    assert search.calls == ["weather Lakeview tomorrow"]


@pytest.mark.parametrize("query", ["", "   ", 12, "x" * 201])
def test_a_malformed_model_query_is_refused_before_any_request(tmp_path, query):
    search = CountingSearch()
    switch = ChatInternetSwitch(tmp_path / "chat-internet.json")
    switch.set(True)
    with pytest.raises(CoreError) as refused:
        web_lookup(query, switch, search)
    assert refused.value.code == "invalid_request"
    assert search.calls == []


def test_the_switch_value_is_stored_and_read_back(tmp_path):
    path = tmp_path / "chat-internet.json"
    switch = ChatInternetSwitch(path)
    assert switch.set(True) is True
    assert json.loads(path.read_text()) is True
    assert ChatInternetSwitch(path).get() is True  # survives a restart
    assert switch.set(False) is False
    assert ChatInternetSwitch(path).get() is False
    with pytest.raises(CoreError) as refused:
        switch.set("yes")
    assert refused.value.code == "invalid_request"
    assert switch.get() is False


def test_the_existing_gates_still_refuse_when_either_is_off(tmp_path):
    world = OpsWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 27, 9, tzinfo=UTC)
    core = world.build()
    requests = []

    class Provider:
        def get(self, url, max_bytes, *, address, deadline):
            requests.append(url)
            return Response(200, "text/html", b"<p>Synthetic notice.</p>")

    def make_gateway(endpoint):
        return EgressGateway(Provider(), search_url=endpoint, lock_search_host=True, resolve=lambda host: [PUBLIC], clock=world.clock)

    signed = _api(world, core)
    core.public_research._make = make_gateway

    # switch on, public research off: the Core refuses and nothing leaves
    assert signed("POST", SETTINGS, {"chat_internet": True}) == {"enabled": False, "template": None, "chat_internet": True}
    with pytest.raises(CoreError) as refused:
        web_lookup("weather Lakeview", core.chat_internet, core.service.public_only_search)
    assert refused.value.code == "forbidden"
    assert requests == []

    # public research on, switch off: no outside request at all
    signed("POST", SETTINGS, {"template": TEMPLATE, "chat_internet": False})
    assert web_lookup("weather Lakeview", core.chat_internet, core.service.public_only_search) == {"status": OFF}
    assert requests == []

    # both on: the existing search runs once
    signed("POST", SETTINGS, {"chat_internet": True})
    result = web_lookup("weather Lakeview", core.chat_internet, core.service.public_only_search)
    assert result["status"] == SEARCHED
    assert len(requests) == 1


def test_the_settings_route_stores_and_reads_back_the_switch(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    signed = _api(world, core)
    assert signed("GET", SETTINGS) == {"enabled": False, "template": None, "chat_internet": False}
    assert signed("POST", SETTINGS, {"chat_internet": True}) == {"enabled": False, "template": None, "chat_internet": True}
    assert signed("GET", SETTINGS)["chat_internet"] is True
    assert core.chat_internet.get() is True
    signed("POST", SETTINGS, {"chat_internet": "yes"}, status=400)
    assert core.chat_internet.get() is True


PERSONAL = ["Mira Okafor-Lind", "14 Alder Row", "4411 2290 8731"]  # synthetic owner values; never real


@pytest.mark.parametrize(
    "query,reason",
    [
        ("weather Mira Okafor-Lind", "owner_value"),
        ("weather near 14 Alder Row", "not_plain_topic"),  # digits: an address
        ("weather for account 4411 2290 8731", "not_plain_topic"),  # digits: an account number
        ("mira okafor-lind weather", "owner_value"),  # case and order do not help
        ("mira@example.invalid weather", "not_plain_topic"),  # an email-like value
        ("weather\nMira", "not_plain_topic"),  # control text
        ("weather Lakeview", None),
    ],
)
def test_the_outbound_filter_refuses_personal_values_and_passes_only_a_plain_topic(query, reason):
    assert personal_data_refusal(query, PERSONAL) == reason


def test_a_web_call_with_a_synthetic_personal_value_is_refused_before_any_request(tmp_path):
    search = CountingSearch()
    switch = ChatInternetSwitch(tmp_path / "chat-internet.json")
    switch.set(True)
    with pytest.raises(CoreError) as refused:
        web_lookup("weather Mira Okafor-Lind", switch, search, personal_values=PERSONAL)
    assert refused.value.code == "forbidden"
    assert search.calls == []
    assert web_lookup("weather Lakeview", switch, search, personal_values=PERSONAL)["status"] == SEARCHED
    assert search.calls == ["weather Lakeview"]
