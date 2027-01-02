"""Normal owner browser form -> signed Core -> watcher wake -> Today receipt."""

import json
import os
import threading
from datetime import timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

import atlas_core_link
import atlas_web
from atlas_client import ClientError
from test_domains import DomainWorld

from atlas_core.access import MISSING
from atlas_core.api import Request
from atlas_core.contracts import validate
from atlas_core.identity import sign_request


class SignedClient:
    """Actual signed Core API via the handler, no native socket prerequisite for this fixture."""

    def __init__(self, world, core):
        self.world, self.core = world, core

    def send(self, method, target, value=None):
        body = b"" if value is None else json.dumps(value).encode()
        headers = sign_request(self.world.key, "client-mac-0001", method, target, body, self.world.clock(), version="1.1")
        response = self.core.api.handle(Request(method, target, headers, body))
        if response.delivery_guard is not None:
            response.delivery_guard()
        out = json.loads(response.body)
        if response.status >= 400:
            raise ClientError(out["code"], "Core refused it")
        return out

    def get(self, target):
        return self.send("GET", target)

    def post_json(self, target, body):
        return self.send("POST", target, body)


def poll(world, core):
    index = core.indexes["documents"]
    index.scan()
    index.run(20)
    core.source_watch.polled("documents", index.fingerprints(), index.coverage()["complete"], world.clock(), grant_id=core.access.grant_id("documents"))


def invoice(world, days=2):
    date = (world.clock().date() + timedelta(days=days)).isoformat()
    path = world.docs / "synthetic-invoice.txt"
    path.write_text(f"Invoice\nPayee: Synthetic flower shop\nAmount due: EUR 9.00\nDue date: {date}\n", encoding="utf-8")
    stamp = world.clock().timestamp()
    os.utime(path, (stamp, stamp))


def test_owner_approves_watched_invoice_plan_then_maintenance_and_today_receipt(tmp_path, monkeypatch):
    world = DomainWorld(tmp_path)
    core = world.build()
    client = SignedClient(world, core)
    link = atlas_core_link.CoreLink(client)
    site = atlas_web.Site(world.docs, save_topics=False)
    site.core_link, site.core_fetch, site.core_post = link, link.fetch, link.post
    monkeypatch.setattr(atlas_web.Handler, "site", site, raising=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(method, path, body=None):
        conn = HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
        headers = {"Host": "127.0.0.1", "Cookie": f"{atlas_web.COOKIE}={site.token}"}
        payload = urlencode(body).encode() if body is not None else None
        if payload is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        text = response.read().decode()
        assert response.status == 200
        conn.close()
        return text

    form = {"enabled": "yes", "horizon_days": "7", "duration_days": "30", "zone": "Europe/Amsterdam"}
    try:
        assert "First explicitly turn on document review drafts" in call("GET", "/watchers")
        assert "Not saved" in call("POST", "/watchers/invoices", form)
        validate("InvoiceMonitorView", client.get("/v1/invoice-monitor"), "1.1")
        world.enable(core, "documents")
        call("POST", "/watchers/settings", {"watcher_id": "documents", "prepare_review": "yes"})
        assert "Approve this invoice deadline monitor" in call("GET", "/watchers")
        assert "Stop invoice monitoring" in call("POST", "/watchers/invoices", form)
        assert not core.access.permitted("finance")
        poll(world, core)  # initial baseline
        invoice(world)
        poll(world, core)  # actual callback dispatches the watched exact document
        core._maintain_without_foreground()
        status = client.get("/v1/invoice-monitor")
        validate("InvoiceMonitorView", status, "1.1")
        assert status["enabled"] and status["receipts"][0]["title"].endswith("Synthetic flower shop")
        assert "No payment status checked" in status["receipts"][0]["reason"]
        today = call("GET", "/today?view=records")
        assert "Watched invoice deadlines" in today and "Synthetic flower shop" in today and "Most recent receipt (not a new alert)" in today
        assert "Stop invoice monitoring" in call("GET", "/watchers")
        assert "Approve this invoice deadline monitor" in call("POST", "/watchers/invoices", {"enabled": "no"})
        assert not client.get("/v1/invoice-monitor")["enabled"] and core.source_watch.preparing("documents", core.access.grant_id("documents"))
        assert "Watched invoice deadlines" not in call("GET", "/today?view=records")
    finally:
        server.shutdown()
        server.server_close()
        world.close()


def test_plan_restart_and_system_permission_loss_withhold_receipt(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents")
        client = SignedClient(world, core)
        client.post_json("/v1/watchers/settings", {"watcher_id": "documents", "prepare_review": True})
        client.post_json("/v1/invoice-monitor/settings", {"enabled": True, "horizon_days": 7, "duration_days": 30, "zone": "Europe/Amsterdam"})
        poll(world, core)
        invoice(world)
        poll(world, core)
        core._maintain_without_foreground()
        assert client.get("/v1/invoice-monitor")["receipts"]
        core.close()
        again = world.build()
        client = SignedClient(world, again)
        assert client.get("/v1/invoice-monitor")["receipts"]
        world.os.set("documents", MISSING)
        state = client.get("/v1/invoice-monitor")
        assert state["receipts"] == [] and state["status"] == "scope_changed"
    finally:
        world.close()
