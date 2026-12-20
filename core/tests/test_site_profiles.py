"""Site profiles and the whole browser flow on a SYNTHETIC local site: the owner signs in once in the visible window, the
app keeps the pass, the allowed pages open, other pages are refused, and sign-out ends it. No real site is contacted."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from atlas_core import site_profiles as sp
from atlas_core import site_sessions
from atlas_core.browser_engine import PlaywrightBrowser
from tests.test_site_sessions import CHROMIUM, HAVE_PLAYWRIGHT, PASSWORD, owner_types_password, site  # noqa: F401  (fixtures and helpers)

KEY = os.urandom(32)


def local_profile(base: str) -> dict:
    from urllib.parse import urlsplit

    return {
        "name": "shop-test",
        "host": "127.0.0.1",
        "port": urlsplit(base).port,
        "login_url": f"{base}/login",
        "login_fields": {"username": "#username", "password": "#password", "submit": "#submit"},
        "allowed_paths": ["/account"],
        "schemes": ["http"],
    }


def test_a_profile_is_refused_unless_it_is_complete_and_on_its_own_host():
    good = {
        "name": "shop",
        "host": "shop.example.invalid",
        "login_url": "https://shop.example.invalid/login",
        "login_fields": {"username": "#u", "password": "#p", "submit": "#s"},
        "allowed_paths": ["/orders"],
    }
    assert sp.profile_from(good).permits("https://shop.example.invalid/orders/12")
    cases = [
        ({"name": "Shop"}, "bad_name"),
        ({**good, "host": "bad host"}, "bad_host"),
        ({**good, "login_url": "https://other.example.invalid/login"}, "login_url_not_on_host"),
        ({**good, "login_fields": {"username": "#u"}}, "bad_login_fields"),
        ({**good, "allowed_paths": []}, "bad_allowed_paths"),
        ({**good, "allowed_paths": ["orders"]}, "bad_allowed_paths"),
        ({**good, "schemes": ["http"]}, "http_only_for_local_test"),
    ]
    for data, code in cases:
        with pytest.raises(sp.ProfileError) as refused:
            sp.profile_from(data)
        assert refused.value.code == code


def test_only_allowed_hosts_ports_schemes_and_paths_are_permitted():
    profile = sp.profile_from(
        {
            "name": "shop",
            "host": "shop.example.invalid",
            "login_url": "https://shop.example.invalid/login",
            "login_fields": {"username": "#u", "password": "#p", "submit": "#s"},
            "allowed_paths": ["/orders"],
        }
    )
    assert profile.permits("https://shop.example.invalid/orders")
    assert profile.permits("https://shop.example.invalid:443/orders/12")
    assert not profile.permits("https://shop.example.invalid/ordersx")  # a prefix must end at a path boundary
    assert not profile.permits("https://shop.example.invalid/account")
    assert not profile.permits("https://shop.example.invalid:8443/orders")
    assert not profile.permits("http://shop.example.invalid/orders")
    assert not profile.permits("https://evil.example.invalid/orders")
    assert profile.refusal_for("https://evil.example.invalid/") == "destination_not_allowed"


def test_a_port_must_match_the_login_page_and_be_valid():
    base = {
        "name": "shop",
        "host": "127.0.0.1",
        "login_url": "http://127.0.0.1:9000/login",
        "login_fields": {"username": "#u", "password": "#p", "submit": "#s"},
        "allowed_paths": ["/"],
        "schemes": ["http"],
    }
    assert sp.profile_from({**base, "port": 9000}).permits("http://127.0.0.1:9000/x")
    assert not sp.profile_from({**base, "port": 9000}).permits("http://127.0.0.1:9001/x")
    for bad, code in [(70000, "bad_port"), ("9000", "bad_port"), (True, "bad_port"), (9001, "login_url_not_on_port")]:
        with pytest.raises(sp.ProfileError) as refused:
            sp.profile_from({**base, "port": bad})
        assert refused.value.code == code


def test_duplicate_names_are_refused():
    item = {
        "name": "shop",
        "host": "shop.example.invalid",
        "login_url": "https://shop.example.invalid/login",
        "login_fields": {"username": "#u", "password": "#p", "submit": "#s"},
        "allowed_paths": ["/"],
    }
    with pytest.raises(sp.ProfileError):
        sp.load_profiles([item, dict(item)])


@pytest.mark.skipif(not (HAVE_PLAYWRIGHT and CHROMIUM), reason="playwright or chromium is not installed")
def test_the_whole_flow_on_a_synthetic_site(tmp_path: Path, site) -> None:  # noqa: F811  (the test site fixture)
    profile = sp.load_profiles([local_profile(site)])["shop-test"]
    root = tmp_path / "sessions"
    assert site_sessions.sign_in_interactively(
        root, profile.host, profile.login_url, [profile.host], KEY, ["http"], CHROMIUM, headless=True, no_sandbox=True, done=owner_types_password
    )
    assert PASSWORD.encode() not in (root / "127.0.0.1.json").read_bytes()
    assert profile.port is not None

    browser = PlaywrightBrowser([profile.host], ["http"], CHROMIUM, True, None, session_state=site_sessions.merged_state(root, [profile.host], KEY))
    try:
        allowed = f"{site}/account"
        assert profile.permits(allowed)
        assert "Signed in as owner" in browser.open(allowed)[1]
        assert profile.refusal_for(f"{site}/login") == "destination_not_allowed"  # the sign-in page is not an allowed page
    finally:
        browser.close()

    assert site_sessions.sign_out(root, profile.host)
    browser = PlaywrightBrowser([profile.host], ["http"], CHROMIUM, True, None, session_state=site_sessions.merged_state(root, [profile.host], KEY))
    try:
        assert "Signed out" in browser.open(f"{site}/account")[1]
    finally:
        browser.close()


def test_any_page_on_a_signed_in_site_is_allowed_and_nothing_else():
    site_profile = sp.any_page_on("shop.example.invalid")
    assert site_profile.permits("https://shop.example.invalid/")
    assert site_profile.permits("https://shop.example.invalid/any/page/at/all?x=1")
    assert not site_profile.permits("http://shop.example.invalid/")  # https only
    assert not site_profile.permits("https://shop.example.invalid:8443/")
    assert not site_profile.permits("https://other.example.invalid/")
    with pytest.raises(sp.ProfileError):
        sp.any_page_on("not a host")


def test_any_secure_public_site_is_allowed_and_private_addresses_are_refused():
    public = {"news.example.invalid": ["93.184.216.34"]}
    private = {"lan.example.invalid": ["192.168.1.5"], "loop.example.invalid": ["127.0.0.1"], "meta.example.invalid": ["169.254.169.254"]}
    resolver = {**public, **private}.get

    def resolve(host):
        return resolver(host) or []

    assert sp.public_secure_site("https://news.example.invalid/any/page", resolve)
    assert not sp.public_secure_site("http://news.example.invalid/", resolve)  # https only
    assert not sp.public_secure_site("https://news.example.invalid:8443/", resolve)
    assert not sp.public_secure_site("https://lan.example.invalid/", resolve)
    assert not sp.public_secure_site("https://loop.example.invalid/", resolve)
    assert not sp.public_secure_site("https://meta.example.invalid/", resolve)
    assert not sp.public_secure_site("https://unknown.example.invalid/", resolve)  # does not resolve


def test_an_out_of_range_port_in_the_sign_in_address_is_a_refusal_not_a_crash():
    # A malformed port in the profile is a refusal with a code, never an uncaught ValueError (audit, site_profiles).
    with pytest.raises(sp.ProfileError) as refused:
        sp.profile_from(
            {
                "name": "bank",
                "host": "bank.example",
                "login_url": "https://bank.example:99999/login",
                "login_fields": {"username": "#u", "password": "#p", "submit": "#s"},
                "allowed_paths": ["/"],
                "port": 443,
            }
        )
    assert refused.value.code == "bad_port"


def test_a_candidate_url_with_a_malformed_port_is_not_permitted():
    # The permit check fails closed on a port it cannot parse, instead of raising into the caller.
    profile = sp.any_page_on("bank.example")
    assert profile.permits("https://bank.example:99999/account") is False
    assert profile.refusal_for("https://bank.example:99999/account") == "destination_not_allowed"
