"""An explicit owner-approved public RSS address, not a crawler or tool input."""

from datetime import timedelta
from email.utils import format_datetime

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.egress import EgressGateway, Response

FEED = "https://press.example.org/topics.xml"
ROUTE = "/v1/web/feed"
ADDR = "93.184.216.34"


class Transport:
    def __init__(self):
        self.requests = []
        self.on_get = None
        self.redirect = None

    def get(self, url, limit, *, address, deadline):
        self.requests.append((url, limit, address))
        if self.on_get:
            self.on_get()
        if self.redirect:
            return Response(302, "", b"", self.redirect)
        when = format_datetime(self.world.clock() - timedelta(days=1))
        return Response(200, "application/rss+xml", (
            f"<rss><channel><item><title>Example official release</title><pubDate>{when}</pubDate>"
            "<link>https://news.example.org/article</link></item></channel></rss>"
        ).encode())  # fmt: skip


def test_public_feed_uses_allowed_host_and_reads_no_article_links(tmp_path, monkeypatch):
    connector = Transport()
    gateway = EgressGateway(connector, resolve=lambda _: [ADDR])
    world = OpsWorld(tmp_path, web_public_pages=gateway)
    connector.world = world
    monkeypatch.setattr("atlas_core.web._resolve", lambda _: [ADDR])
    try:
        call = _api(world, world.build())
        assert call("POST", ROUTE, {"url": FEED}, status=403)["code"] == "forbidden"
        assert connector.requests == []
        call("POST", "/v1/web/hosts", {"host": "press.example.org"})
        result = call("POST", ROUTE, {"url": FEED})
        assert "Example official release" in repr(result)
        assert connector.requests == [(FEED, 512 * 1024, ADDR)]
        assert call("POST", ROUTE, {"url": FEED + "?key=demo"}, status=403)["code"] == "forbidden"
        connector.redirect = "https://elsewhere.example.net/feed"
        assert call("POST", ROUTE, {"url": FEED}, status=403)["code"] == "forbidden"
        assert connector.requests == [(FEED, 512 * 1024, ADDR)] * 2
        connector.redirect = None
        connector.on_get = lambda: call("POST", "/v1/web/hosts/remove", {"host": "press.example.org"})
        assert call("POST", ROUTE, {"url": FEED}, status=403)["code"] == "forbidden"
    finally:
        world.close()


def test_feed_reply_withheld_when_site_is_reallowed_during_serialization(tmp_path, monkeypatch):
    connector = Transport()
    gateway = EgressGateway(connector, resolve=lambda _: [ADDR])
    world = OpsWorld(tmp_path, web_public_pages=gateway)
    connector.world = world
    monkeypatch.setattr("atlas_core.web._resolve", lambda _: [ADDR])
    core = world.build()
    try:
        signed = _api(world, core)
        host = {"host": "press.example.org"}
        signed("POST", "/v1/web/hosts", host)
        normal = core.api._reply
        revoke_once = True

        def change_during_reply(status, value, contract, version="1.0"):
            nonlocal revoke_once
            reply = normal(status, value, contract, version)
            if contract == "NewsFilePreview" and revoke_once:
                revoke_once = False
                signed("POST", "/v1/web/hosts/remove", host)
                signed("POST", "/v1/web/hosts", host)
            return reply

        monkeypatch.setattr(core.api, "_reply", change_during_reply)
        denied = signed("POST", ROUTE, {"url": FEED}, status=403)
        assert denied["code"] == "forbidden" and "Example official release" not in repr(denied)
        assert len(connector.requests) == 1
        assert "Example official release" in repr(signed("POST", ROUTE, {"url": FEED}))
    finally:
        world.close()
