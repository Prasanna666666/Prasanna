"""The website has no per-question public-web mode: internet access is one switch in Settings and the Core decides what a question needs.
A form that still posts the old tick sends nothing public from the website.

Real website Handler on a signed Core; synthetic documents and a stand-in public search. No real service."""

from __future__ import annotations

import sys
import threading
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_web
from test_agent_run import AgentWorld
from test_home_agent_service import request

QUESTION = "What is the boiler service fee for my Harbour flat?"


@pytest.fixture
def world(tmp_path):
    w = AgentWorld(tmp_path)
    for fixture in w.docs.iterdir():
        fixture.unlink()
    (w.docs / "flat.txt").write_text("The boiler service fee is 90 EUR a year.")
    yield w
    w.close()


@pytest.fixture
def site(world):
    """The real website Handler over the same synthetic documents folder."""
    web = atlas_web.Site(world.docs, save_topics=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Bound", (atlas_web.Handler,), {"site": web}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield web, server.server_address[1]
    server.shutdown()
    server.server_close()


def test_no_public_tick_is_offered_and_a_posted_one_sends_nothing_public(world, site):
    world.open()
    handler, port = site
    handler.core_link = atlas_core_link.CoreLink(world.client())
    cookie = {"Cookie": request(port, "GET", f"/?token={handler.token}")[0].headers["Set-Cookie"].split(";")[0]}
    headers = {**cookie, "Content-Type": "application/x-www-form-urlencoded", "Origin": f"http://127.0.0.1:{port}"}
    sent: list[str] = []
    handler.core_link.public_lookup = sent.append

    reply, home = request(port, "GET", "/home", headers=cookie)
    assert reply.status == 200 and "name='also_web'" not in home
    reply, _ = request(port, "POST", "/chat", urllib.parse.urlencode({"q": QUESTION, "also_web": "1"}), headers)
    assert reply.status == 303 and reply.headers["Location"].startswith("/home?task=")  # one ordinary Core task
    assert sent == []
