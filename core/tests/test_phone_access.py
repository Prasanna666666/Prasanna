"""The owner's iPhone and iPad reach the website only through Tailscale, signed in as the owner. Synthetic names only."""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core/tools"))

import atlas_web  # noqa: E402

REMOTE = {"host": "mac.example.ts.net", "login": "owner@example.com"}


def request(headers, remote=REMOTE):
    handler = atlas_web.Handler.__new__(atlas_web.Handler)
    handler.site, handler.headers = SimpleNamespace(remote=remote, token="t"), headers
    handler.server = SimpleNamespace(server_port=8765)
    return handler


def test_only_the_owners_tailscale_account_gets_in():
    good = {"Host": REMOTE["host"], "Tailscale-User-Login": REMOTE["login"]}
    assert request(good)._host_ok() and request(good)._cookie_ok()
    assert request(good | {"Origin": "https://mac.example.ts.net"})._origin_ok()
    assert not request(good)._origin_ok()  # a change without an Origin
    assert not request(good | {"Origin": "https://evil.example"})._origin_ok()
    for bad in ({"Tailscale-User-Login": "other@example.com"}, {"Tailscale-User-Login": ""}, {"Host": "evil.ts.net"}, {"Sec-Fetch-Site": "cross-site"}):
        assert not request(good | bad)._cookie_ok()
    assert not request(good, remote=None)._cookie_ok() and not request(good, remote=None)._host_ok()


def test_the_settings_are_used_only_as_the_set_up_wrote_them(tmp_path):
    spec = importlib.util.spec_from_file_location("phone_access", ROOT / "scripts/phone_access.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    status = {"BackendState": "Running", "Self": {"DNSName": "mac.example.ts.net.", "UserID": 7}, "User": {"7": {"LoginName": "owner@example.com"}}}
    assert module.owner(status) == ("mac.example.ts.net", "owner@example.com")
    assert module.owner(status | {"BackendState": "NeedsLogin"}) is None
    saved = tmp_path / "remote.json"
    assert atlas_web.remote_access(saved) is None
    saved.write_text(json.dumps(REMOTE))
    assert atlas_web.remote_access(saved) == REMOTE
    saved.write_text(json.dumps(REMOTE | {"host": "example.com"}))
    assert atlas_web.remote_access(saved) is None
